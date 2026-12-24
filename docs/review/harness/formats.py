#!/usr/bin/env python3
# ruff: noqa: E402, E731
"""A3: is planted text found, or does the tool say what it did not read?  python3 formats.py"""

import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
IT, SQ = (os.path.join(ROOT, "skills", p) for p in ("ithildin/scripts/ithildin.py", "lembas/scripts/squeeze.py"))
D = tempfile.mkdtemp()
os.chdir(D)
os.environ.update(ITHILDIN_CACHE=D + "/c", LEMBAS_SQUEEZE_DIR=D + "/s")
import docx
import pptx  # noqa: E402
from pptx.util import Inches  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402


def run(*a, data=None):
    return subprocess.run([sys.executable, *a], input=data, capture_output=True)


def doc(name, f, term, said=r"NOTE|not read|omitted|skipped"):
    m = run(IT, "map", f)
    o = run(IT, "find", f, term)
    hits = int((re.search(rb": (\d+) hits", o.stdout) or [0, b"0"])[1])
    msg = (m.stdout + m.stderr).decode()
    note = [l for l in msg.split("\n") if re.search(said, l) and not l.startswith("[ithildin map")]
    print(f"{'pass' if hits or note else 'FAIL'}  {name:44} exit {m.returncode} hits {hits} {note[:1]}")


body = "Routine text about the pump assembly and its service. " * 12
d = docx.Document()
d.add_heading("One", 1)
d.add_paragraph(body)
s = d.sections[0]
s.header.paragraphs[0].text = "HDRQ limit 5 bar"
s.footer.paragraphs[0].text = "FTRQ limit 6 bar"
c = d.add_paragraph("commented")
d.add_comment(c.runs, text="CMTQ do not ship", author="a")
d.save("h.docx")
x = d.add_paragraph()._p
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:v="urn:schemas-microsoft-com:vml"'
x.append(
    docx.oxml.parse_xml(
        f"<w:r {W}><w:pict><v:shape><v:textbox><w:txbxContent><w:p><w:r><w:t>TXBQ in a box</w:t></w:r></w:p></w:txbxContent></v:textbox></v:shape></w:pict></w:r>"
    )
)
d.save("t.docx")
doc("DOCX header", "h.docx", "HDRQ")
doc("DOCX footer", "h.docx", "FTRQ")
doc("DOCX comment", "h.docx", "CMTQ")
doc("DOCX text box", "t.docx", "TXBQ")
p = pptx.Presentation()
s = p.slides.add_slide(p.slide_layouts[1])
s.shapes.title.text = "T"
s.placeholders[1].text = body
s.notes_slide.notes_text_frame.text = "NOTEQ"
g = s.shapes.add_group_shape()
g.shapes.add_textbox(0, 0, Inches(1), Inches(1)).text_frame.text = "GRPQ"
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE  # noqa: E402,E702

cd = CategoryChartData()
cd.categories = ["CHTQ"]
cd.add_series("s", (1,))
s.shapes.add_chart(XL_CHART_TYPE.PIE, 0, 0, Inches(2), Inches(2), cd)
p.save("n.pptx")
with zipfile.ZipFile("n.pptx", "a") as z:
    z.writestr(
        "ppt/diagrams/data1.xml", '<a:t xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">SMTQ</a:t>'
    )
for n, t in (("speaker notes", "NOTEQ"), ("grouped shape", "GRPQ"), ("chart labels", "CHTQ"), ("SmartArt", "SMTQ")):
    doc("PPTX " + n, "n.pptx", t)


def pdf(name, pages):
    c = canvas.Canvas(name)
    for lines in pages:
        for i, l in enumerate(lines):
            c.drawString(60, 760 - 14 * i, l)
        c.showPage()
    c.save()


text = [f"Line {i} describes the ordinary routine for unit {i} in detail." for i in range(30)]
pdf("scan.pdf", [[]] * 10)
pdf("part.pdf", [text if i < 14 else [] for i in range(20)])
pdf("run.pdf", [["RUNQ do not operate above 5 bar"] + [f"Page body {i} {l}" for l in text] for i in range(10)])
pdf("hyph.pdf", [["The maximum operating temper-", "ature is 104 degrees in service."] + text])
doc("PDF, no text layer", "scan.pdf", "Line")
doc("PDF, 6 of 20 pages have no text", "part.pdf", "ZZZ")
doc("PDF, warning repeated on every page", "run.pdf", "RUNQ")
doc("PDF, word hyphenated across lines", "hyph.pdf", "operating temperature")
open("a.md", "w").write(
    "# A\n\nThe Landlord’s Consent is needed. Terms “as is” apply. The **late** fee is 5%.\n\n" + body
)
doc("typographic apostrophe, straight query", "a.md", "Landlord's Consent")
doc("bold word inside the phrase", "a.md", "late fee")


def sq(name, raw, need, args=()):
    r = run(SQ, *args, data=raw)
    ok = r.returncode == 0 and need in r.stdout.decode("utf-8", "replace")
    print(f"{'pass' if ok else 'FAIL'}  squeeze: {name:35} exit {r.returncode} {r.stdout[:60]!r}")


log = "".join(f"2026-10-14 08:00:00 INFO GET /a/{i} 200\n" for i in range(3000)) + "2026-10-14 09:00:00 ERROR PLNQ\n"
sq("UTF-8 with BOM", b"\xef\xbb\xbf" + log.encode(), "ERROR PLNQ")
sq("UTF-16", log.encode("utf-16"), "ERROR PLNQ")
sq("CRLF", log.replace("\n", "\r\n").encode(), "ERROR PLNQ")
sq("mixed line endings", log.replace("\n", "\r\n", 900).encode(), "ERROR PLNQ")
sq("empty", b"", "")
sq("whitespace", b" \n\t\n", "")
sq("one 5 MB line", b"x" * 2_500_000 + b" ERROR PLNQ " + b"y" * 2_500_000, "PLNQ")
sq("JSON 5,000 levels deep", b"[" * 5000 + b"]" * 5000, "[")
sq("Unicode column names", ("naïve,值\n" + "1,2\n" * 4000).encode(), "值")
