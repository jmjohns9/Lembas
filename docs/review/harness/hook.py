#!/usr/bin/env python3
"""A5: the hook as Claude Code runs it, as a subprocess with JSON on standard input.  python3 hook.py"""

import json
import os
import subprocess
import sys
import sysconfig
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
HOOK = os.path.join(ROOT, "skills/lembas/hooks/squeeze_hook.py")
D = tempfile.mkdtemp()
LOG = (
    "".join(f"2026-10-14 08:00:00 INFO [http] GET /a/{i} 200 {i % 40}ms\n" for i in range(6000))
    + "2026-10-14 09:00:00 ERROR boom\n"
)


def bash(cmd, out=LOG, **k):
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": cmd},
        "tool_response": dict({"stdout": out, "stderr": ""}, **k),
    }


def run(name, payload, want, **env):
    p = subprocess.run(
        [sys.executable, HOOK],
        input=payload if isinstance(payload, (str, bytes)) else json.dumps(payload),
        capture_output=True,
        text=True,
        env=dict(os.environ, LEMBAS_SQUEEZE_DIR=D, **env),
    )
    got = "unchanged" if not p.stdout else "deny" if '"deny"' in p.stdout else "summary"
    named = got == "unchanged" or "Full original" in p.stdout
    print(
        f"{'pass' if (p.returncode, got, named) == (0, want, True) else 'FAIL'}  {name:46} exit {p.returncode} {got:10} {p.stderr.strip()[:90]}"
    )
    return p.stdout


big, csv = D + "/big.log", D + "/s.csv"
open(big, "w").write(LOG * 2)
open(csv, "w").write("id,v\n" + "".join(f"{i},{i}\n" for i in range(3000)))


def read(path, ev="PostToolUse", content=None, **ti):
    return {
        "hook_event_name": ev,
        "tool_name": "Read",
        "tool_input": dict(file_path=path, **ti),
        "tool_response": {
            "type": "text",
            "file": {
                "filePath": path,
                "content": content or open(path).read(),
                "numLines": 9,
                "totalLines": 9,
                "startLine": 1,
            },
        },
    }


run("Bash, large log", bash("npm test"), "summary")
run("Bash, small output", bash("ls", "a\nb\n"), "unchanged")
run("Bash, large stderr only", bash("make", "", stderr=LOG), "summary")
run("Bash, narrowed, under 30,000 characters", bash("grep GET a.log", LOG[:29000]), "unchanged")
run("Bash, narrowed, over 30,000 characters", bash("grep GET a.log"), "summary")
run("Bash, LEMBAS_RAW=1", bash("LEMBAS_RAW=1 cat a.log"), "unchanged")
run("Bash, off switch", bash("npm test"), "unchanged", LEMBAS_SQUEEZE="0")
run("Bash, image result", bash("x", isImage=True), "unchanged")
run("Bash, saved output file", bash("cat big.log", "preview", persistedOutputPath=big), "summary")
run("Bash, saved output file is gone", bash("cat big.log", "preview", persistedOutputPath=D + "/none"), "unchanged")
run("Bash, bad budget value", bash("npm test"), "summary", LEMBAS_SQUEEZE_BUDGET="lots")
run("Bash, negative budget", bash("npm test"), "summary", LEMBAS_SQUEEZE_BUDGET="-5")
run("Bash, keep hours 0", bash("npm test"), "summary", LEMBAS_SQUEEZE_KEEP_HOURS="0")
run("Bash, 20 MB output", bash("npm test", LOG * 60), "summary")
run("Read after, csv", read(csv), "summary")
run("Read after, slice", read(csv, offset=5), "unchanged")
run("Read before, over 256 KB", read(big, "PreToolUse"), "deny")
run("Read before, small", read(csv, "PreToolUse"), "unchanged")
run("Read, .py file", read(HOOK), "unchanged")
run("not JSON", "hello", "unchanged")
run("empty input", "", "unchanged")
run("JSON list", "[1]", "unchanged")
run(
    "tool_response is null",
    {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": None, "tool_response": None},
    "unchanged",
)
f = os.path.join(sysconfig.get_paths()["stdlib"], "opcode.py")
for f in [
    os.path.join(sysconfig.get_paths()["stdlib"], n)
    for n in ("argparse.py", "tokenize.py", "token.py", "stat.py", "locale.py", "keyword.py")
]:
    t = open(f).read()
    if 6000 < len(t):
        run(f"Bash, cat {os.path.basename(f)} (source code)", bash(f"cat {f}", t[:29000]), "unchanged")
