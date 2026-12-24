#!/usr/bin/env python3
"""A7: failures in realistic tool output, through the command line as SKILL.md describes.  python3 realistic.py"""

import json
import os
import random
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SQ = os.path.join(ROOT, "skills/lembas/scripts/squeeze.py")


def go(d):
    r = random.Random(1)
    src = ["package demo", 'import ("testing"; "fmt")']
    words = "parse render fetch store merge split rank index cache queue route sign".split()
    for i in range(400):
        w = words[i % 12]
        src.append(
            f'func Test{w.title()}Case{i}(t *testing.T) {{ fmt.Println("{w} step {r.choice(words)} done for", {i}); '
            + ('t.Errorf("total: got %d, want %d", 23, 24)' if i == 211 else 't.Log("checked")')
            + " }"
        )
    open(d + "/a_test.go", "w").write("\n".join(src))
    open(d + "/go.mod", "w").write("module demo\ngo 1.21\n")
    e = dict(os.environ, GOFLAGS="-mod=mod", GOPROXY="off", GOTOOLCHAIN="local", GOCACHE=d + "/c")
    return subprocess.run(["go", "test", "-v", "./..."], cwd=d, env=e, capture_output=True, text=True).stdout, [
        "Case211 ",
        "got 23, want 24",
    ]


def node(d):
    open(d + "/a.test.mjs", "w").write("""import test from 'node:test';
const w='parse render fetch store merge split rank index cache queue route sign'.split(' ');
for (let i=0;i<400;i++) test(`${w[i%12]} handles ${w[(i*7)%12]} number ${i}`, () => { console.log(w[i%12],'step for',i); if(i===211) process.exitCode=0, (()=>{throw 'total was 23 not 24'})(); });
""")
    return subprocess.run(
        ["node", "--test", "--test-reporter=tap", "a.test.mjs"], cwd=d, capture_output=True, text=True
    ).stdout, ["number 211", "total was 23"]


def maven(d):
    r = random.Random(2)
    mods = "core api web auth billing search mail".split()
    out = []
    for m in mods:
        out += [
            f"[INFO] Building {m} 1.0",
            "[INFO] -------------------------------------------------------",
            "[INFO]  T E S T S",
        ]
        for i in range(120):
            bad = m == "billing" and i == 57
            out.append(f"Running com.acme.{m}.{r.choice(['Order', 'User', 'Cart'])}{i}Test")
            out.append(
                f"Tests run: {r.randint(3, 40) if not bad else 40}, Failures: {3 if bad else 0}, Errors: 0, Skipped: 0, Time elapsed: 0.{r.randint(10, 99)} s"
                + (" <<< in com.acme.billing.VatRoundingTest" if bad else "")
            )
    return "\n".join(out + ["[INFO] Reactor Summary done"] * 1) + "\n", ["VatRoundingTest"]


def kubectl(d):
    items = [
        {
            "kind": "Pod",
            "metadata": {"name": f"web-{i}", "namespace": "prod"},
            "status": {
                "phase": "Running",
                "containerStatuses": [
                    {
                        "name": "app",
                        "ready": True,
                        "restartCount": 0,
                        "state": {"running": {"startedAt": "2026-10-14T08:00:00Z"}},
                    }
                ],
            },
        }
        for i in range(300)
    ]
    items[211]["metadata"]["name"] = "billing-7f9"
    items[211]["status"]["containerStatuses"][0].update(
        ready=False,
        restartCount=48,
        state={"waiting": {"reason": "CrashLoopBackOff", "message": "back-off restarting failed container"}},
    )
    return json.dumps({"apiVersion": "v1", "kind": "List", "items": items}, indent=1), [
        "billing-7f9",
        "CrashLoopBackOff",
    ]


def linker(d):
    r = random.Random(3)
    out = []
    for i in range(1500):
        out.append(
            f"[{i * 100 // 1500:3}%] {r.choice(['Building CXX object', 'Linking CXX static library', 'Generating', 'Scanning dependencies of', 'Copying'])} {r.choice('net core ui db auth audio codec math text io zip log'.split())}/f{i}.{r.choice(['o', 'a', 'h'])}"
        )
    out[700:700] = ["/usr/bin/ld: core/f1.o: undefined reference to `tax_round'", "/usr/bin/ld: cannot find -lcrypto"]
    return "\n".join(out) + "\n", ["tax_round", "lcrypto"]


for f in (go, node, maven, kubectl, linker):
    with tempfile.TemporaryDirectory() as d:
        text, need = f(d)
        present = [t for t in need if t in text]
        p = subprocess.run(
            [sys.executable, SQ], input=text, capture_output=True, text=True, env=dict(os.environ, LEMBAS_SQUEEZE_DIR=d)
        )
        print(
            f"== {f.__name__}: input {len(text):,} chars; planted {present}\n   shown in summary: {[t for t in present if t in p.stdout]}\n   {p.stdout.splitlines()[0][:130] if p.stdout else p}"
        )
        print("   grep hint printed:", "not shown: grep" in p.stdout, "| tail:", p.stdout.splitlines()[-1][:120])
        if "-v" in sys.argv:
            print(p.stdout)
