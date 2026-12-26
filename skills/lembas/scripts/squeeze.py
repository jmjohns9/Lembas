#!/usr/bin/env python3
"""squeeze.py: shrink large logs, JSON and CSV before a language model reads them.

Usage:
    python3 squeeze.py FILE                 # summarize a file (original stays where it is)
    some_command 2>&1 | python3 squeeze.py  # summarize piped output (original saved to a cache file)

Options:
    --type auto|log|json|jsonl|csv|text   force a format (default: detect)
    --budget N      target size of the summary in tokens (default 1500)
    --threshold N   inputs under this many tokens pass through unchanged (default 2000)
    --stats         print size before and after to stderr

Guarantees:
    * Errors it recognises (by words such as error, FAIL or refused) are never dropped silently. Each distinct
      error, warning and stack trace is shown (repeats, through the same files and functions, are counted), or, past the budget, the summary says how
      many more there are and how to list them.
    * Line numbers (L123) refer to the original, so you can grep or sed it for anything not shown.
    * The original is never modified. Piped input is saved to $LEMBAS_SQUEEZE_DIR (default
      $TMPDIR/lembas-squeeze, readable by you only) and the summary prints its path. Saved copies are
      deleted after $LEMBAS_SQUEEZE_KEEP_HOURS hours (default 24); 0 saves nothing.
    * Source code, diffs and plain prose pass through unchanged in auto mode.
    * If squeezing fails or saves less than 30%, the input is printed unchanged.

Standard library only. Python 3.8+.
"""
import csv
import heapq
import io
import json
import math
import os
import re
import stat
import sys
import time
from collections import Counter
from functools import lru_cache

VERSION = "1.0.0"   # this script's own version, printed by --version; not the Lembas release number
DEFAULT_THRESHOLD = 2000
DEFAULT_BUDGET = 1500
MIN_SAVING = 0.30
DEFAULT_KEEP_HOURS = 24          # how long a saved original is kept; LEMBAS_SQUEEZE_KEEP_HOURS
SAVED_NAME = re.compile(r"[0-9a-f]{12}\.(?:log|json|jsonl|csv|txt)")   # the names _cache_path gives
MAX_LINE = 300

CODE_EXTS = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".scala",
    ".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".rb", ".php", ".swift", ".m", ".sh", ".bash", ".zsh",
    ".sql", ".html", ".css", ".scss", ".vue", ".svelte", ".lua", ".pl", ".r", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".xml", ".md", ".rst", ".tex", ".dockerfile", ".tf", ".gradle",
}
DATA_TYPES = {"log", "json", "jsonl", "csv"}


def est_tokens(text):
    # Logs, JSON and CSV tokenize at roughly 2.5 to 3.5 characters per token, so 3 is a safe estimate.
    # ithildin.py uses 3.5 (documents) and scripts/count_tokens.py 4 (prose replies). All three
    # undercount Chinese, Japanese and Korean text, which runs closer to one token per character.
    return (len(text) + 2) // 3


# --------------------------------------------------------------------------- cleaning

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


OVERWRITTEN = " \u240d "     # ␍ between the states of a line that was printed over


def clean(text):
    """Remove terminal color codes, progress-bar redraws and a leading byte-order mark. Meaning is unchanged."""
    text = ANSI.sub("", text)
    if text.startswith("﻿"):       # written by Excel and many Windows tools; it hides JSON and renames the first CSV column
        text = text[1:]
    if "\r" in text and "\n" not in text:      # carriage returns are the only line breaks
        text = text.replace("\r", "\n")
    if "\r" in text:
        out = []
        for line in text.split("\n"):
            line = line.rstrip("\r")
            if "\r" in line:
                # A progress bar redraws its line, so the last state is enough, but an error or warning
                # printed in between was on screen too. States that differ only in numbers count as one.
                *before, last = line.split("\r")
                kept = {_error_key(p): p for p in before if _severity(p)}
                kept.pop(_error_key(last), None)
                line = OVERWRITTEN.join(list(kept.values()) + [last])
            out.append(line)
        text = "\n".join(out)
    return text


def wide_encoding(raw):
    """'utf-32' or 'utf-16' when the bytes start with that byte-order mark, else None. PowerShell's > writes UTF-16."""
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    return "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else None


def decode(raw):
    return raw.decode(wide_encoding(raw) or "utf-8", "replace")


def clip(line, limit=MAX_LINE):
    if len(line) <= limit:
        return line
    return f"{line[:limit]}…[+{len(line) - limit} chars]"


# --------------------------------------------------------------------------- detection

TS_START = re.compile(
    r"^\s*[\[(]?(?:\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}|\d{2}:\d{2}:\d{2}|"
    r"[A-Z][a-z]{2}\s+\d{1,2}\s\d{2}:\d{2}:\d{2}|\d{1,2}/[A-Za-z]{3}/\d{4}|1\d{9,12}\b)"
)
LEVEL = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|FATAL|CRITICAL|SEVERE|PASSED|FAILED)\b")
CODE_LINE = re.compile(
    r"^\s*(def |class |import |from \S+ import|function\b|const |let |var |return\b|if\s*\(|for\s*\(|"
    r"#\s*(?:include|define|ifn?def|undef|endif|pragma)\b|package |public |private |func |fn |use |pub |@\w+|\}|\{$)|[;{]\s*$"
)
# A place in a file, as compilers, test runners and stack traces print it: "app.c:12:7:", "--> src/lib.rs:3:5",
# 'File "x.py", line 3', "at f (x.js:1:2)". Their output quotes code; source files hardly ever have such lines.
LOCATION = re.compile(r"^\s*(?:-->\s*)?[^\s:]*[A-Za-z_][^\s:]*:\d+(?::\d+)?(?::|\s|$)|^\s+(?:at\s\S|File \")")


def _is_json_obj(line):
    line = line.strip()
    if not (line.startswith("{") and line.endswith("}")):
        return False
    try:
        json.loads(line)
        return True
    except ValueError:
        return False


def _csv_shape(lines):
    """Return a csv dialect if the lines look like a delimited table, else None."""
    sample = [l for l in lines[:60] if l.strip()]
    if len(sample) < 5:
        return None
    for delim in (",", "\t", ";", "|"):
        try:
            rows = list(csv.reader(sample, delimiter=delim))
        except csv.Error:
            continue
        widths = Counter(len(r) for r in rows)
        width, hits = widths.most_common(1)[0]
        if width >= 2 and hits >= 0.9 * len(rows):
            # Reject prose and logs that happen to contain the delimiter.
            if delim == "," and sum(bool(TS_START.match(l)) for l in sample) > len(sample) / 2:
                return None
            return delim
    return None


def detect(text, name=None, parsed=None):
    """The kind of `text`. When it is recognised by parsing it as JSON, the object is put in
    parsed["json"] (if a dict is given), so the caller does not parse a large input twice."""
    ext = os.path.splitext(name or "")[1].lower()
    if ext == ".json":
        return "json"
    if ext in (".jsonl", ".ndjson"):
        return "jsonl"
    if ext in (".csv", ".tsv"):
        return "csv"
    if ext in CODE_EXTS:
        return "code"
    stripped = text.lstrip()
    if stripped[:1] in "{[":
        try:
            obj = json.loads(stripped)
            if parsed is not None:
                parsed["json"] = obj
            return "json"
        except (ValueError, RecursionError) as exc:      # not JSON, or nested too deeply to parse
            # A log can start with a bracket too, but then the parser gives up within the first few characters.
            if parsed is not None and isinstance(exc, json.JSONDecodeError) and exc.pos > 200 and exc.msg != "Extra data":
                parsed["fault"] = _json_fault(stripped, exc)
    lines = text.split("\n")
    head = [l for l in lines[:50] if l.strip()]
    if not head:
        return "text"
    if sum(_is_json_obj(l) for l in head) >= 0.9 * len(head):
        return "jsonl"
    if any(l.startswith("diff --git") or l.startswith("@@ ") for l in head[:20]):
        return "diff"
    if _csv_shape(lines):
        return "csv"
    sample = lines[:400]
    nonblank = [l for l in sample if l.strip()] or [""]
    stamped = sum(bool(TS_START.match(l) or LEVEL.search(l)) for l in nonblank) / len(nonblank)
    codey = sum(bool(CODE_LINE.search(l)) for l in nonblank) / len(nonblank)
    if stamped >= 0.2:
        return "log"
    if codey >= 0.05:
        # Source files repeat themselves too, so the rules below would call many of them logs.
        located = sum(bool(LOCATION.match(l)) for l in nonblank) / len(nonblank)
        if located < 0.1:
            problems = sum(bool(_severity(l)) for l in nonblank) / len(nonblank)
            if codey >= 0.3 or problems < 0.15:
                return "code"
    firsts = Counter(l.split(None, 1)[0] for l in nonblank if l.split())
    if len(nonblank) >= 50 and firsts and firsts.most_common(1)[0][1] >= 0.5 * len(nonblank):
        return "log"
    if len(lines) >= 100:
        templates = {template(l) for l in lines[:2000]}
        if len(templates) <= 0.5 * min(len(lines), 2000):
            return "log"
    return "text"


