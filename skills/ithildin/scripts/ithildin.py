#!/usr/bin/env python3
"""Ithildin: read long documents a piece at a time.

Builds a compact map of a long document (outline with page ranges, a one-line gist per section,
tables, figures and defined terms), then serves only the parts a question needs.

    ithildin.py map  FILE [--budget TOKENS] [--depth N]
    ithildin.py find FILE PATTERN [PATTERN ...] [--regex] [-n MAX] [-C LINES]
    ithildin.py read FILE TARGET [TARGET ...] [--max-tokens N]
    ithildin.py table FILE TABLE_ID

TARGET is a section id from the map (4.2, S17), a page range (p31, p31-34) or a line range (L120-180).
Supports PDF, DOCX, PPTX, Markdown, plain text and HTML (plus anything pandoc reads, if installed).
Standard library only; uses pdftotext, pypdf and pdfplumber when they are available.
Nothing is sent anywhere.
"""
import argparse
import bisect
import hashlib
import html
import html.parser
import json
import logging
import math
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import zipfile
from xml.etree import ElementTree as ET

VERSION = "1.0.0"   # this script's own version, printed by --version; not the Lembas release number
DEFAULT_MAP_BUDGET = 2500
DEFAULT_READ_TOKENS = 8000
DEFAULT_CACHE_HOURS = 24         # how long a parsed document is cached; ITHILDIN_CACHE_HOURS, 0 = no cache
CACHE_NAME = re.compile(r"[0-9a-f]{40}\.json")   # the names load() gives cache entries
# A Word or PowerPoint file is a zip. These limits stop a small file that unpacks to gigabytes (a zip
# bomb) from exhausting memory; real documents stay far below them.
MAX_ZIP_MEMBER = 100 * 1024 * 1024    # one XML part
MAX_ZIP_TOTAL = 500 * 1024 * 1024     # all the parts read from one file
GIST_WORDS = 28


def est_tokens(text):
    # About 3.5 characters per token: Claude's tokenizer splits code, numbers and symbols finely,
    # so the usual 4 undercounts technical documents. squeeze.py uses 3 (logs and data) and
    # scripts/count_tokens.py 4 (prose). All undercount Chinese, Japanese and Korean text.
    return (len(text) * 2 + 6) // 7


def words(text):
    return len(text.split())


def clip_words(text, n):
    w = text.split()
    return " ".join(w[:n]) + (" …" if len(w) > n else "")


def norm(s):
    return " ".join(s.split())   # same as collapsing \s+ to one space and stripping, and much faster


# ---------------------------------------------------------------------------
# Extraction: every format becomes a list of lines, each with a page (or None)
# ---------------------------------------------------------------------------

class Doc:
    def __init__(self, path, kind):
        self.path = path
        self.kind = kind
        self.lines = []        # [page or None, text]
        self.pages = None      # page count for paged formats
        self.headings = []     # dicts: line, level, num, title
        self.tables = []       # dicts: line, caption, rows (optional, for DOCX/PPTX)
        self.outline_source = "none"
        self.notes = []
        self.terms = []        # dicts: term, line (defined terms, filled in by finish)

    def add(self, text, page=None):
        self.lines.append([page, text])


def _run(cmd, timeout=180):
    # pdftotext and pandoc write UTF-8. Without naming it, Python would use the system code page on Windows.
    return subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=timeout)


def _pdf_reader(path):
    """pypdf's reader for `path`. Raises ImportError when pypdf is not installed."""
    from pypdf import PdfReader
    # pypdf logs a warning for each oddity in a damaged file; printed, they would end up in Claude's context.
    logging.getLogger("pypdf").setLevel(logging.ERROR)
    return PdfReader(path)


def _reader_once(path):
    """A function returning one shared pypdf reader for `path`, opened on first use. A PDF can need
    it three times (text fallback, bookmarks, type sizes), and parsing the file is the slow part.
    A failure is remembered too, so a damaged file is not parsed again only to fail again."""
    opened = []

    def get():
        if not opened:
            try:
                opened.append(_pdf_reader(path))
            except Exception as exc:
                opened.append(exc)
        if isinstance(opened[0], Exception):
            raise opened[0]
        return opened[0]
    return get


MAX_QUOTED = 8       # running headers and footers quoted in a note


def _ranges(what, numbers):
    """"page 4" or "pages 4, 15-17"."""
    runs = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    text = ", ".join(str(a) if a == b else f"{a}-{b}" for a, b in runs[:20]) + (", …" if len(runs) > 20 else "")
    return f"{what}{'s' if len(numbers) > 1 else ''} {text}"


def extract_pdf(path):
    doc = Doc(path, "PDF")
    reader = _reader_once(path)
    pages = None
    if shutil.which("pdftotext"):
        try:
            # An absolute path cannot be mistaken for an option, whatever the file is called.
            r = _run(["pdftotext", "-enc", "UTF-8", os.path.abspath(path), "-"])
        except (subprocess.TimeoutExpired, OSError):
            r = None                    # fall back to pypdf, as for a failed run
        if r is not None and r.returncode == 0:
            pages = r.stdout.split("\f")
            if pages and not pages[-1].strip():
                pages = pages[:-1]
    if pages is None:
        try:
            pages = [(p.extract_text() or "") for p in reader().pages]
        except ImportError:
            sys.exit("ithildin: reading PDF needs pdftotext (poppler-utils) or `pip install pypdf`.")
        except Exception as exc:
            sys.exit(f"ithildin: {os.path.basename(path)} could not be read as a PDF ({exc.__class__.__name__}: {exc}).")
    doc.pages = len(pages)
    for i, text in enumerate(pages, 1):
        for line in text.splitlines():
            line = norm(line)
            if line:
                doc.add(line, i)
    if sum(len(t) for _, t in doc.lines) < 40 * max(doc.pages, 1):
        doc.notes.append("Little or no text layer: this looks like a scanned PDF. OCR it first "
                         "(for example `ocrmypdf in.pdf out.pdf`) or read pages as images.")
    scanned = bool(doc.notes)
    removed = _strip_running_lines(doc)
    if not scanned:
        with_text = {p for p, _ in doc.lines}
        empty = [p for p in range(1, doc.pages + 1) if p not in with_text]
        if empty:
            doc.notes.append(f"No text found on {_ranges('page', empty)}: blank, or scanned images that need OCR "
                             "(for example `ocrmypdf --skip-text in.pdf out.pdf`). A search cannot find what they say.")
    if removed:
        more = f"; and {len(removed) - MAX_QUOTED} more" if len(removed) > MAX_QUOTED else ""
        doc.notes.append("Left out as page headers or footers, because they repeat: "
                         + "; ".join(f'"{clip_words(t, 40)}"' for t in removed[:MAX_QUOTED]) + more + ".")
    _pdf_outline(doc, reader)
    if not doc.headings:
        _pdf_font_headings(doc, reader=reader)
    return doc


