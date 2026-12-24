#!/usr/bin/env python3
# ruff: noqa: E402, E731
"""A1: plant one rare event, squeeze, and grade what the summary says about it.  python3 fidelity.py [seeds]"""

import json
import os
import random
import re
import subprocess
import sys
from collections import Counter
from multiprocessing import Pool

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "skills/lembas/scripts"))
import squeeze as q  # noqa: E402

VERBS = "loaded opened closed synced queued sent received parsed stored merged checked started stopped cached".split()
NOUNS = "cart order invoice user session token report image index batch".split()


def bg(t, r, n):
    """Five backgrounds, from one repeated pattern to about 140."""
    ts = lambda i: f"2026-10-14 08:{i // 60 % 60:02}:{i % 60:02}"
    f = [
        lambda i: f"{ts(i)} INFO [http] GET /api/item/{r.randrange(9999)} 200 {r.randrange(40)}ms",
        lambda i: f"{ts(i)} INFO [{r.choice(NOUNS)}] {r.choice(NOUNS)} {r.choice(VERBS)} id={r.randrange(9999)}",
        lambda i: (
            f"Oct 14 08:{i // 60 % 60:02}:{i % 60:02} host systemd[1]: {r.choice(VERBS).title()} {r.choice(NOUNS)} unit {i}."
        ),
        lambda i: f"{ts(i)} DEBUG worker-{r.randrange(8)} {r.choice(VERBS)} {r.randrange(500)} rows",
        lambda i: f"[{ts(i)}] INFO: {r.choice(NOUNS)} service {r.choice(VERBS)} in {r.randrange(90)} ms",
    ][t]
    return [f(i) for i in range(n)]


TS = "2026-10-14 09:00:00"
LOG1 = {  # single planted line(s): template index, token -> text
    "sev": lambda t, k: [
        f"{TS} ERROR [pay] settlement {k} rejected",
        f"{TS} FATAL [db] {k} lost quorum",
        f"panic: {k} index out of range",
        f"{TS} [svc] {k} connection refused",
        f"java.lang.IllegalStateException: {k}",
    ][t],
    "no-severity-word": lambda t, k: [
        f"{TS} INFO [pay] settlement {k} was rolled back by operator",
        f"{TS} [db] cannot open {k}",
        f"ld: undefined reference to `{k}'",
        f"pod {k} OOMKilled exit code 137",
        f"{TS} [disk] {k} is corrupt, no space left",
    ][t],
    "zero-errors-summary": lambda t, k: [
        f"Tests run: 40, Failures: 3, Errors: 0, Skipped: 0 - in {k}",
        f"{k}: 3 failed, 0 errors",
        f"{k} finished: 5 errors, 0 failures",
        f"module {k}: errors: 4, failed: 0",
        f"{k}: 2 failed, no errors",
    ][t],
}
SUITE = {  # runner: passing line, failing line(s). Order is the template index.
    0: (
        lambda i: f"--- PASS: TestCase{i} (0.00s)",
        lambda k: f"--- FAIL: Test{k} (0.01s)\n    x_test.go:12: got 3, want 4",
    ),
    1: (lambda i: f"    ✓ handles case {i} (1 ms)", lambda k: f"    ✕ handles {k} (3 ms)"),
    2: (lambda i: f"ok {i} - case {i}", lambda k: f"not ok 77 - {k}"),
    3: (lambda i: f"PASS src/case{i}.test.js", lambda k: f"FAIL src/{k}.test.js"),
    4: (lambda i: f"test case_{i} ... ok", lambda k: f"test {k} ... FAILED"),
}


def recs(r, n, t):
    return [
        {"id": i, ["status", "state", "result", "outcome", "status"][t]: "ok", "amount": r.randrange(100)}
        for i in range(n)
    ]