# --------------------------------------------------------------------------- logs

# Error words must stand alone: "http-errors", "/api/error" and "app.error" are names, not errors.
_ALONE_L = r"(?<![-/@.\w])"
_ALONE_R = r"(?![-/\w]|\.\w)"
ERR = re.compile(
    r"(?i)" + _ALONE_L + r"(error|errors|err|fatal|critical|crit|panic|panicked|exception|traceback|"
    r"fail|failed|failing|failure|denied|refused|segfault|segmentation fault|aborted|killed|oom|oomkilled|"
    r"out of memory|no space left|undefined reference|unhandled|uncaught|timed out|timeout|"
    r"exit(?:ed)?(?: with)? (?:code|status)[:=]? ?[1-9]\d*|"
    r"[1-9]\d* failures|failures\s*[:=]\s*[1-9]\d*)" + _ALONE_R +      # with a count: "FAILURES" alone is a heading
    # Test runners mark a failure at the start of its line: TAP's "not ok 3 - name", or a cross before the name.
    r"|(?:^|\n)[ \t]*(?:not ok\b(?! [^\n]*# ?(?:todo|skip))|[✕✖✗✘×] )"
    r"|(?-i:[A-Za-z](?:Error|Exception))\b|\"\s5\d\d\s|\bHTTP/\d(?:\.\d)?\"?\s5\d\d\b"
)
WARN = re.compile(r"(?i)" + _ALONE_L + r"(warn|warning|warnings|deprecated|deprecation|retry|retrying)" + _ALONE_R +
                  r"|\"\s4\d\d\s")
# UserWarning, ResourceWarning: named like FooError above. A separate pattern, tried only on lines that
# contain "Warning": inside WARN it was tried at every position of every line, 9% of a log's squeeze time.
WARNING_CLASS = re.compile(r"[A-Za-z]Warning\b")
# The same words as ERR and WARN, looser and shorter, for the command a summary prints when it leaves some out.
GREP_ERR = ("not ok|✕|✖|✗|✘|×|no space left|undefined reference|exit(ed)?( with)? (code|status)[:=]? ?[1-9]|"
            "err|fatal|crit|panic|exception|traceback|fail|denied|refused|seg.*fault|abort|killed|oom|"
            "out of memory|unhandled|uncaught|time(d )?out|^E  |\" 5..|HTTP/[0-9.]+\"? 5")
GREP_WARN = "warn|deprecat|retry|\" 4.."
NOT_ERR = re.compile(
    r"(?i)\b(0|no) (errors?|failures?|failed|failing)\b|\b(errors?|failures?|failed)\s*[=:]\s*0\b|\bfail:? 0\b|"
    r"\bwithout errors?\b"
)
# "Failures: 3, Errors: 0" is a failure, whatever NOT_ERR finds on the line.
SOME_ERR = re.compile(
    r"(?i)\b[1-9]\d* (errors?|failures?|failed|failing)\b|\b(errors?|failures?|failed)\s*[=:]\s*[1-9]"
)
FRAME = re.compile(r"^\s+(?:at\s|File \")")
CONT = re.compile(
    r"^(\s+at\s|\s+File \"|\s+\.\.\.\s*\d+ more|Caused by:|Traceback \(|\s{2,}\S|\t\S|"
    r"[A-Za-z_][\w.]*(Error|Exception)(:|$)|During handling|The above exception)"
)
# A test's result line. The next one is a test of its own, however it is indented, not part of a failure above it.
RESULT = re.compile(r"^\s*(?:[✓✔√✕✖✗✘×] |(?:not )?ok \d|--- [A-Z]+: )")
NORM = [
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), "<ts>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b[a-z][\w+.-]{0,30}://\S+", re.I), "<url>"),   # bounded: * is quadratic on "a.a.a.a..."
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b"), "<ip>"),
]
_WORD = re.compile(r"^[A-Za-z_'\"()\[\]<>]+[:,;.]?$")
_VAR = re.compile(r"[\d@%=]")  # tokens with digits, @, % or = vary between lines; routes like /api/cart don't


def template(line, limit=160):
    """Reduce a log line to its pattern: variable tokens (numbers, paths, ids, k=v values) become <*>."""
    for rx, rep in NORM:
        line = rx.sub(rep, line)
    out = []
    for tok in line.split():
        if _WORD.match(tok) or tok in ("<ts>", "<id>", "<url>", "<ip>") or not _VAR.search(tok):
            out.append(tok)
        elif "=" in tok:
            out.append(tok.split("=", 1)[0] + "=<*>")
        elif out and out[-1] == "<*>":
            continue
        else:
            out.append("<*>")
    return " ".join(out)[:limit]


PYTEST_E = re.compile(r"^E\s{2,}\S")


# The numbers that tell one failure from another: an HTTP status, or a process's exit code.
CODE = re.compile(
    r"(?i)(?:(?:\b|_)(?:status|returned|http(?:/\d(?:\.\d)?)?)|(?:\b|_|status)code)[\"']?\s?[:=]?\s?[\"']?[1-5]\d\d\b"
    r"(?!\.\d| (?:rows?|records?|results?|items?|entries|lines?|bytes|ms)\b)|"
    r"\bexit(?:ed)?(?: with)? (?:code|status)[:=]? ?\d{1,3}\b|\"\s[45]\d\d\b"
)
_KEEP = str.maketrans("0123456789", "".join(chr(0xE000 + d) for d in range(10)))   # digits that \d does not match


def _error_key(line):
    """Grouping key for error lines: keep file paths, words and status codes, vary only other numbers and ids."""
    for rx, rep in NORM:
        line = rx.sub(rep, line)
    line = CODE.sub(lambda m: m.group().translate(_KEEP), line)
    return re.sub(r"\d+", "<n>", line).strip()


TRACE = re.compile(r"\s+(?:at\s|File \"|from\s\S+:\d)")
# What varies between two traces through the same code: line numbers, addresses and generated names.
TRACE_VARIES = re.compile(r"(?:, line |:line |:)\d+(?::\d+)?|0x[0-9a-fA-F]+|\$\d+|\d{3,}")


def _trace_key(block):
    """The files and functions of a block's stack frames. Each counts once, so the depth of a recursion does not matter."""
    return tuple(dict.fromkeys(TRACE_VARIES.sub("", l) for l in block if TRACE.match(l)))


def _severity(line):
    if OVERWRITTEN in line:
        return max(map(_severity, line.split(OVERWRITTEN)))
    if PYTEST_E.match(line):
        return 2
    if ERR.search(line) and (not NOT_ERR.search(line) or SOME_ERR.search(line)):
        return 2
    if WARN.search(line) or ("Warning" in line and WARNING_CLASS.search(line)):
        return 1
    return 0


def _distinct_errors(pairs):
    """{key: [position of the first, count]} for the error lines among (position, line) pairs."""
    found = {}
    for k, line in pairs:
        if _severity(line) == 2:
            found.setdefault(_error_key(line), [k, 0])[1] += 1
    return found