def _pdf_font_headings(doc, max_pages=2000, reader=None):
    """Headings from type size: lines set noticeably larger than the body text."""
    if doc.pages > max_pages:
        return
    try:
        reader = reader() if reader else _pdf_reader(doc.path)
    except Exception:      # pypdf is not installed, or the file is damaged
        return
    runs = []          # (page, size, text)
    sizes = {}
    for pno, page in enumerate(reader.pages, 1):
        buf = []

        def visit(text, cm, tm, fd, fs, pno=pno, buf=buf):
            if not text:
                return
            scale = (math.hypot(tm[0], tm[1]) or 1) * (math.hypot(cm[0], cm[1]) or 1)
            size = round(fs * scale, 1)
            for part in text.split("\n"):
                if part.strip():
                    buf.append((size, part))
                    sizes[size] = sizes.get(size, 0) + len(part)
                else:
                    buf.append((None, ""))

        try:
            page.extract_text(visitor_text=visit)
        except Exception:
            continue
        cur_size, cur = None, []
        for size, part in buf + [(None, "")]:
            if size is not None and size == cur_size:
                cur.append(part)
                continue
            if cur:
                runs.append((pno, cur_size, norm(" ".join(cur))))
            cur_size, cur = size, ([part] if size is not None else [])
    if not sizes:
        return
    body = max(sizes, key=sizes.get)
    big = sorted({s for s in sizes if s >= body * 1.12}, reverse=True)
    if not big:
        return
    cands = [(p, s, t) for p, s, t in runs if s in big and 2 <= len(t) <= 140 and words(t) <= 16
             and re.search(r"[A-Za-z]", t) and not re.search(r"[.,;:]$", t)]
    if len(cands) < 3:
        return
    used = sorted({s for _, s, _ in cands}, reverse=True)[:4]
    level_of = {s: i + 1 for i, s in enumerate(used)}
    first_line_of_page = {}
    for idx, (p, _) in enumerate(doc.lines):
        first_line_of_page.setdefault(p, idx)
    taken = set()
    for p, s, t in cands:
        if s not in level_of:
            continue
        start = first_line_of_page.get(p)
        if start is None:
            continue
        want = re.sub(r"\W+", "", t.lower())[:30]
        i = start
        while i < len(doc.lines) and doc.lines[i][0] == p:
            have = re.sub(r"\W+", "", doc.lines[i][1].lower())
            if i not in taken and have and (want.startswith(have[:30]) or have.startswith(want)):
                taken.add(i)
                m = re.match(r"^(\d+(?:\.\d+)*)\.?\s+", t)
                doc.headings.append({"line": i, "level": level_of[s], "num": m.group(1) if m else "", "title": t})
                break
            i += 1
    doc.headings.sort(key=lambda h: h["line"])
    if len(doc.headings) >= 3:
        doc.outline_source = "type sizes (no bookmarks in the file)"
    else:
        doc.headings = []


def _numbered_headings(hits):
    """True when a line that recurs at page edges is a run of numbered headings, not a header or footer.

    `hits` is [(page, numbers in the line)]. A header's numbers either repeat ("Chapter 3" over the
    chapter's pages) or follow the page ("Page 12", "12 Maintenance Manual"). Headings such as
    "4 Chapter 4" never repeat, and their numbers follow the page only when every chapter is one page
    long, which cannot be told apart from a page number."""
    numbers = [n for _, n in hits]
    if not numbers[0] or len(set(numbers)) < len(numbers) or len({len(n) for n in numbers}) > 1:
        return False
    for pos in range(len(numbers[0])):
        offsets = {}
        for p, n in hits:
            offsets[n[pos] - p] = offsets.get(n[pos] - p, 0) + 1
        if max(offsets.values()) * 2 >= len(hits):   # follows the page, allowing a restart after front matter
            return False
    return True


def _strip_running_lines(doc):
    """Drop page headers and footers: lines that recur at the top or bottom of many pages. Returns the
    first of each kind, except those that are only a page number."""
    if not doc.pages or doc.pages < 4:
        return []
    by_page = {}
    for idx, (p, t) in enumerate(doc.lines):
        by_page.setdefault(p, []).append(idx)
    seen_on = {}   # line shape, digits as '#' -> [(page, the numbers in the line)]
    for p, idxs in by_page.items():
        seen = set()
        for i in idxs[:3] + idxs[-3:]:
            text = doc.lines[i][1].lower()
            key = re.sub(r"\d+", "#", text)
            if key not in seen:
                seen.add(key)
                seen_on.setdefault(key, []).append((p, tuple(int(n) for n in re.findall(r"\d+", text))))
    running = {k for k, hits in seen_on.items()
               if len(hits) >= max(3, 0.4 * doc.pages) and not _numbered_headings(hits)}
    if not running:
        return []
    keep, removed = [], {}
    for p, idxs in by_page.items():
        edge = set(idxs[:3] + idxs[-3:])
        for i in idxs:
            key = re.sub(r"\d+", "#", doc.lines[i][1].lower())
            if i in edge and key in running:
                removed.setdefault(key, doc.lines[i][1])
                continue
            keep.append(i)
    keep.sort()
    doc.lines = [doc.lines[i] for i in keep]
    return [text for key, text in removed.items() if re.sub(r"\b(page|pages|pg|p|of)\b|[\W_]", "", key)]


def _pdf_outline(doc, reader=None):
    try:
        reader = reader() if reader else _pdf_reader(doc.path)
        outline = reader.outline
    except Exception:      # pypdf is not installed, or the file is damaged
        return
    found = []

    def walk(items, level):
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            try:
                page = reader.get_destination_page_number(item) + 1
                title = norm(str(item.title))
            except Exception:
                continue
            if title:
                found.append((page, level, title))

    walk(outline or [], 1)
    if len(found) < 2:
        return
    first_line_of_page = {}
    for idx, (p, _) in enumerate(doc.lines):
        first_line_of_page.setdefault(p, idx)
    for page, level, title in found:
        start = first_line_of_page.get(page)
        if start is None:
            continue
        line_idx = start
        want = re.sub(r"\W+", "", title.lower())[:40]
        i = start
        while i < len(doc.lines) and doc.lines[i][0] == page:
            have = re.sub(r"\W+", "", doc.lines[i][1].lower())
            if want and (have.startswith(want[:25]) or want.startswith(have[:25]) and len(have) > 3):
                line_idx = i
                break
            i += 1
        m = re.match(r"^(\d+(?:\.\d+)*|[A-Z](?:\.\d+)*)\.?\s+(.*)$", title)
        num = m.group(1) if m and re.match(r"^\d", title) else ""
        doc.headings.append({"line": line_idx, "level": level, "num": num, "title": title})
    doc.headings.sort(key=lambda h: h["line"])
    if doc.headings:   # a scan has bookmarks but no text lines for them to point at
        doc.outline_source = "PDF bookmarks"


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(el, notes=None):
    """The text of `el`. `notes` maps note references to their marks, which go at the end: in place, "30 days[^1] of
    receipt" could no longer be found as "30 days of receipt". Without `notes` they are left out."""
    out, marks = [], []
    for node in el.iter():
        tag = node.tag
        if tag == W + "t" and node.text:
            out.append(node.text)
        elif tag == W + "tab":
            out.append("\t")
        elif tag in (W + "br", W + "cr"):
            out.append(" ")
        elif notes and tag in _DOCX_NOTES:
            marks.append(notes.get((tag, node.get(W + "id")), ""))
        elif tag == W + "p":
            out.append(" ")         # paragraphs in one cell or note are separate words
    return "".join(out) + (" " + "".join(marks) if marks else "")


# reference element -> (the part holding the notes, one note, heading, prefix of its marks)
_DOCX_NOTES = {W + "footnoteReference": ("word/footnotes.xml", W + "footnote", "Footnotes", ""),
               W + "endnoteReference": ("word/endnotes.xml", W + "endnote", "Endnotes", "e")}


def _docx_marks(body):
    """{(reference tag, id): "[^1]"}. Word numbers notes by where they are referred to, not by id."""
    marks, count = {}, {}
    for node in body.iter():
        key = node.tag, node.get(W + "id")
        if node.tag in _DOCX_NOTES and key not in marks:
            count[node.tag] = count.get(node.tag, 0) + 1
            marks[key] = f"[^{_DOCX_NOTES[node.tag][3]}{count[node.tag]}]"
    return marks


def _add_docx_notes(doc, z, marks):
    """Footnotes, then endnotes, after the text, each under a heading if the document has headings."""
    for ref, (part, tag, title, _) in _DOCX_NOTES.items():
        if part not in z.namelist():
            continue
        text = {n.get(W + "id"): norm(_docx_text(n)) for n in _zip_xml(z, part).iter(tag)}
        found = [(mark, text[i]) for (r, i), mark in marks.items() if r == ref and text.get(i)]
        if found and doc.headings:
            doc.headings.append({"line": len(doc.lines), "level": min(h["level"] for h in doc.headings), "num": "", "title": title})
        if found:
            doc.add(title)
        for mark, note in found:
            doc.add(f"{mark}: {note}")


