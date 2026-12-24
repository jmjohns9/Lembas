#!/usr/bin/env python3
"""Claude Code hook: compress large Bash and Read results before Claude reads them.

What it does
    PostToolUse, Bash   If a command dumps a large log, JSON or CSV (a test run, a build, an API call,
                        cat of a big file), Claude sees a summary instead. Every error and stack trace
                        is kept, and the full output stays on disk. Commands that already narrow their
                        output (grep, head, sed -n, awk, a jq filter) are deliberate queries and are left
                        alone unless the result is over Claude Code's 30,000-character inline limit.
    PostToolUse, Read   Same for large .log, .json, .jsonl and .csv reads. Reads with an
                        offset or limit are left alone, because those ask for exact lines.
    PreToolUse,  Read   A Read of a data file over 256 KB would fail. The hook declines it
                        and gives Claude the summary and the path instead.

Source code, diffs and prose are left alone up to about 40,000 tokens; above that, Claude sees the
start, the end and the lines that look like errors. Small outputs are never changed. A plain `cat FILE`
is recognised as code by the file's extension, anything else by its content, which can be wrong: output
such as YAML that looks like a log may be summarised. The summary says so and names the full text.
Prefix a command with
LEMBAS_RAW=1 to get its raw output, or set LEMBAS_SQUEEZE=0 to switch the hook off.

Install: run `python3 squeeze_hook.py --print-settings` and merge the JSON it prints into
~/.claude/settings.json (or a project's .claude/settings.json).
"""
import json
import os
import re
import shlex
import sys

# The hook runs on every Bash and Read call. When it is switched off, stop before importing anything else.
if __name__ == "__main__" and os.environ.get("LEMBAS_SQUEEZE", "1") == "0" and "--print-settings" not in sys.argv:
    sys.exit(0)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
import squeeze  # noqa: E402

READ_LIMIT = 256 * 1024          # Claude Code's Read size limit
INLINE_LIMIT = 30000             # Claude Code shows Bash output up to about this many characters inline
# A command that already narrows its output (grep, head, sed -n, a jq filter...) is a deliberate query.
# Its result is what Claude asked for, so it is only squeezed when it is too big to show anyway.
#
# The name has to be in command position: at the start, after a pipe or another separator, or behind
# a wrapper such as sudo. A file called more.log or a flag value like `-k tail` is not a query.
_GAP = r"(?:[^\S\n]|\\\n)+"        # between words; a new line starts a new command unless it is escaped
_WRAPPER = (r"(?:(?:sudo|time|timeout|command|nice|env|exec|nohup|watch|git|ssh|docker|kubectl|bash|sh|zsh)"
            r"(?:" + _GAP + r"[^\s|;&'\"`]+)*?" + _GAP)   # left open: the caller closes the group
NARROWING = re.compile(
    r"(?:^|[|;&(`{!]|(?<!\\)\n|\b(?:do|then|else|if|while|until)\s|-exec(?:dir)?\s)[^\S\n]*"  # where a command can start
    r"(?:[A-Za-z_]\w*=\S*" + _GAP + r")*"                                                  # VAR=value prefixes
    # Wrappers that run another command, with their unquoted arguments (`sudo -u app`, `ssh host`,
    # `git -C repo grep`), and a `-c "..."` script. Other quoted text is an argument, not a command.
    # A wrapper's arguments may themselves be wrappers (`sudo env grep`), so there is one wrapper outside
    # the script and one inside it. Repeating the group instead took exponential time on "git git git ...".
    + _WRAPPER + r"(?:-c\s+[\"']" + _WRAPPER + r")?" + r")?" + r")?"
    r"(?:[\w./-]*/)?"                                                            # /usr/bin/
    r"(?:grep|egrep|fgrep|rg|ag|head|tail|sed|awk|cut|jq|yq|sort|uniq|wc|tr|column|less|more|xargs)"
    r"(?![\w.-])"
)
MAX_SCAN = 64 * 1024 * 1024      # don't load more than this from a saved output
DATA_EXTS = {".log", ".out", ".json", ".jsonl", ".ndjson", ".csv", ".tsv"}