def clip_event(line, limit=MAX_LINE):
    """clip() for an error or warning: when what makes it one lies past the limit, show that part too."""
    if len(line) <= limit:
        return line
    if OVERWRITTEN in line:
        *states, last = line.split(OVERWRITTEN)
        more = [f"[{len(states) - 8} more errors on this line]"] if len(states) > 8 else []
        return OVERWRITTEN.join([clip_event(s, limit) for s in states[:8]] + more + [clip_event(last, limit)])
    m = ERR.search(line) or WARN.search(line)
    if m is None or m.end() <= limit:
        return clip(line, limit)
    head = limit // 3
    start = max(head, m.start() - 20)
    end = start + limit - head
    tail = f"…[+{len(line) - end} chars]" if end < len(line) else ""
    return f"{line[:head]}…[{start - head} chars]…{line[start:end]}{tail}"


def _trace_cut(lines):
    """True when the log stops inside a stack trace: a Python traceback without the exception that ends it,
    or a Java or JavaScript frame without its closing bracket."""
    k = len(lines) - 1
    if k > 0 and re.match(r"\s+at\s", lines[k]) and ")" not in lines[k]:
        # A whole JavaScript frame can do without brackets; a Java frame, known by the one before, cannot.
        return "(" in lines[k] or bool(re.match(r"\s+at .*\((?:[\w$]+\.(?:java|kt|scala)\b|Native Method|Unknown Source)", lines[k - 1]))
    while k >= 0 and lines[k][:1] in (" ", "\t"):
        k -= 1
    return k >= 0 and lines[k].endswith("Traceback (most recent call last):")


def squeeze_log(text, budget):
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    n = len(lines)
    cut = _trace_cut(lines)
    sev = [_severity(l) for l in lines]
    tpl = [template(l) for l in lines]
    tcount = Counter(tpl)

    # Group error events (an error line plus its stack trace) and warnings by template.
    events = {}   # (severity, template, stack frames) -> dict(first=(start, end), count, last, sev)
    order = []
    messages = set()   # the first two parts of those keys
    nested = set()   # keys of the errors inside a block that is shown
    event_lines = set()

    def is_event(k):       # a stack frame inside a class called FooException is not an error of its own
        return sev[k] and not FRAME.match(lines[k])

    def event_key(k):
        return sev[k], _error_key(lines[k]) if sev[k] == 2 else template(lines[k], None)

    i = 0
    while i < n:
        if sev[i]:
            start, j = i, i + 1
            if sev[i] == 2:
                while j < n and j - start < 60 and CONT.match(lines[j]) and not RESULT.match(lines[j]):
                    j += 1
            event_lines.update(range(start, j))
            message = event_key(i)
            messages.add(message)
            key = (*message, _trace_key(lines[start + 1 : j]))
            ev = events.get(key)
            if ev is None:
                # Keep up to 3 lines before the first occurrence: they usually show what led to it.
                pre = start
                while (pre > 0 and start - pre < 3 and lines[pre - 1].strip() and not sev[pre - 1]
                       and tcount[tpl[pre - 1]] <= 20):
                    pre -= 1
                events[key] = {"first": (start, j - 1), "pre": pre, "count": 1, "last": start, "sev": sev[i]}
                order.append(key)
                nested.update(event_key(k) for k in range(start + 1, j) if is_event(k))
            else:
                ev["count"] += 1
                ev["last"] = start
                # Only the first block is shown, so an error this one adds needs an entry of its own.
                for k in range(start + 1, j):
                    sub = event_key(k) if is_event(k) else None
                    if sub and sub not in nested and sub not in messages:
                        messages.add(sub)
                        sub = (*sub, ())
                        events[sub] = {"first": (k, k), "pre": k, "count": 1, "last": k, "sev": sev[k]}
                        order.append(sub)
            i = j
        else:
            i += 1

    def render(head_n, tail_n, max_err, max_warn, trace_cap, top_k):
        shown = set()
        notes = {}
        for k in range(min(head_n, n)):
            shown.add(k)
        for k in range(max(0, n - tail_n), n):
            shown.add(k)
        errs = [k for k in order if k[0] == 2]
        warns = [k for k in order if k[0] == 1]
        extra = []
        for key in errs[:max_err] + warns[:max_warn]:
            ev = events[key]
            s, e = ev["first"]
            if key[0] == 2:
                shown.update(range(ev["pre"], s))
            span = list(range(s, e + 1))
            if len(span) > trace_cap:
                keep_head = trace_cap // 2
                middle = span[keep_head:-(trace_cap - keep_head)]
                span = span[:keep_head] + span[-(trace_cap - keep_head):]
                # "Caused by: ..." often sits in the middle, and it is the line that matters most.
                known = {event_key(k) for k in span}
                causes = {}
                for k in middle:
                    if is_event(k) and event_key(k) not in known:
                        causes.setdefault(event_key(k), k)
                room = max(3, trace_cap // 3)
                left = f", {len(causes) - room} of them distinct errors" if len(causes) > room else ""
                notes[span[keep_head - 1]] = f"      …[{len(middle) - min(len(causes), room)} trace lines omitted{left}]"
                span = sorted(span + list(causes.values())[:room])
            shown.update(span)
            if ev["count"] > 1:
                notes[span[-1]] = (notes.get(span[-1], "") + "\n" if span[-1] in notes else "") + \
                    f"      [this {'error' if key[0] == 2 else 'warning'} repeats {ev['count']}× in total, last at L{ev['last'] + 1}]"
        hidden_err = len(errs) - min(len(errs), max_err)
        hidden_warn = len(warns) - min(len(warns), max_warn)
        if hidden_err:
            extra.append(f"[{hidden_err} more distinct error messages not shown: grep -n -i -E '{GREP_ERR}' the original]")
        if hidden_warn:
            extra.append(f"[{hidden_warn} more distinct warnings not shown: grep -n -i -E '{GREP_WARN}' the original]")

        out = []
        prev = -1
        for k in sorted(shown):
            if k > prev + 1:
                out.append(f"  … L{prev + 2}–L{k}: {k - prev - 1} lines collapsed (see summary below)")
            out.append(f"L{k + 1} {clip_event(lines[k]) if sev[k] else clip(lines[k])}")
            if k in notes:
                out.append(notes[k])
            prev = k
        if prev < n - 1:
            out.append(f"  … L{prev + 2}–L{n}: {n - prev - 1} lines collapsed")
        if cut:
            out.append("! The log stops inside a stack trace, so it looks cut off: the rest of that trace is missing")
        out.extend(extra)

        rest = Counter()
        first_at = {}
        for k in range(n):
            if k not in shown and k not in event_lines and lines[k].strip():
                t = tpl[k]
                rest[t] += 1
                first_at.setdefault(t, k)
        if rest:
            out.append(f"Collapsed lines: {sum(rest.values())} lines in {len(rest)} patterns. Most common (count × first example):")
            for t, c in rest.most_common(top_k):
                out.append(f"  {c}× L{first_at[t] + 1} {clip(lines[first_at[t]], 200)}")
            if len(rest) > top_k:
                out.append(f"  … {len(rest) - top_k} rarer patterns")
        return "\n".join(out)

    levels = [
        (5, 15, 40, 15, 30, 12),
        (4, 12, 30, 10, 24, 10),
        (3, 10, 25, 6, 18, 8),
        (3, 8, 20, 4, 14, 6),
        (2, 5, 15, 3, 10, 4),
    ]
    body = ""
    for lv in levels:
        body = render(*lv)
        if est_tokens(body) <= budget:
            break
    n_err = sum(e["count"] for k, e in events.items() if k[0] == 2)
    n_warn = sum(e["count"] for k, e in events.items() if k[0] == 1)
    kinds = sum(1 for k in events if k[0] == 2)
    # Errors are recognised by their words, so finding none does not prove that nothing failed.
    errors = f"{n_err:,} error lines ({kinds} distinct)" if n_err else "no lines matched the error words"
    facts = f"{n:,} lines, {errors}, {n_warn:,} warnings"
    return body, facts


# --------------------------------------------------------------------------- JSON

ERR_KEYS = {"error", "errors", "err", "exception", "failure", "fault", "stacktrace", "stack_trace"}
TEXT_KEYS = {"log", "message", "msg", "line", "_unparsed_line"}      # fields that hold a log line
STATUS_KEYS = re.compile(r"(?i)^(status|state|result|level|severity|conclusion|outcome|health)$")
CODE_KEYS = re.compile(r"(?i)^(status_?code|http_?status|code|status)$")
BAD_VALUE = re.compile(r"(?i)\b(error|fail(ed|ure)?|fatal|critical|denied|timeout|timed.out|cancel(l)?ed|unhealthy|down)\b")
# What Kubernetes gives as the "reason" a container is waiting or has stopped, when that is a failure.
BAD_REASON = re.compile(r"(?i)^(\w*(backoff|error)|errimage\w+|oomkilled|evicted|deadlineexceeded|containercannotrun)$")


def _scalar(v):
    return v is None or isinstance(v, (str, int, float, bool))


def _fmt(v, str_len):
    if isinstance(v, str):
        s = json.dumps(v if len(v) <= str_len else v[:str_len], ensure_ascii=False)
        return s if len(v) <= str_len else f"{s}…(+{len(v) - str_len} chars)"
    return json.dumps(v)


def _flatten(obj, prefix="", depth=0, out=None):
    out = {} if out is None else out
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict) and depth < 2:
            _flatten(v, key + ".", depth + 1, out)
        else:
            out[key] = v
    return out