def _add_docx_edges(doc, z):
    """Page headers and footers, each distinct line once, after the text. Returns False if one could not be read."""
    lines, complete = {}, True
    for part in sorted(n for n in z.namelist() if re.match(r"word/(header|footer)\d*\.xml$", n)):
        try:
            root = _zip_xml(z, part)
        except (ValueError, ET.ParseError):
            complete = False
            continue
        for block in _docx_children(root, (W + "p", W + "tbl")):
            text = norm(_docx_text(block))
            if re.search(r"[^\W\d_]", text):       # not just a page number
                lines.setdefault(text, part)
    if lines:
        title = "Headers and footers"
        if doc.headings:
            doc.headings.append({"line": len(doc.lines), "level": min(h["level"] for h in doc.headings), "num": "", "title": title})
        doc.add(title)
        for text in sorted(lines, key=lambda t: "/footer" in lines[t]):
            doc.add(text)
    return complete


def _note_unread(doc, parts):
    if parts:
        doc.notes.append(f"Not read: {', '.join(parts)}. A search cannot find what they say.")


def _has_text(z, part, tag, within=None):
    """Whether a part holds text: in any `tag` element, or only in those inside an element `within` accepts.
    A part that cannot be read counts, since what it says is unknown."""
    try:
        root = _zip_xml(z, part)
    except (ValueError, ET.ParseError):
        return True
    return any((t.text or "").strip() for el in root.iter() if within is None or within(el) for t in el.iter(tag))


CHART = re.compile(r"(word|ppt)/charts/chart\w*\.xml$")
SMARTART = re.compile(r"(word|ppt)/diagrams/data\d*\.xml$")


# Word wraps content controls (form fields, template placeholders, generated contents lists) and
# custom XML in these elements. Their contents are ordinary document text.
_DOCX_WRAPPERS = (W + "sdt", W + "sdtContent", W + "customXml")


def _docx_children(parent, tags):
    """Direct children of `parent` with one of `tags`, in document order, looking inside wrappers."""
    for child in parent:
        if child.tag in tags:
            yield child
        elif child.tag in _DOCX_WRAPPERS:
            yield from _docx_children(child, tags)


class TooLarge(ValueError):
    """A part of a Word or PowerPoint file unpacks to more than the limits allow."""


def _zip_read(z, name):
    """z.read(name), refused when the part, or all parts read so far, would unpack past the limits.
    zipfile stops at the size a part declares, so checking the declared size bounds the memory used."""
    size = z.getinfo(name).file_size
    total = getattr(z, "_ithildin_read", 0) + size
    if size > MAX_ZIP_MEMBER:
        raise TooLarge(f"{name} unpacks to {size:,} bytes, over the {MAX_ZIP_MEMBER:,}-byte limit for one part")
    if total > MAX_ZIP_TOTAL:
        raise TooLarge(f"{name} unpacks to {size:,} bytes, taking the file over the {MAX_ZIP_TOTAL:,}-byte limit")
    z._ithildin_read = total
    return z.read(name)


def _zip_xml(z, name):
    """A part parsed as XML. Office programs never write a document type declaration; a file that has one can
    define entities that expand far past the limits _zip_read checks, so it is refused."""
    data = _zip_read(z, name)
    if b"<!DOCTYPE" in data or b"<!DOCTYPE" in data.replace(b"\x00", b""):     # the second for UTF-16
        raise ValueError(f"{name} declares XML entities, which Word and PowerPoint never write")
    return ET.fromstring(data)


def extract_docx(path):
    doc = Doc(path, "Word document")
    with zipfile.ZipFile(path) as z:
        body = _zip_xml(z, "word/document.xml").find(W + "body")
        styles = {}
        if "word/styles.xml" in z.namelist():
            for st in _zip_xml(z, "word/styles.xml").iter(W + "style"):
                sid = st.get(W + "styleId")
                name = st.find(W + "name")
                lvl = st.find(f"{W}pPr/{W}outlineLvl")
                styles[sid] = ((name.get(W + "val") if name is not None else sid) or "",
                               int(lvl.get(W + "val")) + 1 if lvl is not None else None)
        marks = _docx_marks(body)
        _docx_body(doc, body, styles, marks)
        _add_docx_notes(doc, z, marks)
        complete = _add_docx_edges(doc, z)
        names = z.namelist()
        _note_unread(doc, [what for what, unread in (
            ("some headers and footers", not complete),
            ("comments", "word/comments.xml" in names and _has_text(z, "word/comments.xml", W + "t")),
            ("chart labels", any(map(CHART.match, names))),
            ("SmartArt text", any(map(SMARTART.match, names)))) if unread])
    if doc.headings:
        doc.outline_source = "Word heading styles"
    return doc


def _docx_body(doc, body, styles, marks):
    for child in _docx_children(body, (W + "p", W + "tbl")):
        if child.tag == W + "p":
            text = norm(_docx_text(child, marks))
            if not text:
                continue
            level = None
            ppr = child.find(W + "pPr")
            if ppr is not None:
                ps = ppr.find(W + "pStyle")
                ol = ppr.find(W + "outlineLvl")
                if ol is not None:
                    level = int(ol.get(W + "val")) + 1
                elif ps is not None:
                    name, slvl = styles.get(ps.get(W + "val"), (ps.get(W + "val"), None))
                    m = re.match(r"(?i)heading\s*(\d)", name or "")
                    if m:
                        level = int(m.group(1))
                    elif (name or "").lower() == "title":
                        level = 1
                    elif slvl:
                        level = slvl
            if level and level <= 9 and len(text) <= 200:
                text = norm(_docx_text(child))      # a heading is looked up by its title, so no note marks
                m = re.match(r"^(\d+(?:\.\d+)*)\.?\s+", text)
                doc.headings.append({"line": len(doc.lines), "level": level,
                                     "num": m.group(1) if m else "", "title": text})
            doc.add(text)
        elif child.tag == W + "tbl":
            rows = []
            for tr in _docx_children(child, (W + "tr",)):   # not .iter(): a nested table's rows are inside a cell
                cells = [norm(_docx_text(tc, marks)) for tc in _docx_children(tr, (W + "tc",))]
                rows.append(cells)
            _add_table(doc, rows)


def _add_table(doc, rows, page=None):
    if not rows:
        return
    caption = ""
    for back in range(1, 3):
        if len(doc.lines) >= back and re.match(r"(?i)^table\s+[\w.\-]+", doc.lines[-back][1]):
            caption = doc.lines[-back][1]
            break
    doc.tables.append({"line": len(doc.lines), "caption": caption, "rows": rows, "page": page})
    width = max(len(r) for r in rows)
    for r in rows:
        r = r + [""] * (width - len(r))
        doc.add("| " + " | ".join(c.replace("|", "/") for c in r) + " |", page)


P = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
PML = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _slide_order(z, names):
    """Slide parts in the order the deck shows them.

    PowerPoint records that order in ppt/presentation.xml and does not rename slide files when a
    slide is moved, so the numbers in the file names only say when each slide was created.
    Slides the list leaves out, and decks with no list, fall back to file-name order.
    """
    by_number = sorted(names, key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
    try:
        rels = _zip_xml(z, "ppt/_rels/presentation.xml.rels")
        listed = _zip_xml(z, "ppt/presentation.xml").iter(PML + "sldId")
    except (KeyError, ET.ParseError):
        return by_number
    targets = {r.get("Id"): r.get("Target") or "" for r in rels}
    ordered = []
    for slide in listed:
        target = targets.get(slide.get(REL_ID), "")
        name = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("ppt", target))
        if name in names and name not in ordered:
            ordered.append(name)
    return ordered + [n for n in by_number if n not in ordered]


