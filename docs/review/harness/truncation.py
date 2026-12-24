#!/usr/bin/env python3
# ruff: noqa: E402, E731
"""A2: does the summary say that its input is cut off?  python3 truncation.py"""

import json
import os
import re
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path[:0] = [os.path.join(ROOT, "skills/lembas", d) for d in ("scripts", "hooks")]
import squeeze as q
import squeeze_hook as h  # noqa: E402

SAYS = re.compile(r"truncat|partial|incomplete|cut off|wrong number|_unparsed_line|only the first", re.I)
csv = "id,region,amount\n" + "".join(f"{i},N,{i % 90 + 100}.55\n" for i in range(50000))
js = json.dumps([{"id": i, "status": "ok"} for i in range(20000)])
jl = "\n".join(json.dumps({"id": i, "status": "ok"}) for i in range(20000))
log = (
    "".join(f"2026-10-14 08:00:00 INFO [http] GET /a/{i} 200 {i % 40}ms\n" for i in range(20000))
    + '2026-10-14 09:00:00 ERROR [pay] boom\nTraceback (most recent call last):\n  File "a.py", line 3, in f\n    x = y['
)
cases = {
    "control: CSV after a whole row": (csv[: csv.index("\n30000,") + 1], "a.csv"),
    "CSV mid-number": (csv[: csv.index("\n30000,") + 10], "a.csv"),
    "CSV mid-row, field missing": (csv[: csv.index("\n30000,") + 8], "a.csv"),
    "JSON mid-object": (js[:300000], "a.json"),
    "JSONL mid-record": (jl[:300005], "a.jsonl"),
    "log mid-traceback": (log, "a.log"),
}
for name, (t, f) in cases.items():
    v, i = q.squeeze(t, f, "auto", 1500, 2000, "/tmp/x")
    m = [l.strip()[:110] for l in v.split("\n") if SAYS.search(l)]
    print(f"{name:32} kind={i['kind']:5} says so: {bool(m)}  {m[:1]}  last line: {v.splitlines()[-1][:70]!r}")
with tempfile.TemporaryDirectory() as d:
    out = []
    h.emit = out.append
    p = d + "/a.csv"
    small = "id,v\n" + "".join(f"{i},{i}\n" for i in range(5000))
    open(p, "w").write(small)
    h.on_read_post(
        {
            "tool_input": {"file_path": p},
            "tool_response": {
                "type": "text",
                "file": {
                    "filePath": p,
                    "content": "\n".join(small.split("\n")[:2000]),
                    "numLines": 2000,
                    "totalLines": 5001,
                    "startLine": 1,
                },
            },
        }
    )
    print("partial Read:", out[-1]["hookSpecificOutput"]["updatedToolOutput"]["file"]["content"][:60])
    h.MAX_SCAN = 100_000
    p = d + "/big.log"
    open(p, "w").write(log)
    h.on_bash(
        {
            "tool_input": {"command": "cat big.log"},
            "tool_response": {"stdout": "", "stderr": "", "persistedOutputPath": p},
        }
    )
    print(
        "saved output over the scan limit:",
        out[-1]["hookSpecificOutput"]["updatedToolOutput"]["stdout"].splitlines()[-1][:120],
    )
