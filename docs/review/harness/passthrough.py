#!/usr/bin/env python3
"""A6: does source code pass through squeeze unchanged when piped with no file name?  python3 passthrough.py"""

import glob
import os
import random
import subprocess
import sys
import sysconfig
from collections import Counter
from multiprocessing import Pool

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "skills/lembas/scripts"))
import squeeze as q  # noqa: E402


def run(a):
    group, label, text = a
    n = q.est_tokens(q.clean(text))
    if n <= 2000:
        return None
    v, info = q.squeeze(text, None, "auto", 1500, 2000, "/tmp/orig")
    return group, n > 40000, info["kind"] if v is not None else None, label


def corpus():
    rnd = random.Random(1)
    std = sysconfig.get_paths()["stdlib"]
    pats = {
        "python": [std + "/**/*.py"],
        "javascript": ["/opt/node22/lib/node_modules/**/*.js"],
        "yaml": ["/usr/**/*.yml", "/usr/**/*.yaml", "/opt/**/*.yml", "/opt/**/*.yaml", ROOT + "/.github/**/*.yml"],
        "markdown": ["/opt/node22/**/*.md", ROOT + "/**/*.md"],
        "c header": ["/usr/include/**/*.h"],
        "shell": ["/usr/**/*.sh"],
    }
    for g, ps in pats.items():
        fs = sorted(
            {
                f
                for p in ps
                for f in glob.glob(p, recursive=True)
                if os.path.isfile(f)
                and 6000 < os.path.getsize(f) < 2_000_000
                and "/test/" not in f
                and "/docs/review" not in f
            }
        )
        for f in rnd.sample(fs, min(500, len(fs))):
            yield g, f, open(f, encoding="utf-8", errors="replace").read()
    revs = subprocess.run(
        ["git", "-C", ROOT, "log", "--format=%h", "--no-merges"], capture_output=True, text=True
    ).stdout.split()
    for h in revs:
        for g, cmd in (("git show", ["show", h]), ("git show --stat -p", ["show", "--stat", "-p", h])):
            yield g, h, subprocess.run(["git", "-C", ROOT, *cmd], capture_output=True).stdout.decode("utf-8", "replace")


if __name__ == "__main__":
    with Pool() as p:
        res = [r for r in p.imap_unordered(run, corpus(), 4) if r]
    print(f"{'type':20}{'size':>12}{'files':>7}{'summarised':>12}  as")
    for g in sorted({r[0] for r in res}):
        for over in (False, True):
            x = [r for r in res if r[0] == g and r[1] == over]
            if x:
                bad = [r for r in x if r[2]]
                print(
                    f"{g:20}{'>40k tok' if over else '2k-40k tok':>12}{len(x):7}{len(bad):6} {100 * len(bad) / len(x):4.0f}%  {dict(Counter(r[2] for r in bad))} e.g. {[r[3] for r in sorted(bad, key=str)[:2]]}"
                )