def _is_notes_body(shape):
    return shape.tag == PML + "sp" and any(ph.get("type") == "body" for ph in shape.iter(PML + "ph"))


def _unread_slide_parts(z, slides):
    """What a deck holds besides its slides' own text, as phrases such as "speaker notes (slides 2, 5)"."""
    used_on = {}         # part -> the slides that refer to it
    names = z.namelist()
    for number, slide in enumerate(slides, 1):
        folder, name = slide.rsplit("/", 1)
        rels = f"{folder}/_rels/{name}.rels"
        if rels in names:
            try:
                targets = [r.get("Target") or "" for r in _zip_xml(z, rels)]
            except (ValueError, ET.ParseError):
                continue
            for target in targets:
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(folder, target))
                used_on.setdefault(part, []).append(number)
    found = []
    for what, wanted in (("speaker notes", re.compile(r"ppt/notesSlides/notesSlide\d+\.xml$")), ("chart labels", CHART),
                         ("SmartArt text", SMARTART), ("comments", re.compile(r"ppt/comments/\w+\.xml$"))):
        parts = [n for n in names if wanted.match(n)]
        if what == "speaker notes":      # PowerPoint also writes the part for a slide whose notes are empty
            parts = [n for n in parts if _has_text(z, n, P + "t", _is_notes_body)]
        if parts:
            on = sorted({number for n in parts for number in used_on.get(n, [])})
            found.append(what + (f" ({_ranges('slide', on)})" if on else ""))
    return found


def extract_pptx(path):
    doc = Doc(path, "PowerPoint deck")
    with zipfile.ZipFile(path) as z:
        names = _slide_order(z, [n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)])
        for i, name in enumerate(names, 1):
            root = _zip_xml(z, name)
            title_done = False
            for sp in root.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}sp"):
                is_title = any(ph.get("type") in ("title", "ctrTitle")
                               for ph in sp.iter("{http://schemas.openxmlformats.org/presentationml/2006/main}ph"))
                for para in sp.iter(P + "p"):
                    text = norm("".join(t.text or "" for t in para.iter(P + "t")))
                    if not text:
                        continue
                    if is_title and not title_done:
                        doc.headings.append({"line": len(doc.lines), "level": 1, "num": "", "title": text})
                        title_done = True
                    doc.add(text, i)
            for tbl in root.iter(P + "tbl"):
                rows = [[norm("".join(t.text or "" for t in tc.iter(P + "t"))) for tc in tr.iter(P + "tc")]
                        for tr in tbl.iter(P + "tr")]
                _add_table(doc, rows, i)
        doc.pages = len(names)
        _note_unread(doc, _unread_slide_parts(z, names))
    if doc.headings:
        doc.outline_source = "slide titles"
    return doc