def _is_bad(item):
    return isinstance(item, dict) and _bad_field(_flatten(item)) is not None


@lru_cache(maxsize=4096)
def _key_roles(key):
    """Whether a field name is an error, status or code field. Arrays repeat the same few names
    thousands of times, so this is worked out once per name."""
    leaf = key.rsplit(".", 1)[-1]
    return leaf.lower() in ERR_KEYS, bool(STATUS_KEYS.match(leaf)), bool(CODE_KEYS.match(leaf))


@lru_cache(maxsize=4096)
def _is_text_key(key):
    return key.rsplit(".", 1)[-1].lower() in TEXT_KEYS


@lru_cache(maxsize=4096)
def _is_level_key(key):
    return key.rsplit(".", 1)[-1].lower() in ("level", "severity")


def _is_bad_reason(key, v):
    return isinstance(v, str) and key.endswith("reason") and key.rsplit(".", 1)[-1] == "reason" and bool(BAD_REASON.match(v))


def _bad_field(flat, has_level=False):
    """The first field of a flattened object that says something failed, or None."""
    texts = []
    for k, v in flat.items():
        is_err, is_status, is_code = _key_roles(k)
        has_level = has_level or (is_status and _is_level_key(k))
        if isinstance(v, str) and _is_text_key(k):
            texts.append(k)
        if is_err and v not in (None, "", [], {}, False, 0):
            return k
        if is_status and isinstance(v, str) and BAD_VALUE.search(v):
            return k
        if is_code and isinstance(v, int) and not isinstance(v, bool) and 400 <= v <= 599:
            return k
        if _is_bad_reason(k, v):
            return k
    # Container logs hold a whole log line in one field. A record that states its own level is taken at its word.
    if has_level:
        return None
    # One search over the whole text rules most records out, before the slower check line by line.
    for k in texts:
        v = flat[k]
        if (ERR.search(v) or v.startswith("E  ") or "\nE  " in v) and any(_severity(line) == 2 for line in v.split("\n")):
            return k
    return None


def _failure_kind(flat):
    """What a failing item says went wrong, with numbers and ids left out, so repeats can be told from new failures."""
    return tuple((k, _error_key(str(v))) for k, v in flat.items()
                 if any(_key_roles(k)) or _is_text_key(k) or _is_bad_reason(k, v))


MAX_NESTED = 20      # distinct nested failures looked for in one item


def _nested_failures(item, flat):
    """Failures inside the lists of an item, and below the levels _flatten reaches: [(place, flat object, its bad field)],
    the first of each kind. A place is (parent place, object or list, key), which _place_path writes out."""
    if flat is None:
        todo, has_level = [(item, None)], False
    else:
        todo = [(v, (None, item, k)) for k, v in flat.items() if v and isinstance(v, (list, dict)) and not _key_roles(k)[0]]
        if not todo:
            return []
        has_level = any(map(_is_level_key, flat))
    found = {}
    todo.reverse()
    while todo and len(found) < MAX_NESTED:      # a stack, not recursion: JSON can be nested thousands deep
        v, place = todo.pop()
        if isinstance(v, list):
            todo.extend((v[i], (place, v, i)) for i in range(len(v) - 1, -1, -1) if isinstance(v[i], (list, dict)))
            continue
        inner = _flatten(v)
        bad = _bad_field(inner, has_level)
        if bad is not None:
            found.setdefault(_failure_kind(inner), ((place, v, bad), inner, bad))
        todo.extend([(x, (place, v, k)) for k, x in inner.items()
                     if x and isinstance(x, (list, dict)) and not _key_roles(k)[0]][::-1])
    return list(found.values())


def _jq_key(name):
    return f".{name}" if re.match(r"^[A-Za-z_]\w*$", str(name)) else f"[{json.dumps(name)}]"


def _names(obj, key):
    """The separate field names behind a key that _flatten joined with dots."""
    if key in obj:
        return [key]
    for k, v in obj.items():
        if isinstance(v, dict) and key.startswith(f"{k}."):
            rest = _names(v, key[len(k) + 1:])
            if rest:
                return [k, *rest]
    return []


def _place_path(place, base):
    steps = []
    while place:
        place, obj, key = place
        steps.append(f"[{key}]" if isinstance(key, int) else "".join(map(_jq_key, _names(obj, key))))
    path = base + "".join(reversed(steps))
    return path if path.startswith(".") else "." + path


def _check(item, nested=True):
    """(flat, nested failures, kind) of one array item or object value; the kind is None if nothing in it looks like a failure."""
    flat = _flatten(item) if isinstance(item, dict) else None
    inner = _nested_failures(item, flat) if nested and isinstance(item, (dict, list)) else []
    if inner:
        return flat, inner, (_failure_kind(flat or {}), *(_failure_kind(f) for _, f, _ in inner))
    if flat is not None and _bad_field(flat) is not None:
        return flat, inner, (_failure_kind(flat),)
    return flat, inner, None


def _is_name(key):
    return key.lower() in ("id", "name", "key", "uuid", "metadata.name")


def _bad_repr(item, limit, inner=(), base=""):
    """One line per failing item with the identifying and error fields first, so clipping never hides them.
    Nested failures follow the item's name, each with its full path."""
    def field(k, v):
        return f"{k}={json.dumps(v, ensure_ascii=False)}"

    flat = _flatten(item) if isinstance(item, dict) else {}
    if not flat and not inner:
        return clip(json.dumps(item, ensure_ascii=False), limit)

    def rank(k):
        parts = k.lower().split(".")
        if _is_name(k):
            return 0
        if parts[0] in ERR_KEYS or parts[-1] in ERR_KEYS or STATUS_KEYS.match(parts[-1]) or CODE_KEYS.match(parts[-1]):
            return 1
        return 2
    keys = sorted(flat, key=rank)
    parts = [field(k, flat[k]) for k in keys]
    if inner:
        said = []
        for place, f, bad in inner[:3]:
            name = next((f" ({field(k, f[k])})" for k in f if _is_name(k) and k != bad), "")
            said.append(clip(field(_place_path(place, base), f[bad]), 200) + clip(name, 60))
        if len(inner) > 3:
            said.append(f"{len(inner) - 3}{'+' if len(inner) == MAX_NESTED else ''} more kinds of failure inside")
        names = sum(map(_is_name, keys))
        parts = [clip(p, 60) for p in parts[:names]] + said + parts[names:]
    return clip("; ".join(parts), limit)


def _type(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, (int, float)):
        return "num"
    if isinstance(v, str):
        return "str"
    if isinstance(v, list):
        return "array"
    return "object"


def _num(x):
    return f"{x:,.4g}" if isinstance(x, float) else f"{x:,}"


