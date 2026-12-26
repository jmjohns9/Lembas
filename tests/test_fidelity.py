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

    def test_text_in_a_numeric_csv_column(self):
        for seed, bad in zip(SEEDS, ("12.5O", "ERR", "see note", "?")):
            text, line = self.rows(seed, bad)
            view = summary(text, "sales.csv")
            self.assertIn(f'! 1 cell is not a number and is left out of these figures: "{bad}" at L{line}', view)
            total = sum(int(r.split(",")[2].replace(".", "")) for r in text.split("\n")[1:-1] if bad not in r)
            self.assertIn(f"sum {total / 100:,.2f}", view)      # the column keeps its totals

    def test_repeated_text_in_a_numeric_column_is_counted(self):
        cells = [str(i) for i in range(1, 1001)]
        cells[99:900:100] = ["ERR"] * 9
        cells[500] = "n.b."
        view = summary("id,qty\n" + "".join(f"k{i},{c}\n" for i, c in enumerate(cells * 3)), "a.csv")
        self.assertIn("qty (int)", view)
        self.assertIn('! 30 cells are not numbers and are left out of these figures: "ERR"×27, first at L101; "n.b."×3, first at L502', view)

    def test_a_column_of_text_with_some_numbers_stays_text(self):
        rows = "".join(f"{i},{i if i % 5 else 'A' + str(i)}\n" for i in range(3000))      # 20% are not numbers
        view = summary("id,code\n" + rows, "a.csv")
        self.assertIn("code (text)", view)
        self.assertNotIn("not numbers", view)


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

    def test_csv_cut_in_a_number(self):
        for cut in (6, 5, 4, 3, 2):         # "1", "12", "128", "128." and "128.5" of "128.55"
            self.assertRegex(summary(self.table()[:-cut], "a.csv"), rf"L{LINES + 1} .*cut off", cut)

    def test_csv_cut_in_a_number_after_a_bad_or_empty_cell(self):
        rows = self.table()[:-5].split("\n")
        for cell in ("ERR", ""):
            text = "\n".join(rows[:1500] + [f"1499,N,{cell}"] + rows[1501:])
            self.assertRegex(summary(text, "a.csv"), rf"L{LINES + 1} .*cut off", cell)
            whole = "\n".join(rows[:1500] + [f"1499,N,{cell}"] + rows[1501:-1])
            self.assertNotRegex(summary(whole, "a.csv"), CUT)
            self.assertNotRegex(summary(whole + "\n3000,N," + cell, "a.csv"), CUT)

    def test_csv_cut_in_a_date_or_before_the_last_value(self):
        text = "id,day\n" + "".join(f"{i},2026-01-{i % 28 + 1:02d}\n" for i in range(LINES))
        for cut in (2, 5, 11):
            self.assertRegex(summary(text[:-cut], "a.csv"), rf"L{LINES + 1} .*cut off", cut)

    def test_a_whole_csv_without_a_final_line_break_is_not_called_cut_off(self):
        mixed = "id,v\n" + "".join(f"{i},{i * 7 % 1000}\n" for i in range(LINES)) + "3000,4"
        for text in (self.table()[:-1], self.table() + "3000,N,1\n", mixed, self.table() + "3000,N,ERR"):
            self.assertNotRegex(summary(text, "a.csv"), CUT)

    # Gap: where the values have no fixed form, a shortened one looks like any other: "2999,99" of
    # "2999,993". The missing line break is not proof, because many programs leave it out.
    @unittest.expectedFailure
    def test_csv_cut_in_a_number_of_varying_length(self):
        text = "id,v\n" + "".join(f"{i},{i * 7 % 1000}\n" for i in range(LINES))
        self.assertRegex(summary(text[:-2], "a.csv"), CUT)

    def test_json_cut_in_an_object(self):
        for cut in (1, 2, 9, 20):
            self.assertRegex(summary(self.records()[:-cut], "a.json"), CUT)
        big = json.dumps([{"id": i, "status": "ok"} for i in range(9000)])      # piped: no name to go by
        self.assertRegex(summary(big[:-9]), CUT)

    def test_broken_json_names_the_place(self):
        text = json.dumps([{"id": i, "status": "ok"} for i in range(LINES)], indent=1).replace('"id": 1500,', '"id": 1500')
        view = summary(text, "a.json")
        self.assertRegex(view, r"not valid JSON: .* at L6004\b")
        self.assertNotIn("cut off", view)

    def test_other_text_in_a_json_file_is_not_called_cut_off(self):
        page = "<html>\n" + "<p>Service unavailable, try again later</p>\n" * 300
        for text in (page, self.records() + "\nDone in 3 s\n"):
            view = summary(text, "a.json")
            self.assertIn("not valid JSON", view)
            self.assertNotRegex(view, "cut off")

    def test_a_log_that_starts_with_a_bracket_is_not_called_broken_json(self):
        rnd = random.Random(2)
        for start in ("[INFO] ", "[2026-01-01 00:00:00] ", "{main} "):
            self.assertNotIn("JSON", summary("\n".join(start + chatter(rnd) for _ in range(9000))), start)

    def test_log_cut_in_a_traceback(self):
        for rest in ("", "    x = y[", '    x = y[0]\n  File "b.py", li'):
            self.assertRegex(summary(self.log() + rest, "a.log"), r"stack trace.*cut off", rest)
        java = self.log().split("Traceback")[0] + "java.lang.IllegalStateException: no\n\tat com.acme.Pay.run(Pay.java:7)\n\tat com.acme.Pa"
        self.assertRegex(summary(java, "a.log"), r"stack trace.*cut off")
        self.assertNotRegex(summary(java + "y.main(Pay.java:3)", "a.log"), CUT)

    def test_a_whole_node_stack_trace_is_not_called_cut_off(self):
        node = self.log().split("Traceback")[0] + "Error: no\n    at pay (/srv/pay.js:7:3)\n    at node:internal/main/run:36:49"
        self.assertNotRegex(summary(node, "a.log"), CUT)
        self.assertRegex(summary(node[: node.index(".js")], "a.log"), r"stack trace.*cut off")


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