def _setting(name, default):
    """A whole-number setting from the environment. A bad value is reported and the default is used:
    this runs on every tool call, so a typo in a variable must not turn into a failing hook."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        sys.stderr.write(f"lembas squeeze hook: {name}={raw!r} is not a whole number; using {default}\n")
        return default


BUDGET = _setting("LEMBAS_SQUEEZE_BUDGET", squeeze.DEFAULT_BUDGET)
THRESHOLD = _setting("LEMBAS_SQUEEZE_THRESHOLD", squeeze.DEFAULT_THRESHOLD)


def emit(obj):
    sys.stdout.write(json.dumps(obj))


def read_text(path, limit=None):
    with open(path, "rb") as fh:
        return squeeze.decode(fh.read(MAX_SCAN if limit is None else limit))


def _cut_note(path):
    """A line to add to a summary when the file is larger than the part that was read, else ''."""
    try:
        if os.path.getsize(path) <= MAX_SCAN:
            return ""
    except OSError:   # the file went away after it was read; the summary is still good
        return ""
    size = f"{MAX_SCAN // 1_048_576} MB" if MAX_SCAN >= 1_048_576 else f"{MAX_SCAN // 1024} KB"
    return f"\n[only the first {size} of {path} was read for this summary; search the file itself for anything later]"


def _cat_name(cmd):
    """The file name when the command is only `cat` of source files, else None. Data files are recognised
    better by their content: a .json file may hold JSON lines."""
    if "\n" in cmd.strip():
        return None
    try:
        words = shlex.split(cmd)
    except ValueError:      # an unclosed quote
        return None
    files = [w for w in words[1:] if not w.startswith("-")]
    if words[:1] == ["cat"] and files and all(os.path.splitext(f)[1].lower() in squeeze.CODE_EXTS for f in files):
        return files[0]
    return None


def on_bash(data):
    cmd = (data.get("tool_input") or {}).get("command", "")
    if "LEMBAS_RAW=1" in cmd or "squeeze.py" in cmd:
        return
    resp = data.get("tool_response")
    if not isinstance(resp, dict) or resp.get("isImage"):
        return
    saved = resp.get("persistedOutputPath")
    if saved and os.path.exists(saved):
        stdout, original = read_text(saved), saved          # full output, not the truncated preview
    else:
        stdout, original = resp.get("stdout") or "", None
    narrowed = bool(NARROWING.search(cmd))
    threshold = squeeze.est_tokens("x" * INLINE_LIMIT) if narrowed else THRESHOLD
    new = dict(resp)
    changed = False
    view, _ = squeeze.squeeze(stdout, _cat_name(cmd), "auto", BUDGET, threshold, original)
    if view is not None:
        new["stdout"] = view + (_cut_note(original) if original else "")
        changed = True
    stderr = resp.get("stderr") or ""
    if stderr:
        view, _ = squeeze.squeeze(stderr, None, "auto", BUDGET, threshold, None)
        if view is not None:
            new["stderr"] = view
            changed = True
    if changed:
        emit({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": new}})


def _is_slice(tool_input):
    return bool(tool_input.get("offset") or tool_input.get("limit") or tool_input.get("pages"))


def _is_partial(f):
    """True when a Read result holds only part of its file (Read returns the first 2,000 lines by default)."""
    shown, total, start = f.get("numLines"), f.get("totalLines"), f.get("startLine")
    if isinstance(shown, int) and isinstance(total, int) and total > shown:
        return True
    return isinstance(start, int) and start > 1


def on_read_post(data):
    ti = data.get("tool_input") or {}
    resp = data.get("tool_response")
    if _is_slice(ti) or not isinstance(resp, dict) or resp.get("type") != "text":
        return
    f = resp.get("file") or {}
    path = f.get("filePath") or ti.get("file_path", "")
    if os.path.splitext(path)[1].lower() not in DATA_EXTS:
        return
    content = f.get("content") or ""
    if _is_partial(f):
        # The summary names the file as its original and gives counts and sums for it, so it has to
        # describe the whole file. Summarise that from disk, or leave the partial result as it is.
        try:
            if os.path.getsize(path) > MAX_SCAN:
                return
            content = read_text(path)
        except OSError:
            return
    view, _ = squeeze.squeeze(content, path, "auto", BUDGET, THRESHOLD, path)
    if view is None:
        return
    new = json.loads(json.dumps(resp))
    nlines = view.count("\n") + 1
    new["file"].update(content=view, numLines=nlines, totalLines=nlines, startLine=1)
    emit({"hookSpecificOutput": {"hookEventName": "PostToolUse", "updatedToolOutput": new}})


def on_read_pre(data):
    ti = data.get("tool_input") or {}
    path = ti.get("file_path", "")
    if _is_slice(ti) or os.path.splitext(path)[1].lower() not in DATA_EXTS:
        return
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size <= READ_LIMIT:
        return
    view, _ = squeeze.squeeze(read_text(path), path, "auto", BUDGET, 0, path)
    if view is None:
        return
    reason = (f"This file is {size / 1_048_576:.1f} MB, over the Read tool's 256 KB limit, so the lembas "
              f"squeeze hook returned a summary instead. Use grep, sed, jq or Read with offset/limit "
              f"on {path} for exact lines.\n\n{view}{_cut_note(path)}")
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                 "permissionDecisionReason": reason}})


SETTINGS = {
    "hooks": {
        "PreToolUse": [{"matcher": "Read", "hooks": [{"type": "command", "command": None}]}],
        "PostToolUse": [{"matcher": "Bash|Read", "hooks": [{"type": "command", "command": None}]}],
    }
}


def main():
    if "--print-settings" in sys.argv:
        cmd = f'python3 "{os.path.abspath(__file__)}"'
        for event in SETTINGS["hooks"].values():
            event[0]["hooks"][0]["command"] = cmd
        print(json.dumps(SETTINGS, indent=2))
        return 0
    if os.environ.get("LEMBAS_SQUEEZE", "1") == "0":
        return 0
    try:
        data = json.load(sys.stdin)
        event, tool = data.get("hook_event_name"), data.get("tool_name")
        if event == "PostToolUse" and tool == "Bash":
            on_bash(data)
        elif event == "PostToolUse" and tool == "Read":
            on_read_post(data)
        elif event == "PreToolUse" and tool == "Read":
            on_read_pre(data)
    except Exception as exc:  # a hook bug must never break the tool call
        sys.stderr.write(f"lembas squeeze hook skipped: {exc!r}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
