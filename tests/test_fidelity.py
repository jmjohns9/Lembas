#!/usr/bin/env python3
"""Fidelity tests: hide one event in realistic output and check that the reader learns of it.

Run: python3 tests/test_fidelity.py

Each test plants one failure at a seeded random place. The summary must show it, count it, or print a
command that finds it. The background has more line patterns than a summary lists, so an event cannot
show up by luck among the commonest patterns; Background checks that. A test marked expectedFailure is
a known gap, named in the comment above it: whoever fixes the gap has to remove the mark.
"""
import json
import os
import random
import re
import sys
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402
import squeeze  # noqa: E402
import ithildin  # noqa: E402

SEEDS = range(4)
LINES = 3000
STAMP = "2026-01-01 00:00:00 "
# What a summary may say when its input stops in the middle.
CUT = re.compile(r"truncat|incomplete|cut off|cut short|partial|ends (early|in the middle)|not valid|invalid", re.I)
CHATTER = (
    "cache warmed for shard {}|session {} opened by scheduler|route table rebuilt with {} entries|"
    "metrics flushed to collector {}|lease {} renewed on node|worker {} picked a job from queue|"
    "invoice {} rendered as document|thumbnail {} written to bucket|index segment {} merged|"
    "heartbeat {} received from peer|config revision {} applied|token {} issued to client|"
    "replica {} caught up with leader|mail {} handed to relay|snapshot {} uploaded|"
    "migration step {} checked|feature flag {} read from store|audit record {} appended|"
    "webhook {} delivered to partner|profile {} loaded from disk").split("|")


def chatter(rnd, stamp=""):
    return stamp + rnd.choice(CHATTER).format(rnd.randrange(10000))


def plant(seed, block, line=None, n=LINES):
    """n background lines with `block` put in at a random place."""
    rnd = random.Random(seed)
    lines = [(line or chatter)(rnd) for _ in range(n)]
    at = rnd.randrange(100, n - 100)
    return "\n".join(lines[:at] + block + lines[at:]) + "\n"


def summary(text, name=None):
    view = squeeze.squeeze(text, name, original_path="/x/original")[0]
    assert view is not None, "the input was passed through, so there is no summary to check"
    return view


def reported(view, token, planted):
    """True when the summary shows the token, or prints a grep command that finds the planted text."""
    return token in view or any(re.search(p, planted, re.I | re.M) for p in re.findall(r"grep -n -i -E '([^']*)'", view))


class Background(unittest.TestCase):
    """The tests below mean something only if an ordinary line in the same place is left out."""

    def test_an_ordinary_line_is_not_shown(self):
        for stamp in ("", STAMP + "INFO "):
            for seed in SEEDS:
                text = plant(seed, [stamp + "ordinary zqx note"], lambda r: chatter(r, stamp))
                self.assertGreaterEqual(len({squeeze.template(l) for l in text.split("\n")}), 12)
                self.assertFalse(reported(summary(text), "zqx", "ordinary zqx note"), (stamp, seed))


class TestRunners(unittest.TestCase):
    """One failing test among hundreds that pass, between other output."""

    def check(self, passing, failing):
        for seed in SEEDS:
            def line(rnd):
                return passing.format(rnd.randrange(10000)) if rnd.random() < 0.4 else chatter(rnd)
            view = summary(plant(seed, failing, line))
            self.assertTrue(reported(view, "Zqx", "\n".join(failing)), (seed, view))

    def test_go(self):
        self.check("--- PASS: TestCase{} (0.00s)", ["--- FAIL: TestZqx (0.01s)", "    total_test.go:12: got 23, want 24"])

    def test_jest(self):
        self.check("PASS src/case{}.test.js", ["FAIL src/Zqx.test.js", "  Zqx", "    ✕ adds the tax (3 ms)"])

    def test_tap(self):
        self.check("ok {} - handles the case", ["not ok 77 - Zqx rounds the total", "  ---", "  want: 24", "  ..."])

    def test_maven(self):
        row = "Tests run: 40, Failures: {}, Errors: 0, Skipped: 0, Time elapsed: 0.2 s - in com.acme."
        self.check(row.format(0) + "Case{}Test", [row.format(3) + "ZqxTest"])


class Repeats(unittest.TestCase):
    def test_one_different_stack_trace_among_repeats(self):
        def block(name, number):
            return [STAMP + "ERROR unhandled exception in request", "Traceback (most recent call last):",
                    f'  File "/srv/{name}.py", line {number}, in load', "KeyError: 'id'"]
        for seed in SEEDS:
            rnd = random.Random(seed)
            blocks = [block("orders", 10) for _ in range(40)]
            blocks[rnd.randrange(1, 40)] = block("zqx", 99)
            text = "\n".join(l for b in blocks for l in b + [chatter(rnd, STAMP + "INFO ") for _ in range(50)])
            self.assertIn("zqx.py", summary(text), seed)