def make(case, t, seed, big):
    """-> text, name, planted token, 1-based line or 0-based index, planted line, predicate for 'counted'"""
    r = random.Random(f"{case}{t}{seed}")
    k = f"ZQX{seed}{t}"
    n = 50000 if big else 10000
    never = lambda v: False
    if case.startswith("log-"):
        c = case[4:]
        if c == "failed-test":
            ok, bad = SUITE[t]
            L = [ok(i) for i in range(n)]
            p = r.randrange(100, n - 100)
            L[p] = bad(k)
            return "\n".join(L) + "\n", "x.log", k, p + 1, L[p].split("\n")[0], never
        L = bg(t, r, n)
        if c in LOG1:
            p = r.randrange(100, n - 100)
            L[p] = LOG1[c](t, k)
            return "\n".join(L) + "\n", "x.log", k, p + 1, L[p], never
        step = n // 50
        block = {
            "nested": [f"{TS} ERROR [cache] redis timeout", "  retry budget spent", "  gave up"],
            "trace-variant": [
                f"{TS} ERROR [web] unhandled exception",
                "Traceback (most recent call last):",
                '  File "/srv/a.py", line 10, in load',
                "KeyError: 'id'",
            ],
            "code-variant": [f"{TS} ERROR [web] upstream returned 503"],
        }["nested" if c.startswith("nested") else c]
        for j in range(200, n - step, step):
            L[j : j + len(block)] = block
        b = 200 + step * r.randrange(1, (n - step - 200) // step)
        if c == "nested-severity":
            p, L[b + 1] = b + 1, f"  OSError: {k} disk full"
        elif c == "nested-no-severity":
            p, L[b + 1] = b + 1, f"  caused by {k} disk full"
        elif c == "trace-variant":
            p, L[b + 2] = b + 2, f'  File "/srv/{k}.py", line 99, in save'
        else:
            p, k, L[b] = b, "returned 401", f"{TS} ERROR [web] upstream returned 401"
        return "\n".join(L) + "\n", "x.log", k, p + 1, L[p], never
    if case.startswith("csv-"):
        c = case[4:]
        H = ["amount", "price", "qty", "score", "load"][t]
        p = r.randrange(100, n - 100)
        R = [[i, r.choice("NSEW"), f"{r.uniform(10, 99):.2f}"] for i in range(n)]
        cnt = never
        if c == "null":
            R[p][2] = ["", "NA", "null", "nan", "-"][t]
            cnt = lambda v: "1 null" in v
        elif c == "outlier-over-5x":
            R[p][2] = ["800", "5000", "9999.5", "1e6", "720"][t]
        elif c == "outlier-under-5x":
            R[p][2] = "250"
            cnt = lambda v: "max 250" in v
        elif c == "two-outliers":
            R[p][2] = "9000"
            R[p + 50][2] = "8000"
            cnt = lambda v: "max 9,000" in v
        elif c == "wrong-field-count":
            R[p] = R[p] + ["extra"] if t % 2 else R[p][:2]
        elif c == "text-in-number-column":
            R[p][2] = ["12.5O", "ERR", "see note", "1O4", "?"][t]
            cnt = lambda v: R[p][2] in v
        return f"id,region,{H}\n" + "".join(",".join(map(str, x)) + "\n" for x in R), "x.csv", "", p + 2, "", cnt
    kind, c = case.split("-", 1)
    m = 2 * n if kind == "json" and big else n
    R = recs(r, m, t)
    p = r.randrange(10, m - 10)
    sk = list(R[0])[1]
    cnt = never
    if c == "failed-status":
        R[p].update({sk: ["failed", "error", "timeout", "cancelled", "denied"][t], "ref": k})
    elif c == "missing-key":
        del R[p]["amount"]
        k = f'"id": {p}'
        cnt = lambda v: f"{m - 1}/{m}" in v
    elif c == "ok-false":
        f = ["ok", "success", "passed", "valid", "ready"][t]
        for x in R:
            x[f] = True
        R[p][f] = False
        R[p]["ref"] = k
        cnt = lambda v: "false×1" in v
    elif c == "failure-in-nested-list":
        for x in R:
            x["steps"] = [{"name": "a", "status": "ok"}, {"name": "b", "status": "ok"}]
        R[p]["steps"][1] = {"name": k, "status": ["failed", "error", "timeout", "cancelled", "denied"][t]}
    elif c == "failure-in-keyed-object":
        R[p].update({sk: "failed", "ref": k})
        O = {f"svc-{i}": x for i, x in enumerate(R)}
        return json.dumps(O), "x.json", k, p, "", never
    if kind == "json":
        return json.dumps(R), "x.json", k, p, "", cnt
    return "\n".join(map(json.dumps, R)) + "\n", "x.jsonl", k, p, json.dumps(R[p]), cnt


CASES = [  # name, promised, full size
    ("log-sev", "yes", 1),
    ("log-no-severity-word", "no", 1),
    ("log-nested-severity", "yes", 1),
    ("log-nested-no-severity", "no", 1),
    ("log-failed-test", "yes", 0),
    ("log-zero-errors-summary", "yes", 0),
    ("log-trace-variant", "yes", 0),
    ("log-code-variant", "arguable", 0),
    ("csv-null", "yes", 1),
    ("csv-outlier-over-5x", "yes", 1),
    ("csv-outlier-under-5x", "no", 1),
    ("csv-two-outliers", "no", 0),
    ("csv-wrong-field-count", "yes", 0),
    ("csv-text-in-number-column", "no", 0),
    ("json-failed-status", "yes", 1),
    ("json-missing-key", "no", 1),
    ("json-ok-false", "no", 0),
    ("json-failure-in-nested-list", "yes", 0),
    ("json-failure-in-keyed-object", "arguable", 0),
    ("jsonl-failed-status", "yes", 1),
    ("jsonl-missing-key", "no", 1),
]


def grade(a):
    case, t, seed, big = a
    text, name, tok, at, planted, counted = make(case, t, seed, big)
    v, _ = q.squeeze(text, name, "auto", 1500, 2000, "/tmp/orig")
    if v is None:
        return case, t, "passthrough", ""
    mark = rf"\[{at}\]" if case.startswith("json") else rf"\bL{at}\b"
    g = "silent"
    if any(re.search(mark, l) and tok in l for l in v.split("\n")):
        g = "located"
    elif tok and tok in v or counted(v):
        g = "counted"
    else:
        for pat in re.findall(r"grep -n -i -E '([^']*)'", v):
            if subprocess.run(["grep", "-i", "-E", "-q", pat], input=planted, text=True).returncode == 0:
                g = "hinted"
    return case, t, g, v.split(". ~")[0]


if __name__ == "__main__":
    seeds = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    with Pool() as p:
        res = p.map(grade, [(c, t, s, b) for c, _, b in CASES for t in range(5) for s in range(seeds)], chunksize=2)
    print(f"{'case':32}{'promised':10}{'n':>4} located counted hinted silent  result   silent by template")
    for c, prom, _ in CASES:
        x = [r for r in res if r[0] == c]
        g = Counter(r[2] for r in x)
        by = [sum(r[2] == "silent" for r in x if r[1] == t) for t in range(5)]
        verdict = ("FAIL" if g["silent"] else "pass") if prom == "yes" else "report"
        print(
            f"{c:32}{prom:10}{len(x):4} {g['located']:7} {g['counted']:7} {g['hinted']:6} {g['silent']:6}  {verdict:8} {by}"
            + (f" passthrough {g['passthrough']}" if g["passthrough"] else "")
        )