def _field_summary(values, total, str_len):
    present = len(values)
    types = Counter(_type(v) for v in values)
    nulls = types.pop("null", 0)
    parts = ["/".join(t for t, _ in types.most_common()) or "null", f"{present}/{total}"]
    if nulls:
        parts.append(f"{nulls} null")
    vals = [v for v in values if _scalar(v) and v is not None]
    if vals:
        # True == 1 and False == 0 in Python, so booleans are counted under a key of their own.
        distinct = Counter((isinstance(v, bool), round(v, 6) if isinstance(v, float) else v) for v in vals)
        nums = [v for v in vals if isinstance(v, (int, float)) and not isinstance(v, bool)]
        if len(distinct) <= 8:
            parts.append(", ".join(f"{_fmt(v, 40)}×{c}" for (_, v), c in distinct.most_common()))
        elif nums and len(nums) == len(vals):
            uniq = " (unique)" if len(distinct) == len(vals) else ""
            parts.append(f"{_num(min(nums))}…{_num(max(nums))}{uniq}")
        else:
            uniq = "unique" if len(distinct) == len(vals) else f"{len(distinct):,} distinct"
            ex = ", ".join(_fmt(v, str_len) for (_, v), _ in distinct.most_common(2))
            parts.append(f"{uniq}, e.g. {ex}")
    lists = [v for v in values if isinstance(v, list)]
    if lists:
        lens = [len(v) for v in lists]
        inner = Counter(_type(x) for v in lists for x in v[:50])
        parts.append(f"len {min(lens)}–{max(lens)}" + (f" of {inner.most_common(1)[0][0]}" if inner else ""))
    return ", ".join(parts)


def _array_facts(arr, cache, nested):
    """What _render_array needs about an array that does not depend on the detail level. squeeze_json
    renders at up to five levels, so this is worked out once per array: each object is flattened once,
    for both its fields and the failure check, and each field's values are gathered in one pass.
    bad maps the index of each failing item to its nested failures."""
    if id(arr) in cache:
        return cache[id(arr)]
    flats, bad, kinds = [], {}, {}
    for i, x in enumerate(arr):
        flat, inner, kind = _check(x, nested)
        if flat is not None:
            flats.append(flat)
        if kind is not None:
            bad[i] = inner
            kinds.setdefault(kind, i)
    values = {}   # field -> its values, in item order; keys in order of first appearance
    for flat in flats:
        for k, v in flat.items():
            values.setdefault(k, []).append(v)
    cache[id(arr)] = flats, values, bad, list(kinds.values())
    return cache[id(arr)]


def _render_failures(obj, path, L, out, pad, cache):
    """Report the failures in an object that is not printed in full."""
    if id(obj) not in cache:
        bad, kinds = {}, {}
        for k, v in obj.items():
            item = {k: v} if _scalar(v) else v
            _, inner, kind = _check(item)
            if kind is not None:
                bad[k] = item, inner
                kinds.setdefault(kind, k)
        cache[id(obj)] = bad, list(kinds.values())
    bad, kinds = cache[id(obj)]
    if bad:
        names = ", ".join(clip(json.dumps(k, ensure_ascii=False), 60) for k in list(bad)[:6])
        out.append(f"{pad}values that look like errors or failures: {len(bad)} (keys {names}{'…' if len(bad) > 6 else ''})")
        for k in _pick(bad, kinds, L["bad"]):
            item, inner = bad[k]
            out.append(f"{pad}  [{json.dumps(k, ensure_ascii=False)}] {_bad_repr(item, L['line'], inner, path + _jq_key(k))}")


def _pick(bad, kinds, most):
    """Which failures to print: one of each kind comes first, so a common failure cannot crowd out a rare one."""
    picked = set(kinds[:most])
    more = [k for k in list(bad)[: 2 * most] if k not in picked]
    picked.update(more[: most - len(picked)])
    return [k for k in bad if k in picked]


def _render_json(v, path, depth, L, out, ind, cache):
    pad = "  " * ind
    if isinstance(v, dict):
        if depth >= L["depth"]:
            out.append(f"{pad}{{{len(v)} keys: {', '.join(list(v)[:10])}}}")
            _render_failures(v, path, L, out, pad, cache)
            return
        keys = list(v)
        if len(keys) > L["keys"]:
            tail_keys = keys[-3:]
            hidden = len(keys) - L["keys"]
            keys_shown = keys[: L["keys"] - 3]
        else:
            tail_keys, hidden, keys_shown = [], 0, keys
        for idx, k in enumerate(keys_shown + tail_keys):
            if hidden and idx == len(keys_shown):
                out.append(f"{pad}… {hidden} keys not shown (first: {keys[len(keys_shown)]}, last: {keys[-4]}); last 3 keys:")
            x = v[k]
            sub = path + _jq_key(k)
            if _scalar(x):
                out.append(f"{pad}{k}: {_fmt(x, L['str'])}")
            elif isinstance(x, dict) and not x:
                out.append(f"{pad}{k}: {{}}")
            elif isinstance(x, dict):
                out.append(f"{pad}{k}:")
                _render_json(x, sub, depth + 1, L, out, ind + 1, cache)
            else:
                _render_array(x, sub, depth + 1, L, out, ind, k, cache)
        if hidden:
            _render_failures(v, path, L, out, pad, cache)
    elif isinstance(v, list):
        _render_array(v, path, depth, L, out, ind, None, cache)
    else:
        out.append(f"{pad}{_fmt(v, L['str'])}")


def _render_array(arr, path, depth, L, out, ind, label, cache):
    pad = "  " * ind
    name = f"{label}: " if label is not None else ""
    n = len(arr)
    if n == 0:
        out.append(f"{pad}{name}[]")
        return
    if all(_scalar(x) for x in arr):
        if n <= 8:
            out.append(f"{pad}{name}[{', '.join(_fmt(x, L['str']) for x in arr)}]")
        else:
            out.append(f"{pad}{name}array[{n}] at {path or '.'}: {_field_summary(arr, n, L['str'])}")
            if id(arr) not in cache:
                cache[id(arr)] = _distinct_errors((i, x) for i, x in enumerate(arr) if isinstance(x, str))
            found = cache[id(arr)]
            if found:
                out.append(f"{pad}  strings that look like errors: {sum(c for _, c in found.values())} ({len(found)} distinct)")
                for i, _ in list(found.values())[: L["bad"]]:
                    out.append(f"{pad}  [{i}] {clip_event(arr[i], L['line'])}")
        return
    # kinds: the first item of each distinct failure. Lists inside lists can go thousands deep, and the search
    # from the outer ones already covers them all.
    flats, values, bad, kinds = _array_facts(arr, cache, nested=depth <= 6)
    out.append(f"{pad}{name}array[{n}] of {'objects' if len(flats) == n else 'mixed'} at {path or '.'}")
    pad2 = pad + "  "
    if flats and depth < L["depth"] + 1:
        keys = list(values)
        out.append(f"{pad2}fields ({len(keys)}):")
        rare_below = max(1, 0.05 * len(flats)) if len(flats) >= 20 else 0
        shown = 0
        for k in keys:
            vals = values[k]
            if len(vals) < rare_below:
                continue  # rare fields are listed separately
            if shown >= L["fields"]:
                break
            out.append(f"{pad2}  {k}: {_field_summary(vals, len(flats), L['str'])}")
            shown += 1
        common = [k for k in keys if len(values[k]) >= rare_below]
        if len(common) > shown:
            out.append(f"{pad2}  … +{len(common) - shown} more fields: {', '.join(common[shown:shown + 12])}")
        rare = [k for k in keys if k not in common]
        if rare:
            desc = []
            for k in rare[:6]:
                idx = [i for i, f in enumerate(flats) if k in f][:4]
                desc.append(f"{k} (in {len(values[k])} items, e.g. [{', '.join(map(str, idx))}])")
            out.append(f"{pad2}rare fields: {'; '.join(desc)}")
    if L["samples"]:
        out.append(f"{pad2}[0]:")
        _render_json(arr[0], f"{path}[0]", depth + 1, L, out, ind + 2, cache)
    if bad:
        picked = _pick(bad, kinds, L["bad"])
        distinct = f"{len(kinds)} distinct, " if 1 < len(kinds) and len(bad) > len(picked) else ""
        out.append(f"{pad2}items that look like errors or failures: {len(bad)} ({distinct}indexes {', '.join(map(str, list(bad)[:12]))}{'…' if len(bad) > 12 else ''})")
        for i in picked:
            out.append(f"{pad2}  [{i}] {_bad_repr(arr[i], L['line'], bad[i], f'{path}[{i}]')}")
    if n > 1 and L["samples"]:
        out.append(f"{pad2}[{n - 1}] {clip(json.dumps(arr[-1], ensure_ascii=False), L['line'])}")