MD_FENCE = re.compile(r"^\s*(`{3,}(?=[^`]*$)|~{3,})\s*(.*)$")   # ```x``` on one line is inline code
MD_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{2,}")
# A closing run of #s counts only after a space, so "C#" keeps its #.
MD_HEADING = re.compile(r"^(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
MD_UNDERLINE = re.compile(r"^ {0,3}(={3,}|-{3,})$")        # the line above it is a heading
MD_NOT_TITLE = re.compile(r"^\s*([-*+>|#]|\d+[.)]\s|```|~~~|    )")
SECTION_NUMBER = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+")


def _encoding(raw):
    """The encoding a text file's byte-order mark names; UTF-8 without one."""
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    # utf-8-sig drops a leading byte-order mark, which would otherwise hide a first-line heading.
    return "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"


def _read_text(path):
    with open(path, "rb") as f:
        raw = f.read()
    return raw.decode(_encoding(raw), "replace")


def extract_markdown(path, text=None, kind="Markdown"):
    doc = Doc(path, kind)
    if text is None:
        text = _read_text(path)
    fence = ""            # the marker of the open code fence, if any
    pending = []          # rows of a Markdown table being read
    para = 0              # how many lines the paragraph being read has so far
    above = ""            # the line before, with its indentation
    front_matter = False

    def flush_table():
        rows = [[norm(c) for c in r.strip().strip("|").split("|")] for r in pending
                if not MD_TABLE_RULE.match(r)]
        pending.clear()
        if rows:
            _add_table(doc, rows)

    for number, raw in enumerate(text.splitlines()):
        line = raw.rstrip()
        if line == "---" and (number == 0 or front_matter):    # settings between two rules at the top of the file
            front_matter = not front_matter
            para = 0
            doc.add(line)
            continue
        m = MD_UNDERLINE.match(line)
        if m and para == 1 and doc.lines and not fence and not front_matter and not MD_NOT_TITLE.match(above):
            title = doc.lines[-1][1]
            n = SECTION_NUMBER.match(title)
            doc.headings.append({"line": len(doc.lines) - 1, "level": 1 if m.group(1)[0] == "=" else 2,
                                 "num": n.group(1) if n else "", "title": title})
            doc.add(line)       # part of the exact text, though not of the section's gist
            para = 0
            continue
        above = line
        para = para + 1 if line.strip() and not MD_FENCE.match(line) else 0
        m = MD_FENCE.match(line)
        if m and not fence:
            fence = m.group(1)
        elif m and m.group(1).startswith(fence) and not m.group(2):   # same kind, at least as long, nothing after
            fence = ""
        if not fence and line.lstrip().startswith("|") and line.rstrip().endswith("|"):
            pending.append(line)
            para = 0
            continue
        if pending:
            flush_table()
        if not line.strip():
            continue
        m = None if fence else MD_HEADING.match(line)
        if m:
            title = m.group(2).strip()
            n = SECTION_NUMBER.match(title)
            doc.headings.append({"line": len(doc.lines), "level": len(m.group(1)),
                                 "num": n.group(1) if n else "", "title": title})
            doc.add(title)
            para = 0
        else:
            doc.add(line if fence else norm(line))
    if pending:
        flush_table()
    if doc.headings:
        doc.outline_source = "Markdown headings"
    return doc


class _HTMLText(html.parser.HTMLParser):
    SKIP = ("script", "style", "nav", "noscript", "title")   # <title> is the tab name, not page text
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "section",
             "article", "table", "blockquote", "dd", "dt"}

    def __init__(self):
        super().__init__()
        self.out = []
        self.buf = []
        self.skip = 0
        self.pre = 0
        self.head = None

    def flush(self):
        """Add the text gathered so far to `out` as (heading level or None, line)."""
        text = "".join(self.buf)
        self.buf = []
        if self.pre and not self.head:
            self.out += [(None, l.rstrip()) for l in text.splitlines() if l.strip()]
        elif norm(text):
            self.out.append((self.head, norm(text)))

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "br" and self.head:
            self.buf.append(" ")   # a break inside a heading is still one heading
            return
        if tag in self.BLOCK:
            self.flush()
            self.head = int(tag[1]) if re.match(r"h[1-6]$", tag) else None
        if tag == "pre":
            self.pre += 1
        if tag in ("td", "th"):
            self.buf.append(" | ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in self.BLOCK and tag != "br":
            self.flush()
            self.head = None
        if tag == "pre" and self.pre:
            self.pre -= 1

    def handle_data(self, data):
        if not self.skip:
            self.buf.append(data)


def extract_html(path):
    p = _HTMLText()
    p.feed(_read_text(path))
    p.flush()
    doc = Doc(path, "HTML page")
    for level, text in p.out:
        if level:
            n = SECTION_NUMBER.match(text)
            doc.headings.append({"line": len(doc.lines), "level": level, "num": n.group(1) if n else "", "title": text})
        doc.add(text)
    if doc.headings:
        doc.outline_source = "HTML headings"
    return doc


def extract_with_pandoc(path):
    # --sandbox stops pandoc following include directives (.. include::, \input, #+INCLUDE) and fetching
    # images, so a document cannot pull other files from this computer into what Claude reads.
    try:
        r = _run(["pandoc", "--sandbox", os.path.abspath(path), "-t", "gfm", "--wrap=none"])
    except subprocess.TimeoutExpired as exc:
        sys.exit(f"ithildin: pandoc did not finish reading {path} in {exc.timeout:.0f} seconds. Convert it to PDF, DOCX or Markdown.")
    if r.returncode != 0 and "sandbox" in r.stderr.lower():
        sys.exit("ithildin: the installed pandoc is too old to read files safely: it has no --sandbox option, "
                 "added in pandoc 2.15. Upgrade pandoc, or convert the file to PDF, DOCX or Markdown.")
    if r.returncode != 0:
        sys.exit(f"ithildin: pandoc could not read {path}: {r.stderr.strip()[:300]}")
    return extract_markdown(path, r.stdout, os.path.splitext(path)[1].lstrip(".").upper() + " document")


def extract_text(path):
    doc = extract_markdown(path, kind="Text")
    doc.headings = []
    doc.outline_source = "none"
    return doc


# ---------------------------------------------------------------------------
# Structure: heading detection when the file has none, sections, tables, terms
# ---------------------------------------------------------------------------

NUM_HEAD = re.compile(r"^(?:(?:section|chapter|article|part)\s+)?(\d{1,2}(?:\.\d{1,2}){0,4})\.?\s+(\S.{1,95})$", re.I)
NAMED_HEAD = re.compile(r"^(chapter|appendix|annex|part)\s+([A-Z0-9IVX]{1,5})\b[.:]?\s*(.{0,90})$", re.I)
TOC_LINE = re.compile(r"(\.{4,}|\s\.\s\.\s\.|…{2,})\s*\d+\s*$")


def _num_tuple(num):
    return tuple(int(x) for x in num.split("."))


def detect_headings(doc):
    """Find headings from numbering and casing when the file carries no outline."""
    toc_pages = set()
    if doc.pages:
        per_page = {}
        for p, t in doc.lines:
            c = per_page.setdefault(p, [0, 0])
            c[0] += 1
            if TOC_LINE.search(t) or (NUM_HEAD.match(t) and re.search(r"\s\d{1,4}$", t)):
                c[1] += 1
        toc_pages = {p for p, (n, k) in per_page.items() if n >= 5 and k / n >= 0.4}
    cands = []
    for idx, (p, t) in enumerate(doc.lines):
        if p in toc_pages or len(t) > 110 or TOC_LINE.search(t) or t.startswith("|"):
            continue
        m = NUM_HEAD.match(t)
        if m:
            title = m.group(2)
            if (title[0].isupper() and words(title) <= 14 and not re.search(r"[.,;:]$", title)
                    and sum(ch.isdigit() for ch in title) <= 0.3 * len(title)):
                cands.append({"line": idx, "num": m.group(1), "title": t,
                              "level": m.group(1).count(".") + 1})
                continue
        m = NAMED_HEAD.match(t)
        if m and (not m.group(3) or (m.group(3)[0].isupper() and words(t) <= 10
                                     and not re.search(r"[.,;]\s", m.group(3)))):
            cands.append({"line": idx, "num": "", "title": t, "level": 1})
            continue
        letters = re.sub(r"[^A-Za-z]", "", t)
        if (len(letters) >= 4 and t.upper() == t and 1 <= words(t) <= 8
                and not re.search(r"[.,;]$", t) and sum(ch.isdigit() for ch in t) <= 2):
            cands.append({"line": idx, "num": "", "title": t, "level": 1, "caps": True})
    # Numbered headings must move forward: drop list items and table rows that look like headings.
    out, last = [], None
    numbered = [c for c in cands if c["num"]]
    for c in cands:
        if not c["num"]:
            if c.get("caps") and len(numbered) >= 5:
                continue
            out.append(c)
            continue
        t = _num_tuple(c["num"])
        if last is None:
            ok = t[0] <= 3
        else:
            ok = t > last and t[0] <= last[0] + 2 and (len(t) <= len(last) + 1)
            if ok and len(t) > 1 and t[:-1] != last[:len(t) - 1] and t[-1] != 1:
                ok = t[:-1] == last[:len(t) - 1]
        if ok:
            out.append(c)
            last = t
    if numbered:
        caps_levels = 1
        for c in out:
            if c.get("caps") or not c["num"]:
                c["level"] = caps_levels
    for c in out:
        c.pop("caps", None)
    doc.headings = out
    if out:
        doc.outline_source = "numbering and layout (no bookmarks in the file)"


def finish(doc):
    if not doc.headings:
        detect_headings(doc)
    # Section ids: the document's own number when unique, otherwise S1, S2...
    seen = {}
    for h in doc.headings:
        if h["num"]:
            seen[h["num"]] = seen.get(h["num"], 0) + 1
    for i, h in enumerate(doc.headings, 1):
        h["id"] = h["num"] if h["num"] and seen.get(h["num"]) == 1 else f"S{i}"
    n = len(doc.lines)
    for i, h in enumerate(doc.headings):
        nxt_any = doc.headings[i + 1]["line"] if i + 1 < len(doc.headings) else n
        end = n
        for later in doc.headings[i + 1:]:
            if later["level"] <= h["level"]:
                end = later["line"]
                break
        h["end"] = end                 # exclusive, includes subsections
        h["body_end"] = nxt_any        # exclusive, own text only
        body = [t for _, t in doc.lines[h["line"] + 1:nxt_any] if not t.startswith("| ") and not MD_UNDERLINE.match(t)]
        h["gist"] = _gist(" ".join(body))
        h["words"] = sum(words(t) for _, t in doc.lines[h["line"]:end])
    # PDF tables and figures are found by caption; DOCX and PPTX tables were read directly.
    if doc.kind == "PDF":
        for idx, (p, t) in enumerate(doc.lines):
            m = re.match(r"^(Table|Figure|Fig\.)\s+([A-Z]?\d+(?:[.\-]\d+)*)[.:]?\s*(.{0,100})$", t)
            if m and m.group(3) and not TOC_LINE.search(t):
                kind = "table" if m.group(1) == "Table" else "figure"
                if kind == "table":
                    doc.tables.append({"line": idx, "caption": t, "page": p})
                else:
                    doc.tables.append({"line": idx, "caption": t, "page": p, "figure": True})
    for i, tb in enumerate([t for t in doc.tables if not t.get("figure")], 1):
        tb["id"] = f"T{i}"
    for i, tb in enumerate([t for t in doc.tables if t.get("figure")], 1):
        tb["id"] = f"F{i}"
    doc.terms = []
    seen_terms = set()
    for idx, (p, t) in enumerate(doc.lines):
        for m in re.finditer(r"[“\"]([A-Z][A-Za-z0-9 /&\-]{1,40})[”\"]\s*(?:\)|,)?\s*(?:means|shall mean|refers to|is defined as|has the meaning)", t):
            term = m.group(1).strip()
            if term.lower() not in seen_terms:
                seen_terms.add(term.lower())
                doc.terms.append({"term": term, "line": idx})
        for m in re.finditer(r"\((?:the|each,? a|collectively,? the)?\s*[“\"]([A-Z][A-Za-z0-9 /&\-]{1,40})[”\"]\)", t):
            term = m.group(1).strip()
            if term.lower() not in seen_terms:
                seen_terms.add(term.lower())
                doc.terms.append({"term": term, "line": idx})


def _gist(text):
    text = norm(text)
    if not text:
        return ""
    m = re.match(r"(.+?[.!?])(?:\s+[A-Z(\"“]|$)", text)
    first = m.group(1) if m else text
    return clip_words(first, GIST_WORDS)


# ---------------------------------------------------------------------------
# Loading with a cache
# ---------------------------------------------------------------------------

def _private_temp_dir(name):
    """A folder for `name` under the system temp folder that only the current user can read.

    The temp folder is shared, so another user could have made a folder of that name first and would
    then be able to read everything written into it. Such a folder is not used: `name-<uid>` is tried
    next, so later runs find the same folder, and a new private one is made only if that fails too."""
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


def cache_dir():
    """Where parsed documents are cached. They can hold confidential text, so the default folder is private.
    A folder named in ITHILDIN_CACHE is the user's own choice and keeps its permissions."""
    chosen = os.environ.get("ITHILDIN_CACHE")
    if chosen:
        os.makedirs(chosen, mode=0o700, exist_ok=True)
        return chosen
    return _private_temp_dir("ithildin")


def cache_hours():
    """How many hours a parsed document stays cached (ITHILDIN_CACHE_HOURS). 0 turns the cache off."""
    raw = os.environ.get("ITHILDIN_CACHE_HOURS", "").strip()
    if not raw:
        return DEFAULT_CACHE_HOURS
    try:
        hours = float(raw)
        if hours >= 0:
            return hours
    except ValueError:
        pass
    print(f"ithildin: ITHILDIN_CACHE_HOURS={raw!r} is not a number of hours; using {DEFAULT_CACHE_HOURS}", file=sys.stderr)
    return DEFAULT_CACHE_HOURS


def _prune(folder, hours):
    """Delete cache entries in `folder` older than `hours`. Only files with the names load() gives are
    touched, so an ITHILDIN_CACHE folder shared with other files is safe."""
    cutoff = time.time() - hours * 3600
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if not CACHE_NAME.fullmatch(name):
            continue
        p = os.path.join(folder, name)
        try:
            st = os.lstat(p)
            if stat.S_ISREG(st.st_mode) and st.st_mtime < cutoff:
                os.remove(p)
        except OSError:
            pass


PANDOC_EXTS = (".rst", ".odt", ".epub", ".rtf", ".org", ".tex", ".adoc", ".textile")


def _looks_binary(path):
    """True when the start of the file holds NUL bytes, which text never does and binary formats nearly always do.
    UTF-16 and UTF-32 text holds them too, but says what it is with a byte-order mark."""
    with open(path, "rb") as f:
        start = f.read(8192)
    return b"\x00" in start and _encoding(start) == "utf-8-sig"


def _office(extract, path, kind):
    """Read a Word or PowerPoint file, or exit with a message if it is not really one."""
    try:
        return extract(path)
    except TooLarge as exc:
        sys.exit(f"ithildin: {os.path.basename(path)} was not read: {exc}. A real {kind} file is far smaller; "
                 "this one may be built to exhaust memory.")
    except (zipfile.BadZipFile, KeyError, ET.ParseError, ValueError, TypeError, AttributeError) as exc:
        sys.exit(f"ithildin: {os.path.basename(path)} is not a valid {kind} file ({exc.__class__.__name__}: {exc}).")


def load(path):
    if not os.path.isfile(path):
        sys.exit(f"ithildin: no such file: {path}")
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    with open(os.path.abspath(__file__), "rb") as f:
        h.update(f.read())   # a new script version never reuses an old cache entry
    h.update(os.path.splitext(path)[1].lower().encode())   # the extension picks the parser
    hours = cache_hours()
    cpath = None
    if hours > 0:
        folder = cache_dir()
        _prune(folder, hours)
        cpath = os.path.join(folder, h.hexdigest() + ".json")
    if cpath and os.path.exists(cpath):
        try:
            with open(cpath) as f:
                d = json.load(f)
            doc = Doc(path, d["kind"])
            doc.__dict__.update(d)
            doc.path = path
            return doc
        except Exception:
            pass
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        doc = extract_pdf(path)
    elif ext in (".docx", ".docm"):
        doc = _office(extract_docx, path, "Word")
    elif ext == ".pptx":
        doc = _office(extract_pptx, path, "PowerPoint")
    elif ext in (".md", ".markdown", ".mdx"):
        doc = extract_markdown(path)
    elif ext in (".html", ".htm", ".xhtml"):
        doc = extract_html(path)
    elif ext in (".txt", ".text", ".log"):
        doc = extract_text(path)
    elif ext in PANDOC_EXTS and shutil.which("pandoc"):
        doc = extract_with_pandoc(path)
    elif ext in (".doc", ".ppt", ".odp", ".rtf"):
        target = "docx" if ext in (".doc", ".rtf") else "pptx"
        if shutil.which("soffice"):
            sys.exit(f"ithildin: convert first: soffice --headless --convert-to {target} {path}")
        sys.exit(f"ithildin: {ext} files cannot be read directly. Convert the file to {target} first, by saving it "
                 f"as {target} from the application that made it or with LibreOffice "
                 f"(soffice --headless --convert-to {target} FILE).")
    elif ext in (".odt", ".epub"):
        sys.exit(f"ithildin: reading {ext} files needs pandoc (https://pandoc.org), which is not installed. "
                 "Install it, or convert the file to PDF, DOCX or Markdown.")
    elif _looks_binary(path):
        # Without this, a spreadsheet or an image would be mapped as if its bytes were the document.
        sys.exit(f"ithildin: cannot read {os.path.basename(path)}: it is not a text file. Supported formats are "
                 "PDF, DOCX, PPTX, Markdown, HTML and plain text, plus what pandoc converts when it is installed.")
    else:
        doc = extract_text(path)        # an unknown extension or none: plain text, or markup read as text
    finish(doc)
    if not cpath:
        return doc
    # Written under another name and moved into place, so another process never reads half an entry and a
    # symlink in the way is replaced, not followed. _prune() knows the form of the temporary name.
    tmp = os.path.join(folder, os.urandom(20).hex() + ".json")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            json.dump({k: v for k, v in doc.__dict__.items() if k != "path"}, f)
        os.replace(tmp, cpath)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
    return doc


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------

def loc(doc, line_idx):
    if line_idx >= len(doc.lines):
        line_idx = len(doc.lines) - 1
    p = doc.lines[line_idx][0]
    return f"p{p}" if p is not None else f"L{line_idx + 1}"


def span(doc, start, end):
    a, b = loc(doc, start), loc(doc, max(start, end - 1))
    return a if a == b else f"{a}-{b[1:]}"


def section_of(doc, line_idx):
    best = None
    for h in doc.headings:
        if h["line"] <= line_idx:
            best = h
        else:
            break
    return best


def _section_finder(doc):
    """section_of for many lines: a binary search instead of a scan of every heading per line."""
    starts = [h["line"] for h in doc.headings]
    if any(a > b for a, b in zip(starts, starts[1:])):   # every extractor sorts them, but be sure
        return lambda i: section_of(doc, i)

    def find(i):
        k = bisect.bisect_right(starts, i)
        return doc.headings[k - 1] if k else None
    return find


def render_map(doc, budget, depth=None):
    total_words = sum(words(t) for _, t in doc.lines)
    total_tokens = est_tokens("\n".join(t for _, t in doc.lines))
    name = os.path.basename(doc.path)
    tables = [t for t in doc.tables if not t.get("figure")]
    figures = [t for t in doc.tables if t.get("figure")]
    size = f"{doc.pages} {'slides' if doc.kind.startswith('PowerPoint') else 'pages'}, " if doc.pages else ""
    head = (f"[ithildin map: {name} ({doc.kind}, {size}{total_words:,} words, ~{total_tokens:,} tokens). "
            f"{len(doc.headings)} sections, {len(tables)} tables, {len(figures)} figures. "
            f"Outline from {doc.outline_source}. "
            f"Read parts: ithildin.py read FILE <id|p12-14|L40-90>. Search: ithildin.py find FILE \"term\" \"other term\".]")
    out = [head]
    for n in doc.notes:
        out.append("NOTE: " + n)
    if not doc.headings:
        out.append("No section structure found. Use find to locate topics, then read page or line ranges.")
        step = max(1, len(doc.lines) // 20)
        out.append("Text samples by location:")
        for i in range(0, len(doc.lines), step):
            out.append(f"  {loc(doc, i)}: {clip_words(doc.lines[i][1], 14)}")
        return "\n".join(out)

    levels = sorted({h["level"] for h in doc.headings})
    # --depth counts the levels this document uses, from its shallowest. A file whose top headings
    # are "##" has no level 1, so comparing with the raw level would show nothing for --depth 1.
    max_level = levels[min(depth, len(levels)) - 1] if depth and depth > 0 else levels[-1]

    def build(max_lvl, gist_lvl):
        rows = []
        hidden = {}
        for h in doc.headings:
            if h["level"] > max_lvl:
                parent = None
                for p in reversed(rows):
                    if p[0]["level"] < h["level"]:
                        parent = p
                        break
                if parent is not None:
                    hidden[id(parent[0])] = hidden.get(id(parent[0]), 0) + 1
                continue
            rows.append((h, h["level"] <= gist_lvl))
        lines = []
        rel = min(levels)
        for h, show_gist in rows:
            ind = "  " * (h["level"] - rel)
            title = h["title"]
            if h["num"] and title.startswith(h["num"]):
                title = title[len(h["num"]):].lstrip(" .")
            label = h["id"]
            txt = f"{ind}{label} {title} | {span(doc, h['line'], h['end'])} | {h['words']:,}w"
            extra = hidden.get(id(h))
            if extra:
                txt += f" | {extra} subsections"
            if show_gist and h["gist"]:
                txt += f" | {h['gist']}"
            lines.append(txt)
        return lines

    top = levels[0]
    plans = [(max_level, max_level)] + [(lvl, g) for lvl in range(max_level, top - 1, -1)
                                        for g in range(lvl, top - 2, -1)]
    body = None
    for max_lvl, gist_lvl in plans:
        body = build(max_lvl, gist_lvl)
        if est_tokens("\n".join(body)) <= budget * 0.8:
            break
    if est_tokens("\n".join(body)) > budget * 0.8:
        body = body[: max(10, int(len(body) * (budget * 0.8) / max(est_tokens("\n".join(body)), 1)))]
        body.append("… outline cut to fit the budget; use --depth or find for the rest.")
    out.extend(body)
    rest = budget - est_tokens("\n".join(out))
    if tables or figures:
        out.append("Tables and figures:")
        for t in (tables + figures)[: max(5, rest // 30)]:
            cap = t["caption"] or ("columns: " + " | ".join(t["rows"][0])[:100] if t.get("rows") else "")
            dims = f" ({len(t['rows'])} rows)" if t.get("rows") else ""
            out.append(f"  {t['id']} {loc(doc, t['line'])}: {clip_words(cap, 16)}{dims}")
        shown = min(len(tables + figures), max(5, rest // 30))
        if shown < len(tables + figures):
            out.append(f"  … {len(tables + figures) - shown} more; find \"Table\" lists them.")
    if doc.terms:
        terms = ", ".join(f"{t['term']} ({loc(doc, t['line'])})" for t in doc.terms[:30])
        out.append(f"Defined terms: {terms}" + (f", … {len(doc.terms) - 30} more" if len(doc.terms) > 30 else ""))
    return "\n".join(out)


def _label(h):
    return h["title"] if h["title"].startswith(h["id"]) else f"{h['id']} {h['title']}"


def _same_number(doc, target):
    """The sections numbered `target`, when that is no section's id because several share the number."""
    t = target.strip().lstrip("§")
    if any(h["id"].lower() == t.lower() for h in doc.headings):
        return []
    return [h for h in doc.headings if h["num"] and h["num"] == t]


def resolve(doc, target):
    if not doc.lines:
        sys.exit("ithildin: this document has no text to read.")
    t = target.strip()
    m = re.match(r"^[pP](\d+)(?:\s*-\s*[pP]?(\d+))?$", t)
    if m:
        if not doc.pages:
            sys.exit("ithildin: this document has no pages; use a section id or a line range like L40-90.")
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        idxs = [i for i, (p, _) in enumerate(doc.lines) if p is not None and a <= p <= b]
        if not idxs:
            sys.exit(f"ithildin: no text on pages {a}-{b} (document has {doc.pages} pages).")
        return idxs[0], idxs[-1] + 1, f"pages {a}-{b}" if a != b else f"page {a}"
    m = re.match(r"^[lL](\d+)(?:\s*-\s*[lL]?(\d+))?$", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2) or m.group(1))
        n = len(doc.lines)
        # An impossible range used to print a header with nothing under it, which reads as "this part is empty".
        if a < 1:
            sys.exit("ithildin: lines are numbered from 1.")
        if b < a:
            sys.exit(f"ithildin: line range L{a}-{b} runs backwards; did you mean L{b}-{a}?")
        if a > n:
            sys.exit(f"ithildin: lines {a}-{b} are past the end; the document has {n} lines.")
        return a - 1, min(b, n), f"lines {a}-{b}"
    for h in doc.headings:
        if h["id"].lower() == t.lower().lstrip("§"):
            return h["line"], h["end"], _label(h)
    shared = _same_number(doc, t)
    if shared:
        return shared[0]["line"], shared[0]["end"], _label(shared[0])
    low = t.lower()
    hits = [h for h in doc.headings if low in h["title"].lower()]
    if len(hits) == 1:
        h = hits[0]
        return h["line"], h["end"], _label(h)
    if hits:
        sys.exit("ithildin: several sections match; pick one id: " +
                 "; ".join(f"{h['id']} {h['title']}" for h in hits[:10]))
    sys.exit(f"ithildin: no section, page or line range matches {target!r}. Run map to see ids.")


def render_read(doc, targets, max_tokens):
    out = []
    budget = max_tokens
    for position, target in enumerate(targets):
        a, b, label = resolve(doc, target)
        out.append(f"[ithildin read: {label}, {span(doc, a, b)}]")
        others = _same_number(doc, target)[1:]      # an annex that starts again from 1, for example
        if others:
            out.append(f"[other sections are numbered {target} too; read them by id: " +
                       "; ".join(_label(h) for h in others[:8]) + "]")
        cur = None
        used = 0
        for i in range(a, b):
            p, text = doc.lines[i]
            marker = f"p{p}" if p is not None else None
            if marker and marker != cur:
                out.append(f"[{marker}]")
                cur = marker
            cost = est_tokens(text) + 1
            if cost > max_tokens and i == a and position == 0:
                # This line can never fit, so telling the reader to continue from it would loop forever.
                part = text[:max(1, max_tokens * 7 // 2)]
                hint = f" Then continue with: read FILE L{i + 2}-{b}." if i + 1 < b else ""
                unread = targets[position + 1:]
                if unread:
                    hint += " Not read yet: " + ", ".join(unread) + "."
                out.append(part)
                out.append(f"[line L{i + 1} is cut after {len(part):,} of its {len(text):,} characters. "
                           f"To read all of it: --max-tokens {cost}.{hint}]")
                return "\n".join(out)
            if used + cost > budget:
                nxt = loc(doc, i)
                subs = [h for h in doc.headings if a < h["line"] < b and h["line"] >= i]
                hint = f" Continue with: read FILE L{i + 1}-{b}"
                if subs:
                    hint += " or by subsection: " + ", ".join(h["id"] for h in subs[:8])
                unread = targets[position + 1:]
                if unread:              # otherwise the reader cannot tell these were never reached
                    hint += ". Not read yet: " + ", ".join(unread)
                out.append(f"[truncated at {nxt} to stay under {max_tokens:,} tokens.{hint}]")
                return "\n".join(out)
            out.append(text)
            used += cost
        budget -= used
    return "\n".join(out)


def _excerpt(doc, i, rx, width=240):
    """Line `i` cut to `width` characters around the first match of `rx`, with … where text is left out."""
    text = doc.lines[i][1]
    if len(text) <= width:
        return text
    m = rx.search(_plain_quotes(text))
    if m is None and i + 1 < len(doc.lines):      # the phrase wraps onto the next line
        m = rx.search(_plain_quotes(text + " " + doc.lines[i + 1][1]))
    start = 0
    if m and m.end() > width:
        start = min(max(0, m.start() - width // 3), len(text) - width)
    end = start + width
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


# Typographic quotes and the plain ones people type match each other. One character each, so positions still agree.
QUOTES = str.maketrans(dict.fromkeys("‘’‚‛′", "'") | dict.fromkeys("“”„‟″", '"'))


def _plain_quotes(text):
    return text if text.isascii() else text.translate(QUOTES)


def render_find(doc, patterns, regex, limit, context):
    flags = re.I
    compiled = []
    for p in patterns:
        try:
            plain = _plain_quotes(p)
            compiled.append((p, re.compile(plain if regex else re.escape(plain), flags)))
        except re.error as exc:
            sys.exit(f"ithildin: invalid regular expression {p!r}: {exc}. Drop --regex to search for it as plain text.")
    out = []
    summary = []
    section_at = _section_finder(doc)
    texts = [_plain_quotes(t) for _, t in doc.lines]
    missed = False
    for label, rx in compiled:
        hits = []
        for i, t in enumerate(texts):
            if rx.search(t):
                hits.append(i)
            elif i + 1 < len(texts) and rx.search(t + " " + texts[i + 1]):
                if not rx.search(texts[i + 1]):
                    hits.append(i)   # the phrase wraps onto the next line
        missed = missed or not hits
        secs = []
        for i in hits:
            s = section_at(i)
            sid = s["id"] if s else "-"
            if sid not in secs:
                secs.append(sid)
        summary.append(f"{label!r}: {len(hits)} hits in {len(secs)} sections" +
                       (f" ({', '.join(secs[:12])}{', …' if len(secs) > 12 else ''})" if secs and secs != ['-'] else ""))
        out.append(f"== {label!r} ({len(hits)} hits)")
        shown = set()
        listed = set(hits[:limit])   # a hit already printed as context for the one before it is still a hit
        for i in hits[:limit]:
            s = section_at(i)
            sid = f"§{s['id']}" if s else ""
            lo, hi = max(0, i - context), min(len(doc.lines), i + context + 1)
            for j in range(lo, hi):
                if j in shown:
                    continue
                shown.add(j)
                mark = ">" if j in listed else " "
                out.append(f"{mark}{loc(doc, j)} {sid} | {_excerpt(doc, j, rx)}")
        if len(hits) > limit:
            out.append(f"  … {len(hits) - limit} more; narrow the pattern or raise -n.")
    if missed:       # what was not read is one reason for finding nothing
        out.extend("NOTE: " + n for n in doc.notes)
    return "[ithildin find: " + "; ".join(summary) + "]\n" + "\n".join(out)


def _caption_top(page, caption):
    """Vertical position of a caption on a pdfplumber page, or None."""
    want = caption.split()[:4]
    if not want:
        return None
    ws = page.extract_words()
    for i in range(len(ws) - len(want) + 1):
        if all(ws[i + k]["text"] == want[k] for k in range(len(want))):
            return ws[i]["top"]
    return None


def render_table(doc, tid):
    match = [t for t in doc.tables if t["id"].lower() == tid.lower()]
    if not match:
        sys.exit(f"ithildin: no table {tid!r}. Tables: " + ", ".join(t["id"] for t in doc.tables[:40]))
    t = match[0]
    if t.get("figure"):
        where = f"p{t['page']}" if t.get("page") else loc(doc, t["line"])
        sys.exit(f"ithildin: {t['id']} is a figure ({t['caption']}), which has no rows. "
                 f"Use read {where} for the text around it.")
    if t.get("rows"):
        rows = t["rows"]
        head = f"[ithildin table {t['id']} at {loc(doc, t['line'])}: {t['caption'] or 'no caption'}, {len(rows)} rows]"
        return head + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows)
    if doc.kind == "PDF":
        try:
            import pdfplumber
        except ImportError:
            pdfplumber = None
        if pdfplumber is not None:
            page_no = t["page"]
            pick = None
            with pdfplumber.open(doc.path) as pdf:
                cap_top = _caption_top(pdf.pages[page_no - 1], t["caption"]) if page_no <= len(pdf.pages) else None
                for pn in (page_no, page_no + 1):
                    if not 1 <= pn <= len(pdf.pages):
                        continue
                    page = pdf.pages[pn - 1]
                    tables = sorted(page.find_tables(), key=lambda x: x.bbox[1])
                    for tb in tables:
                        # The table under this caption: first grid below it, or first grid on the next page.
                        if pn == page_no and cap_top is not None and tb.bbox[1] < cap_top - 2:
                            continue
                        data = tb.extract()
                        if data and len(data) > 1:
                            pick = (pn, data)
                            break
                    if pick:
                        break
            if pick:
                pn, tb = pick
                rows = [[norm(c or "") for c in r] for r in tb]
                head = f"[ithildin table {t['id']} ({t['caption']}), extracted from p{pn}, {len(rows)} rows]"
                return head + "\n" + "\n".join("| " + " | ".join(r) + " |" for r in rows)
        # A caption at the foot of a page is often followed by its table on the next page.
        last = t["page"] + 1 if t["page"] < (doc.pages or 0) else t["page"]
        a, b, _ = resolve(doc, f"p{t['page']}-{last}" if last > t["page"] else f"p{t['page']}")
        start = t["line"]
        return (f"[ithildin table {t['id']}: no table grid detected; text after the caption follows]\n" +
                "\n".join(x for _, x in doc.lines[start:min(b, start + 60)]))
    sys.exit("ithildin: no rows stored for this table.")


def _env_int(name, default):
    """A whole-number setting from the environment; a bad value is reported and the default used."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        sys.stderr.write(f"ithildin: {name}={raw!r} is not a whole number; using {default}.\n")
        return default


def _write(stream, text):
    """Write text as UTF-8, whatever encoding the terminal reports.

    The reader is Claude, which expects UTF-8. Python would otherwise use the system code page on
    Windows and fail on, or mis-encode, any character in the document that lies outside it.
    """
    raw = getattr(stream, "buffer", None)
    if raw is None:                     # a text-only stream, such as io.StringIO in tests
        stream.write(text)
        return
    stream.flush()
    raw.write(text.encode("utf-8", "replace"))
    raw.flush()


def main(argv=None):
    ap = argparse.ArgumentParser(prog="ithildin.py", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("map", help="outline, page ranges, gists, tables, terms")
    m.add_argument("file")
    m.add_argument("--budget", type=int, default=_env_int("ITHILDIN_MAP_BUDGET", DEFAULT_MAP_BUDGET))
    m.add_argument("--depth", type=int)
    f = sub.add_parser("find", help="search; several patterns in one call")
    f.add_argument("file")
    f.add_argument("patterns", nargs="+")
    f.add_argument("--regex", action="store_true")
    f.add_argument("-n", type=int, default=20)
    f.add_argument("-C", type=int, default=0)
    r = sub.add_parser("read", help="exact text of sections, pages or lines")
    r.add_argument("file")
    r.add_argument("targets", nargs="+")
    r.add_argument("--max-tokens", type=int, default=DEFAULT_READ_TOKENS)
    t = sub.add_parser("table", help="one table as rows")
    t.add_argument("file")
    t.add_argument("table_id")
    sub.add_parser("version")
    args = ap.parse_args(argv)
    if args.cmd == "version":
        _write(sys.stdout, VERSION + "\n")
        return
    doc = load(args.file)
    if args.cmd == "map":
        view = render_map(doc, args.budget, args.depth)
    elif args.cmd == "find":
        view = render_find(doc, args.patterns, args.regex, args.n, args.C)
    elif args.cmd == "read":
        view = render_read(doc, args.targets, args.max_tokens)
    else:
        view = render_table(doc, args.table_id)
    _write(sys.stdout, view + "\n")


if __name__ == "__main__":
    main()