class Data(unittest.TestCase):
    def rows(self, seed, bad):
        rnd = random.Random(seed)
        rows = [f"{i},{rnd.choice('NSEW')},{rnd.uniform(10, 99):.2f}" for i in range(LINES)]
        at = rnd.randrange(100, LINES - 100)
        rows[at] = f"{at},N,{bad}"
        return "id,region,amount\n" + "\n".join(rows) + "\n", at + 2

    def test_a_failure_in_a_nested_json_list(self):
        for seed in SEEDS:
            items = [{"id": i, "status": "ok", "steps": [{"name": "build", "status": "ok"}, {"name": "ship", "status": "ok"}]}
                     for i in range(1000)]
            items[random.Random(seed).randrange(10, 990)]["steps"][1] = {"name": "zqx", "status": "failed"}
            self.assertIn("zqx", summary(json.dumps(items), "runs.json"), seed)

    def test_an_extreme_number_in_a_csv_column(self):
        """The control for the next test: the same rows, with a fault that is reported."""
        for seed in SEEDS:
            text, line = self.rows(seed, "98765.00")
            self.assertRegex(summary(text, "sales.csv"), rf"\bL{line}\b")

    # Gap: a column is called numeric when nearly all of its cells are, and the cells that are not
    # numbers are left out of the totals without a word.
    @unittest.expectedFailure
    def test_text_in_a_numeric_csv_column(self):
        for seed, bad in zip(SEEDS, ("12.5O", "ERR", "see note", "?")):
            text, line = self.rows(seed, bad)
            view = summary(text, "sales.csv")
            self.assertTrue(bad in view or re.search(rf"\bL{line}\b", view), view)


class CutOff(unittest.TestCase):
    """Input that stops in the middle, as a full disk or a killed process leaves it."""

    def test_whole_input_is_not_called_cut_off(self):
        """The control: the words looked for below do not appear for complete input."""
        table, records, log = self.table(), self.records(), self.log()
        for text, name in ((table, "a.csv"), (records, "a.json"), (log + "    x = y[0]\nKeyError: 0\n", "a.log")):
            self.assertNotRegex(summary(text, name), CUT)

    def table(self):
        return "id,region,amount\n" + "".join(f"{i},N,{i % 90 + 100}.55\n" for i in range(LINES))

    def records(self):
        return json.dumps([{"id": i, "status": "ok"} for i in range(LINES)])

    def log(self):
        rnd = random.Random(1)
        return ("".join(chatter(rnd, STAMP + "INFO ") + "\n" for _ in range(LINES)) + STAMP + "ERROR payment failed\n"
                'Traceback (most recent call last):\n  File "pay.py", line 3, in charge\n')

    def test_json_lines_cut_in_a_record(self):
        text = "\n".join(json.dumps({"id": i, "status": "ok"}) for i in range(LINES))[:-9]
        self.assertIn("_unparsed_line", summary(text, "a.jsonl"))

    # Gap: the last row "2999,N,1" has every field, so it is shown and added up as a normal row. That the
    # file has no final line break is the only sign, and it is not mentioned.
    @unittest.expectedFailure
    def test_csv_cut_in_a_number(self):
        text = self.table()[:-6]
        self.assertTrue(text.endswith(f"{LINES - 1},N,1"), text[-20:])
        self.assertRegex(summary(text, "a.csv"), CUT)

    # Gap: JSON that does not parse is shown as plain text, without saying that it is broken.
    @unittest.expectedFailure
    def test_json_cut_in_an_object(self):
        self.assertRegex(summary(self.records()[:-9], "a.json"), CUT)

    # Gap: the error is shown, but not that its stack trace stops before the exception.
    @unittest.expectedFailure
    def test_log_cut_in_a_traceback(self):
        self.assertRegex(summary(self.log() + "    x = y[", "a.log"), CUT)


def find(path, term):
    return support.capture(ithildin.main, ["find", path, term])


class Documents(unittest.TestCase):
    def test_word_page_headers_are_searched(self):
        path = support.tmp("fidelity", "header.docx")
        body = support.w_p("Pump", outline=0) + "".join(support.w_p(f"Check part {i} before each shift.") for i in range(30))
        header = f'<w:hdr xmlns:w="{support.W_NS}">{support.w_p("Do not run above 5 bar")}</w:hdr>'
        support.make_docx(path, body)
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("word/header1.xml", header)
        self.assertIn("'above 5 bar': 1 hits", find(path, "above 5 bar"))
        self.assertIn("'above 6 bar': 0 hits", find(path, "above 6 bar"))

    def test_a_curly_apostrophe_matches_a_straight_one(self):
        path = support.write(support.tmp("fidelity", "lease.md"), "# Lease\n\nThe Landlord\u2019s Consent is needed.\n")
        self.assertIn("1 hits", find(path, "Landlord's Consent"))
        self.assertIn("0 hits", find(path, "Tenant's Consent"))

    def test_a_pdf_with_some_scanned_pages(self):
        try:
            import pypdf  # noqa: F401
            from reportlab.pdfgen import canvas
        except ImportError:
            self.skipTest("reportlab and pypdf are needed")
        scanned = sorted(random.Random(3).sample(range(2, 20), 4))
        path = support.tmp("fidelity", "scanned.pdf")
        pdf = canvas.Canvas(path)
        for page in range(1, 21):
            if page in scanned:
                pdf.rect(100, 100, 300, 500, fill=1)       # a picture of a page: marks, but no text
            else:
                for j in range(8):
                    pdf.drawString(72, 720 - 20 * j, f"Part {chr(64 + page)} step {j}: tighten bolt {page * j} and note the reading.")
            pdf.showPage()
        pdf.save()
        note = re.search(r"No text found on pages ([\d, -]+)", find(path, "zqx"))
        self.assertIsNotNone(note)
        pages = []
        for part in note.group(1).split(","):
            first, _, last = part.strip().partition("-")
            pages += range(int(first), int(last or first) + 1)
        self.assertEqual(pages, scanned)


if __name__ == "__main__":
    unittest.main()