def squeeze_json(obj, budget, kind="json"):
    levels = [
        dict(depth=6, keys=40, fields=40, str=120, samples=1, bad=8, line=400),
        dict(depth=5, keys=25, fields=25, str=80, samples=1, bad=5, line=300),
        dict(depth=4, keys=15, fields=18, str=60, samples=1, bad=3, line=220),
        dict(depth=3, keys=10, fields=12, str=40, samples=0, bad=3, line=160),
        dict(depth=2, keys=8, fields=8, str=30, samples=0, bad=2, line=120),
    ]
    body = ""
    cache = {}   # per-array facts shared by every detail level; obj is alive throughout, so ids are stable
    for L in levels:
        out = []
        _render_json(obj, "", 0, L, out, 0, cache)
        body = "\n".join(out)
        if est_tokens(body) <= budget:
            break
    if isinstance(obj, list):
        facts = f"top level: array of {len(obj):,}"
    elif isinstance(obj, dict):
        facts = f"top level: object with {len(obj):,} keys"
    else:
        facts = "scalar"
    return body, facts


# --------------------------------------------------------------------------- CSV

NULLS = {"", "na", "n/a", "null", "none", "nan", "nil", "-", "#n/a"}
INT_RE = re.compile(r"^[+-]?\d{1,18}$")
FLOAT_RE = re.compile(r"^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$")
DATE_RE = re.compile(r"^\d{4}[-/]\d{2}[-/]\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?)?$")
BOOL = {"true", "false", "yes", "no", "t", "f", "y", "n"}


THOUSANDS_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$")
CURRENCY = "$€£"


def _num_value(s):
    """The number a cell holds, or None. Accepts a currency symbol, a sign before it and thousands separators."""
    s = s.strip()
    sign = ""
    if s[:1] in ("+", "-") and s[1:2] and s[1:2] in CURRENCY:      # -$5.00
        sign, s = s[0], s[1:]
    # The symbol comes off first, so that "$1,234.56" is seen as a number with separators.
    s = sign + s.lstrip(CURRENCY).lstrip()
    if "," in s and THOUSANDS_RE.match(s):
        s = s.replace(",", "")
    return float(s) if FLOAT_RE.match(s) else None


MAX_NOT_NUMBERS = 0.1       # a column with a larger share of other cells is text


def _num_values(cells):
    """(every cell as a number, positions of those that are not), or (None, []) as soon as too many are not.
    Each cell is parsed once."""
    out, bad = [], []
    most = len(cells) * MAX_NOT_NUMBERS
    for i, v in enumerate(cells):
        x = _num_value(v)
        if x is None:
            bad.append(i)
            if len(bad) > most:
                return None, []
        else:
            out.append(x)
    return out, bad


def _not_numbers(cells):
    """The line about cells, as (text, line number), that a numeric column's figures leave out."""
    seen = {}
    for v, ln in cells:
        seen.setdefault(v, [ln, 0])[1] += 1
    ex = [f"{_fmt(v, 30)} at L{ln}" if c == 1 else f"{_fmt(v, 30)}×{c}, first at L{ln}" for v, (ln, c) in list(seen.items())[:5]]
    more = f"; {len(seen) - 5} more kinds" if len(seen) > 5 else ""
    what = "1 cell is not a number and is" if len(cells) == 1 else f"{len(cells):,} cells are not numbers and are"
    return f"{what} left out of these figures: {'; '.join(ex)}{more}"


def _numfmt(x):
    if isinstance(x, int):
        return f"{x:,}"                 # exact at any size; a float would round an 18-digit ID
    if x == int(x) and abs(x) < 1e15:
        return f"{x:,.0f}"
    return f"{x:,.2f}" if abs(x) >= 100 else f"{x:,.6g}"


def _profile_column(vals, line_nos, str_len):
    total = len(vals)
    present = [(s, ln) for s, ln in ((v.strip(), ln) for v, ln in zip(vals, line_nos)) if s.lower() not in NULLS]
    nulls = total - len(present)
    p = [v for v, _ in present]
    if not p:
        return "empty", nulls, "all null", []
    flags = []
    if all(INT_RE.match(v) for v in p):
        kind = "int"
        # Whole-number columns stay integers, so IDs and counts beyond 2**53 keep every digit.
        nums = [int(v) for v in p]
    else:
        nums, bad = _num_values(p)
        if bad:
            flags.append(_not_numbers([present[i] for i in bad]))
            left_out = set(bad)
            present = [c for i, c in enumerate(present) if i not in left_out]
            p = [v for v, _ in present]
        if nums and all(INT_RE.match(v) for v in p):
            nums = [int(v) for v in p]
        kind = ("int" if nums and isinstance(nums[0], int) else "float" if nums is not None else "date" if all(DATE_RE.match(v) for v in p)
                else "bool" if all(v.lower() in BOOL for v in p) else "text")
    distinct = Counter(p)
    if kind in ("int", "float"):
        lo, hi = min(nums), max(nums)
        fmt = _numfmt
        unique = len(distinct) == len(p)
        if unique and kind == "int" and len(p) > 20:
            summary = f"{fmt(lo)}…{fmt(hi)}, unique (likely an ID)"
        else:
            # fsum is correctly rounded. Plain sum() on floats is only accurate from Python 3.12, so
            # using it would make the same file print different totals on different versions.
            total = sum(nums) if kind == "int" else math.fsum(nums)
            import statistics   # here, not at the top: the hook imports this module on every tool call
            summary = (f"min {fmt(lo)}, max {fmt(hi)}, mean {fmt(statistics.fmean(nums))}, "
                       f"median {fmt(statistics.median(nums))}, sum {fmt(total)}")
            if len(distinct) <= 6:
                summary = ", ".join(f"{v}×{c}" for v, c in distinct.most_common()) + "; " + summary
            # Flag a value only when it is far from everything else (a shifted decimal, a sentinel
            # like -1 or 999999). Skewed but real distributions don't trigger this.
            # Only the two largest and two smallest are needed, so no full sort. Ties go to the last
            # maximum and the first minimum, by position in the file.
            if len(nums) >= 10:
                order = range(len(nums))
                i_top, i_nxt = heapq.nlargest(2, order, key=lambda i: (nums[i], i))
                top, top_ln, nxt = nums[i_top], present[i_top][1], nums[i_nxt]
                if nxt > 0 and top >= 5 * nxt:
                    flags.append(f"max {fmt(top)} at L{top_ln} is {top / nxt:,.1f}× the next largest ({fmt(nxt)})")
                i_bot, i_nxt = heapq.nsmallest(2, order, key=lambda i: (nums[i], i))
                bot, bot_ln, nxt_lo = nums[i_bot], present[i_bot][1], nums[i_nxt]
                if bot < 0 <= nxt_lo:
                    flags.append(f"min {fmt(bot)} at L{bot_ln} is the only negative value")
    elif kind == "date":
        summary = f"{min(p)} … {max(p)}, {len(distinct):,} distinct"
    elif len(distinct) <= 12:
        summary = ", ".join(f"{_fmt(v, 30)}×{c}" for v, c in distinct.most_common())
    else:
        top = [(v, c) for v, c in distinct.most_common(4) if c > 1]
        uniq = "unique" if len(distinct) == len(p) else f"{len(distinct):,} distinct"
        lens = [len(v) for v in p]
        summary = uniq + (f", length {min(lens)}–{max(lens)}" if min(lens) != max(lens) else "")
        if top:
            summary += "; top " + ", ".join(f"{_fmt(v, str_len)}×{c}" for v, c in top)
        else:
            summary += f"; e.g. {_fmt(p[0], str_len)}"
    return kind, nulls, summary, flags


