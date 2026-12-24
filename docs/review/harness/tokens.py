"""Recount published token figures with an older public Claude tokenizer. Needs tokenizers==0.22.1 and the tokenizer
file from the litellm wheel.  python3 tokens.py DIR   (DIR/demo, DIR/ithdemo: generated fixtures; DIR/lt: tokenizer; paths are
for the audit container)"""
# ruff: noqa: E731, E402

import sys
import json
import subprocess
import statistics as st
import pathlib
import os
from tokenizers import Tokenizer

S = sys.argv[1]
R = "/home/user/Lembas"
j = json.load(open(S + "/lt/anthropic_tokenizer.json"))
T = Tokenizer.from_str(json.dumps(j) if "model" in j else j["json_str"])
n = lambda t: sum(len(e.ids) for e in [T.encode(x) for x in [t[i : i + 20000] for i in range(0, len(t), 20000)]])
for f in "app.log events.jsonl sales.csv orders.json".split():
    p = f"{S}/demo/{f}"
    o = subprocess.run(["python3", R + "/skills/lembas/scripts/squeeze.py", p], capture_output=True, text=True).stdout
    a, b = n(open(p).read()), n(o)
    print(f, a, b, f"{100 * (1 - b / a):.1f}%")
for r in (1, 2, 3, 4):
    d = json.load(open(f"{R}/evals/caveman-bench/snapshots/run{r}.json"))["arms"]
    c = {k: [n(x) for x in v] for k, v in d.items()}
    b, t = c["__baseline__"], c["__terse__"]
    print(
        "run",
        r,
        {
            k: (f"{st.median(1 - x / y for x, y in zip(v, t)):.0%} vs terse", f"{1 - sum(v) / sum(b):.0%} vs none")
            for k, v in c.items()
            if k != "__baseline__"
        },
    )
E = os.environ


def ex(p):
    return subprocess.run(
        [
            "python3",
            "-c",
            f"import sys;sys.path.insert(0,'{R}/skills/ithildin/scripts');import ithildin as i;d=i.load('{p}');print(chr(10).join(t for _,t in d.lines))",
        ],
        capture_output=True,
        text=True,
    ).stdout


for f in ("manual.pdf", "manual.docx"):
    p = f"{S}/ithdemo/{f}"
    m = subprocess.run(
        ["python3", R + "/skills/ithildin/scripts/ithildin.py", "map", p], capture_output=True, text=True
    ).stdout
    print(f, n(ex(p)), n(m))

b = l = l1 = 0
for d in pathlib.Path(R + "/evals/results/v2.0.0").iterdir():
    b += n((d / "baseline.md").read_text())
    l += n((d / "lembas.md").read_text())
    l1 += n((d / "lembas-1.1.md").read_text())
print(
    "replies avg",
    b / 11,
    l1 / 11,
    l / 11,
    f"{1 - l / b:.1%}",
    "interview",
    n(pathlib.Path(R + "/evals/results/v2.0.0/ds-interview-prep/lembas.md").read_text()),
    n(pathlib.Path(R + "/evals/results/v2.0.0/ds-interview-prep/lembas-1.1.md").read_text()),
)
