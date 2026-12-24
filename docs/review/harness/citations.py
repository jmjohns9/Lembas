#!/usr/bin/env python3
"""A4: 30 planted facts per format; check find's section against the generator's record, then read it.  python3 citations.py"""

import html
import os
import random
import re
import subprocess
import sys
import tempfile
from multiprocessing.pool import ThreadPool

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import ithildin_fixtures as fx  # noqa: E402

IT = os.path.join(ROOT, "skills/ithildin/scripts/ithildin.py")
D = tempfile.mkdtemp()
os.environ["ITHILDIN_CACHE"] = D + "/cache"


def it(*a):
    return subprocess.run([sys.executable, IT, *a], capture_output=True, text=True).stdout


def blocks():
    r = random.Random(11)
    b = fx.build_model(seed=11, paras_per_section=8)
    sec = None
    spots = []
    for i, x in enumerate(b):
        if x[0] == "h":
            sec = x[2] or x[3]
        elif x[0] == "p":
            spots.append((i, sec))
    facts = []
    for n, (i, s) in enumerate(sorted(r.sample(spots, 30))):
        f = f"Clearance code KV{n:02}Q applies at {r.randint(100, 999)} units"
        b[i] = ("p", b[i][1] + f" {f}.")
        facts.append((f, s))
    return b, facts


B, FACTS = blocks()


def write_html(p):
    o = ["<html><body><h1>Manual</h1>"]
    for b in B:
        if b[0] == "h":
            o.append(f"<h{b[1] + 1}>{html.escape((b[2] + ' ' if b[2] else '') + b[3])}</h{b[1] + 1}>")
        elif b[0] == "p":
            o.append(f"<p>{html.escape(b[1])}</p>")
    open(p, "w").write("\n".join(o))


def write_txt(p):
    open(p, "w").write("\n\n".join((b[2] + " " if b[2] else "") + b[3] if b[0] == "h" else b[1] for b in B))


def write_pptx(p):
    import pptx

    d = pptx.Presentation()
    facts = []
    for i in range(1, 61):
        s = d.slides.add_slide(d.slide_layouts[1])
        s.shapes.title.text = f"Topic {i}"
        s.placeholders[1].text = "General remarks on this topic."
        if i % 2:
            f = f"Clearance code SL{i:02}Q applies here"
            s.placeholders[1].text += "\n" + f
            facts.append((f, i))
    l = d.slides._sldIdLst
    ids = list(l)
    l.remove(ids[59])
    l.insert(0, ids[59])
    d.save(p)  # last slide moved to the front
    return [(f, i + 1) for f, i in facts]


def check(path, fact, sec):
    out = it("find", path, fact)
    hit = re.search(r"^>(\S+) (?:§(.+?))? \|", out, re.M)
    if not hit:
        return 0, 0, "not found"
    sid = hit.group(2) or ""
    read = it("read", path, sid) if sid else ""
    good = sid == sec or sec in read.split("\n")[0]
    return good, fact in " ".join(l for l in read.split("\n") if not re.fullmatch(r"\[p\d+\]", l)), hit.group(1)


def main():
    P = {k: f"{D}/m.{k}" for k in ("md", "docx", "pdf", "html", "txt", "pptx")}
    P["flat.pdf"] = D + "/flat.pdf"
    fx.write_markdown(B, P["md"])
    fx.write_docx(B, P["docx"])
    fx.write_pdf(B, P["pdf"])
    fx.write_pdf(B, P["flat.pdf"], bookmarks=False)
    write_html(P["html"])
    write_txt(P["txt"])
    slides = write_pptx(P["pptx"])
    from pypdf import PdfReader

    for k, p in P.items():
        it("map", p)
        pages = None
        if k.endswith("pdf"):
            pages = [" ".join((g.extract_text() or "").split()) for g in PdfReader(p).pages]
        facts = [(f, f"Topic {s - 1}") for f, s in slides] if k == "pptx" else FACTS
        with ThreadPool(4) as t:
            res = t.starmap(check, [(p, f, s) for f, s in facts])
        line = f"{k:9} section cited {sum(bool(r[0]) for r in res)}/{len(res)}  read returns fact {sum(bool(r[1]) for r in res)}/{len(res)}"
        if pages or k == "pptx":
            ok = 0
            for (f, s), r in zip(facts if pages else slides, res):
                key = f.split(" applies")[0]
                want = (
                    {f"p{i}" for i, g in enumerate(pages, 1) if key in g}
                    | {f"p{i}" for i, g in enumerate(pages, 1) if key.split()[-1] in g}
                    if pages
                    else {f"p{s}"}
                )
                ok += r[2] in want
            line += f"  page correct {ok}/{len(res)}"
        print(line, [(f, s, r) for (f, s), r in zip(facts, res) if not (r[0] and r[1])][:3])


main()