def _last_row_cut(data):
    """True when the last cell of the last row is shorter than the form that all others in its column share:
    the same length, or the same number of decimals. Values of varying form give no such sign."""
    last = data[-1][-1].strip()
    others = [r[-1].strip() for r in data[:-1] if len(r) == len(data[-1])]
    if not last:
        return len(others) >= 20 and all(others)
    others = [v for v in others if v.lower() not in NULLS]
    if len(others) < 20:
        return False
    # A few cells that are not numbers do not hide the form of the rest, just as in the column's figures.
    nums = [v for v in others if FLOAT_RE.match(v)]
    numbers = len(others) - len(nums) <= len(others) * MAX_NOT_NUMBERS
    if numbers:
        others = nums
    if numbers and not FLOAT_RE.match(last):        # "ERR" is not the start of a number
        return False
    if len({len(v) for v in others}) == 1 and len(last) < len(others[0]):
        return True
    decimals = {len(v.partition(".")[2]) for v in others}
    return numbers and len(decimals) == 1 and len(last.partition(".")[2]) < min(decimals)


def squeeze_csv(text, budget):
    lines = text.split("\n")
    delim = _csv_shape(lines) or ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows, line_nos = [], []
    start = 1       # the line the next row starts on; line_num is the one the last row ended on
    for row in reader:
        if row:
            rows.append(row)
            line_nos.append(start)
        start = reader.line_num + 1
    if len(rows) < 2:
        raise ValueError("not enough rows")
    try:
        has_header = csv.Sniffer().has_header("\n".join(lines[:20]))
    except csv.Error:
        has_header = True
    first = rows[0]
    if not has_header and all(_num_value(c) is None for c in first):
        has_header = True
    header = first if has_header else [f"col{i + 1}" for i in range(len(first))]
    data, data_ln = (rows[1:], line_nos[1:]) if has_header else (rows, line_nos)
    ncol = len(header)
    ragged = [(ln, len(r)) for r, ln in zip(data, data_ln) if len(r) != ncol]

    # Many programs leave out the last line break, so that alone does not show that a file was cut off.
    cut = not text.endswith("\n") and data and len(data[-1]) == ncol and _last_row_cut(data)

    profiles = []
    for c, name in enumerate(header):
        vals = [r[c] if c < len(r) else "" for r in data]
        profiles.append((name,) + _profile_column(vals, data_ln, 40))

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delim, lineterminator="\n")

    def row_text(r, ln):
        buf.seek(0)
        buf.truncate()
        w.writerow(r)
        return f"L{ln} {clip(buf.getvalue().rstrip(), 400)}"

    def render(head_rows, tail_rows, max_cols):
        out = [f"columns ({ncol}), {len(data):,} data rows" + (f", delimiter {delim!r}" if delim != "," else "") + ":"]
        for name, kind, nulls, summary, flags in profiles[:max_cols]:
            null_txt = f", {nulls:,} null" if nulls else ""
            out.append(f"  {clip(name, 60)} ({kind}{null_txt}): {summary}")
            for f in flags:
                out.append(f"    ! {f}")
        if ncol > max_cols:
            out.append(f"  … +{ncol - max_cols} more columns: {', '.join(header[max_cols:max_cols + 20])}")
        if ragged:
            ex = ", ".join(f"L{ln} has {k} fields" for ln, k in ragged[:5])
            out.append(f"! {len(ragged)} rows have the wrong number of fields (expected {ncol}): {ex}")
        if cut:
            out.append(f"! L{data_ln[-1]} looks cut off: its last value lacks characters that the others in the column have. "
                       "The figures above include it, and rows after it may be missing")
        out.append("first rows:")
        if has_header:
            out.append(row_text(rows[0], line_nos[0]))
        for r, ln in list(zip(data, data_ln))[:head_rows]:
            out.append(row_text(r, ln))
        if len(data) > head_rows + tail_rows:
            out.append(f"  … {len(data) - head_rows - tail_rows:,} rows not shown")
        if len(data) > head_rows:
            for r, ln in list(zip(data, data_ln))[-min(tail_rows, len(data) - head_rows):]:
                out.append(row_text(r, ln))
        return "\n".join(out)

    body = ""
    for lv in [(5, 2, 60), (3, 2, 40), (2, 1, 25), (1, 1, 15)]:
        body = render(*lv)
        if est_tokens(body) <= budget:
            break
    return body, f"{len(data):,} rows × {ncol} columns"


def _json_fault(text, exc):
    """What to say about text that starts as JSON but does not parse."""
    text = text.rstrip()
    line = text.count("\n", 0, exc.pos) + 1
    stops = exc.pos >= len(text) or exc.msg.startswith("Unterminated string") or text[-1:] not in ("]", "}")
    if stops and text.lstrip()[:1] in ("{", "[") and exc.msg != "Extra data":
        return f"! This is JSON that looks cut off: it stops in the middle, at L{text.count(chr(10)) + 1}. Anything after that is missing"
    hint = " (for one JSON value per line, use --type jsonl)" if exc.msg == "Extra data" and exc.colno == 1 else ""
    return f"! This is not valid JSON: {exc.msg} at L{line}, column {exc.colno}{hint}"


# --------------------------------------------------------------------------- generic text

def squeeze_text(text, budget):
    lines = text.split("\n")
    n = len(lines)
    # The middle is left out, so list the errors in it: the first of each kind, in at most a third of the budget.
    found = _distinct_errors(enumerate(lines))
    listed, room = [], budget // 3
    for k, count in found.values():
        entry = f"L{k + 1} {clip_event(lines[k], 200)}" + (f" [{count}× in total]" if count > 1 else "")
        room -= est_tokens(entry)
        if room < 0:
            break
        listed.append((k, entry))
    budget -= sum(est_tokens(e) for _, e in listed)
    head_n = max(20, budget // 20)
    tail_n = max(20, budget // 20)
    while head_n > 5 and est_tokens("\n".join(lines[:head_n] + lines[-tail_n:])) > budget:
        head_n, tail_n = int(head_n * 0.7), int(tail_n * 0.7)
    out = [f"L{k + 1} {clip(lines[k])}" for k in range(min(head_n, n))]
    if n > head_n + tail_n:
        out.append(f"  … L{head_n + 1}–L{n - tail_n}: {n - head_n - tail_n:,} lines not shown")
        inside = [e for k, e in listed if head_n <= k < n - tail_n]
        if inside:
            out.append("  lines among them that look like errors:")
            out += ["  " + e for e in inside]
        if len(found) > len(listed):
            out.append(f"  [{len(found) - len(listed)} more distinct error messages not shown]")
    out += [f"L{k + 1} {clip(lines[k])}" for k in range(max(head_n, n - tail_n), n)]
    return "\n".join(out), f"{n:,} lines, head and tail only"


# --------------------------------------------------------------------------- driver

HINTS = {
    "log": "grep -n or sed -n 'A,Bp' the original for any line range",
    "json": "query the original with jq for exact values",
    "jsonl": "query the original with jq for exact values",
    "csv": "compute exact sums, counts and filters on the original (pandas, csvkit, awk)",
    "text": "read the original with an offset for the missing lines",
}


def _private_temp_dir(name):
    """A folder for `name` under the system temp folder that only the current user can read.

    The temp folder is shared, so another user could have made a folder of that name first and would
    then be able to read everything written into it. Such a folder is not used: `name-<uid>` is tried
    next, so later runs find the same folder, and a new private one is made only if that fails too."""
    import tempfile
    names = [name] + ([f"{name}-{os.getuid()}"] if hasattr(os, "getuid") else [])
    for n in names:
        d = os.path.join(tempfile.gettempdir(), n)
        try:
            os.makedirs(d, mode=0o700, exist_ok=True)
        except OSError:   # a file of that name is in the way
            continue
        if hasattr(os, "getuid"):
            st = os.lstat(d)
            if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
                continue
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        return d
    return tempfile.mkdtemp(prefix=name + "-")


def _cache_path(text, kind, cache_dir=None):
    """Where the original of `text` is kept. The name is a hash of the content, so it can be worked
    out, and quoted in a summary, before anything is written."""
    cache_dir = cache_dir or os.environ.get("LEMBAS_SQUEEZE_DIR") or _private_temp_dir("lembas-squeeze")
    ext = {"log": ".log", "json": ".json", "jsonl": ".jsonl", "csv": ".csv"}.get(kind, ".txt")
    import hashlib
    return os.path.join(cache_dir, hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:12] + ext)


def keep_hours():
    """How many hours a saved original is kept (LEMBAS_SQUEEZE_KEEP_HOURS). 0 means nothing is saved."""
    raw = os.environ.get("LEMBAS_SQUEEZE_KEEP_HOURS", "").strip()
    if not raw:
        return DEFAULT_KEEP_HOURS
    try:
        hours = float(raw)
        if hours >= 0:
            return hours
    except ValueError:
        pass
    _write(sys.stderr, f"squeeze: LEMBAS_SQUEEZE_KEEP_HOURS={raw!r} is not a number of hours; "
                       f"using {DEFAULT_KEEP_HOURS}\n")
    return DEFAULT_KEEP_HOURS


def _prune(folder, hours):
    """Delete saved originals in `folder` older than `hours`. Only files with the names squeeze gives are
    touched, so a LEMBAS_SQUEEZE_DIR shared with other files is safe."""
    cutoff = time.time() - hours * 3600
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if not SAVED_NAME.fullmatch(name):
            continue
        p = os.path.join(folder, name)
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and st.st_mtime < cutoff:
                os.remove(p)
        except OSError:
            pass


def _store(text, path):
    """Write `text` to `path` unless it is already there, then delete originals past their time. Returns the path."""
    # Command output can contain secrets, so the cache is readable by the current user only, and each
    # copy is deleted after keep_hours(). Saving the same output again restarts its clock.
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    if os.path.isfile(path) and not os.path.islink(path):
        os.utime(path)
    else:
        # Written under another name and moved into place, so a full disk or a second process saving the
        # same output cannot leave half a copy, and a symlink in the way is replaced, not followed. The
        # temporary name has the form _prune() knows, so a copy left by a killed process still expires.
        tmp = os.path.join(os.path.dirname(path), os.urandom(6).hex() + ".txt")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except BaseException:
            os.remove(tmp)
            raise
    _prune(os.path.dirname(path), keep_hours())
    return path


def save_original(text, kind, cache_dir=None):
    """Keep the full text in the cache and return its path."""
    return _store(text, _cache_path(text, kind, cache_dir))


def squeeze(text, name=None, kind="auto", budget=DEFAULT_BUDGET, threshold=DEFAULT_THRESHOLD,
            original_path=None, hard_cap=40000):
    """Return (view, info). view is None when the input should pass through unchanged.

    original_path: where the full text can be found. If None, the text is saved to the cache.
    hard_cap: in auto mode, code, diffs and prose pass through unless larger than this many tokens.
    """
    text = clean(text)
    before = est_tokens(text)
    info = {"kind": kind, "before": before, "after": before}
    if before <= threshold:
        return None, info
    parsed = {}   # filled by detect() when it had to parse JSON to recognise it
    if kind == "auto":
        try:
            kind = detect(text, name, parsed)
        except Exception as exc:  # detection is a guess; a failure here must not lose the output
            info["error"] = repr(exc)
            kind = "text"
        info["kind"] = kind
        if kind not in DATA_TYPES and before <= hard_cap:
            return None, info
    if kind in ("code", "diff"):
        kind = "text"
    try:
        if kind == "json":
            body, facts = squeeze_json(parsed["json"] if "json" in parsed else json.loads(text), budget, "json")
        elif kind == "jsonl":
            recs = []
            for l in text.split("\n"):
                l = l.strip()
                if l:
                    try:
                        recs.append(json.loads(l))
                    except ValueError:
                        recs.append({"_unparsed_line": clip_event(l, 200)})
            body, facts = squeeze_json(recs, budget, "jsonl")
        elif kind == "csv":
            body, facts = squeeze_csv(text, budget)
        elif kind == "log":
            body, facts = squeeze_log(text, budget)
        else:
            body, facts = squeeze_text(text, budget)
    except Exception as exc:  # never let a parser bug hide the output
        info["error"] = repr(exc)
        try:
            body, facts = squeeze_text(text, budget)
            if kind == "json" and isinstance(exc, json.JSONDecodeError):
                parsed["fault"] = _json_fault(text, exc)
            kind = "text"
        except Exception:
            return None, info
    if kind == "text" and "fault" in parsed:
        body = parsed["fault"] + "\n" + body

    def with_header(path):
        if path is None:
            where = "Full original: not kept (LEMBAS_SQUEEZE_KEEP_HOURS=0); re-run the command and narrow it with grep or sed"
        else:
            where = f"Full original: {path} ; {HINTS.get(kind, HINTS['text'])}"
        return (f"[lembas squeeze: {kind}, {facts}. ~{before:,} tokens shown as a summary. "
                f"{where}. Lines marked L123 are original line numbers.]"
                "\n" + body)

    # Decide whether the summary is worth using before anything is written: output that is passed
    # through needs no saved copy, and command output can hold secrets.
    # A summary must point at the full text. With nowhere to keep it, pass the input through.
    try:
        path = original_path or (_cache_path(text, kind) if keep_hours() > 0 else None)
    except OSError as exc:
        info["error"] = f"could not save the original: {exc!r}"
        return None, info
    view = with_header(path)
    info.update(kind=kind, after=est_tokens(view))
    if info["after"] > before * (1 - MIN_SAVING):
        return None, info
    if path and not original_path:
        try:
            _store(text, path)
        except OSError as exc:
            info["error"] = f"could not save the original: {exc!r}"
            return None, info
    if path:
        info["path"] = path
    return view, info


def _write(stream, text):
    """Write text as UTF-8, whatever encoding the terminal reports.

    The reader is Claude or a pipe into it, both of which expect UTF-8. Python would otherwise use
    the system code page on Windows and fail on, or mis-encode, any character outside it.
    """
    raw = getattr(stream, "buffer", None)
    if raw is None:                     # a text-only stream, such as io.StringIO in tests
        stream.write(text)
        return
    stream.flush()
    raw.write(text.encode("utf-8", "replace"))
    raw.flush()


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Shrink large logs, JSON and CSV before an LLM reads them.")
    ap.add_argument("file", nargs="?", default="-")
    ap.add_argument("--type", default="auto", choices=["auto", "log", "json", "jsonl", "csv", "text"])
    ap.add_argument("--budget", type=int, default=DEFAULT_BUDGET)
    ap.add_argument("--threshold", type=int, default=DEFAULT_THRESHOLD)
    ap.add_argument("--stats", action="store_true")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)

    if args.file == "-":
        raw = sys.stdin.buffer.read()
        name, original = None, None
    else:
        try:
            with open(args.file, "rb") as fh:
                raw = fh.read()
        except OSError as exc:
            _write(sys.stderr, f"squeeze: cannot read {args.file}: {exc.strerror or exc}\n")
            return 2
        name, original = args.file, os.path.abspath(args.file)
    text = decode(raw)
    if wide_encoding(raw):
        original = None     # grep and sed cannot search the file itself, so point at a UTF-8 copy
    # A forced --type always gets a summary: squeeze() applies its code-and-prose guard only in auto mode.
    view, info = squeeze(text, name, args.type, args.budget, args.threshold, original)
    out = view if view is not None else clean(text)
    _write(sys.stdout, out if out.endswith("\n") else out + "\n")
    if view is None and "error" in info:
        _write(sys.stderr, f"squeeze: {info['error']}; the input was printed unchanged\n")
    if args.stats and view is None:
        _write(sys.stderr, f"squeeze: {info['kind']}, ~{info['before']:,} tokens, passed through unchanged\n")
    elif args.stats:
        pct = 100 * (1 - info["after"] / info["before"])
        _write(sys.stderr, f"squeeze: {info['kind']}, ~{info['before']:,} → ~{info['after']:,} tokens ({pct:.0f}% smaller)\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
