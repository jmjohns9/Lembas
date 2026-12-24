#!/usr/bin/env python3
"""Regression tests for the second review: one class per finding, I-46 onward, in docs/CODE_REVIEW.md.

Each class holds at least one test that was seen to fail against the unfixed code; the others guard
behaviour the fix had to keep. Run: python3 tests/test_regressions_2.py
"""
import json
import os
import subprocess
import sys
import sysconfig
import threading
import time
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402
import squeeze  # noqa: E402
import ithildin  # noqa: E402

FILL = [f"2026-01-01 00:00:{i % 60:02d} INFO tick {i}" for i in range(1500)]


def view_of(lines, kind="auto", **kw):
    text = lines if isinstance(lines, str) else "\n".join(lines)
    return squeeze.squeeze(text, kind=kind, original_path="/x.log", **kw)[0]


def doc_file(name, data):
    path = support.tmp("regressions2", name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


def ith(*args):
    """Run ithildin in-process; return what it printed, or its exit message."""
    try:
        return support.ithildin_out(*args)
    except SystemExit as exc:
        return str(exc.code)


def seconds(code, data=""):
    """How long a snippet takes in its own process, stopped at 10 s so slow code fails instead of hanging."""
    start = time.time()
    try:
        subprocess.run([sys.executable, "-c", code], input=data.encode(), timeout=10, check=True)
    except subprocess.TimeoutExpired:
        return 99
    return time.time() - start


class I46_NestedErrors(unittest.TestCase):
    def test_a_new_error_inside_a_repeated_block_is_shown(self):
        view = view_of(FILL + ["ERROR build failed", "  error: missing alpha"] + FILL
                       + ["ERROR build failed", "  error: missing beta"] + FILL)
        self.assertIn("missing alpha", view)
        self.assertIn("missing beta", view)

    def test_a_block_that_repeats_exactly_is_still_shown_once(self):
        block = ["ERROR build failed", "  error: missing alpha"]
        view = view_of(FILL + block + FILL + block + FILL)
        self.assertEqual(view.count("missing alpha"), 1)
        self.assertIn("(1 distinct)", view)


class I47_CarriageReturns(unittest.TestCase):
    def test_an_error_overwritten_by_a_progress_bar_is_kept(self):
        view = view_of(FILL + ["ERROR disk gone\rprogress 99%\rprogress 100%"] + FILL)
        self.assertIn("ERROR disk gone", view)
        self.assertNotIn("99%", view)
        self.assertIn("progress 100%", view)

    def test_a_file_with_only_carriage_returns_keeps_its_lines(self):
        self.assertEqual(squeeze.clean("a\rb\rc"), "a\nb\nc")
        self.assertEqual(squeeze.clean("10%\r50%\r100%\nnext"), "100%\nnext")


class I48_HookRegexTime(unittest.TestCase):
    hook = support.load_script("squeeze_hook_regressions_2", support.HOOK_PY)

    def test_repeated_wrapper_words_do_not_hang_the_hook(self):
        for command in ("git " * 3000 + "z", "sudo env " * 1500 + "z", "\n" * 20000 + "z",
                        "A=1 " * 5000 + "z", "bash -c 'git " * 1000 + "z"):
            code = (f"import sys; sys.path.insert(0, {os.path.dirname(support.HOOK_PY)!r}); import squeeze_hook; "
                    "squeeze_hook.NARROWING.search(sys.stdin.read())")
            self.assertLess(seconds(code, command), 3, command[:20])

    def test_wrapped_queries_are_still_recognised(self):
        for command in ("sudo env grep x f", "bash -c 'sudo grep x f'", "sudo bash -c \"cat f | head\"",
                        "docker exec app sh -c 'tail -5 f'", "git -C repo grep x", "ssh host tail f"):
            self.assertTrue(self.hook.NARROWING.search(command), command)
        for command in ("git log", "sudo make", "bash -c 'npm test'", "cat more.log"):
            self.assertFalse(self.hook.NARROWING.search(command), command)


class I49_LineLongerThanTheReadLimit(unittest.TestCase):
    def test_the_line_is_shown_in_part_and_the_hint_moves_on(self):
        path = doc_file("i49.txt", "word " * 20000 + "\nsecond line\n")
        view = ith("read", path, "L1-2", "--max-tokens", "1000")
        self.assertGreater(view.count("word"), 500)
        self.assertLess(len(view), 5000)
        self.assertIn("--max-tokens", view.split("\n")[-2])
        self.assertIn("L2-2", view)
        self.assertNotIn("L1-2", view.split("\n")[-2])

    def test_raising_the_limit_as_told_reads_the_whole_line(self):
        path = doc_file("i49b.txt", "word " * 20000)
        view = ith("read", path, "L1", "--max-tokens", "1000")
        need = view.split("--max-tokens ")[1].split()[0].rstrip(".]")
        self.assertEqual(ith("read", path, "L1", "--max-tokens", need).count("word"), 20000)


class I50_FindShowsTheMatch(unittest.TestCase):
    def test_a_match_far_into_a_long_paragraph_is_visible(self):
        path = doc_file("i50.md", "# A\n" + "filler " * 200 + "the needle sits here " + "filler " * 200)
        view = ith("find", path, "needle")
        shown = view.split("hits)")[-1]
        self.assertIn("needle", shown)
        self.assertLess(len(shown), 400)
        self.assertEqual(shown.count("…"), 2)

    def test_a_cut_line_says_it_was_cut(self):
        path = doc_file("i50b.md", "# A\nneedle " + "filler " * 200)
        self.assertIn("…", ith("find", path, "needle").split("hits)")[-1])


class I51_LongMessagesAreNotMerged(unittest.TestCase):
    def test_errors_and_warnings_that_differ_late_stay_distinct(self):
        for level in ("ERROR", "WARN"):
            prefix = f"{level} " + "very/long/prefix/" * 14
            view = view_of(FILL + [prefix + "alpha", "x", prefix + "beta"] + FILL)
            self.assertIn("alpha", view)
            self.assertIn("beta", view)


class I52_ErrorLateInALine(unittest.TestCase):
    def test_the_error_is_shown_when_it_lies_past_the_clip(self):
        view = view_of(FILL + ["2026-01-01 ctx " + "k=v " * 200 + "ERROR disk gone " + "k=v " * 200] + FILL)
        self.assertIn("ERROR disk gone", view)
        self.assertLess(max(map(len, view.split("\n")[1:])), 420)


class I53_Utf16(unittest.TestCase):
    def test_squeeze_reads_a_powershell_log_and_saves_a_searchable_copy(self):
        for encoding in ("utf-16", "utf-32"):
            path = doc_file("i53.log", "\r\n".join(FILL + ["ERROR sixteen"] + FILL).encode(encoding))
            r = support.run_py(support.SQUEEZE_PY, path)
            view = r.stdout.decode("utf-8")
            self.assertIn("ERROR sixteen", view)
            saved = view.split("Full original: ")[1].split(" ;")[0]
            self.assertIn("ERROR sixteen", support.read(saved))

    def test_ithildin_reads_utf16_documents(self):
        for name, text in (("i53.md", "# Café\nbody"), ("i53.html", "<h1>Café</h1>body"), ("i53.txt", "Café"),
                           ("i53.unknown", "Café")):
            self.assertIn("Café", ith("read", doc_file(name, text.encode("utf-16")), "L1"))


class I54_ErrorsOutsideLogs(unittest.TestCase):
    def test_unrecognised_text(self):
        import random
        rnd = random.Random(1)
        words = "alpha beta gamma delta eps zeta eta theta iota kappa".split()
        lines = [" ".join(rnd.choices(words, k=rnd.randint(5, 15))) for _ in range(5000)]
        lines[2500] = "ERROR hidden disk gone"
        view, info = squeeze.squeeze("\n".join(lines), original_path="/x")
        self.assertEqual(info["kind"], "text")
        self.assertIn("L2501 ERROR hidden disk gone", view)
        self.assertLessEqual(squeeze.est_tokens(view), squeeze.DEFAULT_BUDGET + 200)

    def test_strings_in_a_json_array(self):
        logs = [f"line {i} all is well" for i in range(1000)]
        logs[500] = "ERROR disk corrupt"
        view = view_of(json.dumps({"logs": logs}))
        self.assertIn("[500]", view)
        self.assertIn("ERROR disk corrupt", view)

    def test_container_logs_keep_the_error_in_a_text_field(self):
        recs = [{"log": f"INFO tick {i}", "stream": "stdout"} for i in range(1000)]
        recs[500]["log"] = "ERROR disk corrupt"
        view = view_of("\n".join(map(json.dumps, recs)))
        self.assertIn("ERROR disk corrupt", view)

    def test_a_rare_failure_is_not_crowded_out_by_a_common_one(self):
        recs = [{"level": "error", "msg": f"db timeout after {i} ms", "n": i} for i in range(1000)]
        recs[700]["msg"] = "disk corrupt"
        view = view_of("\n".join(map(json.dumps, recs)))
        self.assertIn("disk corrupt", view)
        self.assertIn("2 distinct", view)


class I55_SavingIsAtomic(unittest.TestCase):
    def test_processes_saving_the_same_output_all_get_a_summary(self):
        folder = support.tmp("i55", "x")
        data = "\n".join(FILL * 2)
        real_exists = os.path.exists
        path = squeeze._cache_path(data, "log", folder)
        os.makedirs(folder, exist_ok=True)
        support.write(path, data)
        # Another process created the file between this one's check and its write.
        with mock.patch.object(squeeze.os.path, "exists", lambda p: p != path and real_exists(p)), \
                mock.patch.object(squeeze.os.path, "isfile", lambda p: False):
            self.assertEqual(squeeze._store(data, path), path)
        self.assertEqual(support.read(path), data)

    def test_a_failed_write_leaves_no_partial_copy(self):
        folder = os.path.dirname(support.tmp("i55b", "x"))
        path = os.path.join(folder, "0" * 12 + ".log")

        class Full(Exception):
            pass
        with mock.patch.object(squeeze.os, "fdopen", side_effect=Full):
            self.assertRaises(Full, squeeze._store, "text", path)
        self.assertEqual(os.listdir(folder), [])

    @unittest.skipIf(os.name == "nt", "symlinks need a privilege on Windows")
    def test_a_symlink_planted_in_a_cache_does_not_reach_its_target(self):
        target = doc_file("i55-target", "precious")
        saved = os.path.join(os.path.dirname(support.tmp("i55c", "x")), "0" * 12 + ".log")
        os.symlink(target, saved)
        squeeze._store("text", saved)
        self.assertEqual(support.read(saved), "text")
        cache = os.path.dirname(support.tmp("i55d", "x"))
        path = doc_file("i55.md", "# A\ntext")
        with mock.patch.dict(os.environ, ITHILDIN_CACHE=cache):
            ithildin.load(path)
            entry = os.path.join(cache, os.listdir(cache)[0])
            os.remove(entry)
            os.symlink(target, entry)
            ithildin.load(path)
        self.assertEqual(support.read(target), "precious")
        self.assertEqual(os.listdir(cache), [os.path.basename(entry)])

    def test_threads_loading_one_document_leave_one_whole_entry(self):
        cache = os.path.dirname(support.tmp("i55e", "x"))
        path = doc_file("i55e.md", "# A\n" + "text\n" * 5000)
        with mock.patch.dict(os.environ, ITHILDIN_CACHE=cache):
            threads = [threading.Thread(target=ithildin.load, args=(path,)) for _ in range(6)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        names = os.listdir(cache)
        self.assertEqual(len(names), 1)
        json.loads(support.read(os.path.join(cache, names[0])))


class I56_LongUnbrokenLines(unittest.TestCase):
    def test_time_grows_in_line_with_length(self):
        for unit in ("A", "a.", "a+", "-", "1", " ", "=", "/a", "x-"):
            code = (f"import sys; sys.path.insert(0, {os.path.dirname(support.SQUEEZE_PY)!r}); import squeeze; "
                    "l = sys.stdin.read(); squeeze._severity(l); squeeze.template(l); squeeze._error_key(l)")
            self.assertLess(seconds(code, unit * (300000 // len(unit))), 3, repr(unit))

    def test_class_names_and_urls_still_match(self):
        self.assertEqual(squeeze._severity("java.lang.NullPointerException: x"), 2)
        self.assertEqual(squeeze._severity("KeyError: x"), 2)
        self.assertEqual(squeeze.template("get git+ssh://h/a?b=1 ok"), "get <url> ok")


class I57_XmlEntities(unittest.TestCase):
    def test_office_files_that_declare_entities_are_refused(self):
        dtd = '<!DOCTYPE x [<!ENTITY a "%s">]>' % ("A" * 100)
        for encoding in ("utf-8", "utf-16"):
            path = support.tmp("regressions2", "i57.docx")
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("word/document.xml", (dtd + f'<w:document xmlns:w="{support.W_NS}"><w:body><w:p><w:r><w:t>'
                                                 "&a;</w:t></w:r></w:p></w:body></w:document>").encode(encoding))
            message = ith("map", path)
            self.assertIn("entities", message)
            self.assertNotIn("ithildin map", message)


class I58_RepeatedSectionNumber(unittest.TestCase):
    def test_read_says_which_other_sections_share_the_number(self):
        path = doc_file("i58.md", "# Main\n## 1 Alpha\naa\n# Annex\n## 1 Beta\nbb\n")
        view = ith("read", path, "1")
        self.assertIn("aa", view)
        self.assertIn("S4 1 Beta", view)
        self.assertIn("bb", ith("read", path, "S4"))
        self.assertNotIn("other sections", ith("read", path, "S2"))


class I59_CodeFences(unittest.TestCase):
    def titles(self, text):
        return [h["title"] for h in ithildin.load(doc_file("i59.md", text)).headings]

    def test_a_fence_closes_only_on_its_own_kind_and_length(self):
        self.assertEqual(self.titles("# A\n````\n```\n# code\n```\n# code\n````\n# B\n"), ["A", "B"])
        self.assertEqual(self.titles("# A\n~~~\n```\n# code\n~~~\n# B\n"), ["A", "B"])
        self.assertEqual(self.titles("# A\n```\n~~~\n# code\n```\n# B\n"), ["A", "B"])

    def test_inline_code_on_its_own_line_does_not_open_a_fence(self):
        self.assertEqual(self.titles("# A\n```npm test```\n# B\n"), ["A", "B"])


class I60_HtmlText(unittest.TestCase):
    def test_preformatted_text_keeps_its_lines_and_indentation(self):
        path = doc_file("i60.html", "<h1>A</h1><pre><code>def f():\n    return <b>1</b>\n# note\n</code></pre><p>after  it</p>")
        doc = ithildin.load(path)
        self.assertEqual([t for _, t in doc.lines], ["A", "def f():", "    return 1", "# note", "after it"])
        self.assertEqual([h["title"] for h in doc.headings], ["A"])

    def test_a_paragraph_that_looks_like_markdown_is_text(self):
        doc = ithildin.load(doc_file("i60b.html", "<h2>2.1 Scope</h2><p># of units</p><p>```</p><h2>B</h2>"))
        self.assertEqual([(h["title"], h["level"], h["num"]) for h in doc.headings], [("2.1 Scope", 2, "2.1"), ("B", 2, "")])
        self.assertIn("# of units", [t for _, t in doc.lines])


class I61_CsvRowNumbers(unittest.TestCase):
    def test_a_row_is_numbered_by_the_line_it_starts_on(self):
        text = "id,note\n" + "".join(f'{i},"a\nb{i}"\n' for i in range(3000))
        view = view_of(text, "csv")
        self.assertIn("L2 0,", view)
        self.assertIn("L4 1,", view)
        self.assertIn("L6000 2999,", view)


class I62_HintFindsHiddenErrors(unittest.TestCase):
    LINES = ["FATAL x", "err: x", "critical x", "kernel panic x", "NullPointerException x", "Traceback x", "failed x",
             "failure x", "permission denied", "connection refused", "segfault", "Segmentation fault", "aborted", "killed",
             "OOM", "out of memory", "unhandled x", "uncaught x", "timed out", "timeout", '"GET /" 503 12', "HTTP/1.1 502 Bad",
             "E   assert x"]

    def grep(self, view, marker, lines):
        hint = next(l for l in view.split("\n") if marker in l)
        pattern = hint.split("-E '")[1].split("'")[0]
        r = subprocess.run(["grep", "-i", "-E", pattern], input="\n".join(lines).encode(), stdout=subprocess.PIPE)
        return r.stdout.decode().splitlines()

    @unittest.skipIf(os.name == "nt", "needs grep")
    def test_the_printed_grep_finds_every_kind_of_error_and_warning(self):
        for line in self.LINES:
            self.assertEqual(squeeze._severity(line), 2, line)
        names = [a + b for a in "abcdefghijkl" for b in "abcdefghijkl"]
        view = view_of(FILL + [f"FATAL {n} broke" for n in names] + FILL)
        self.assertEqual(self.grep(view, "more distinct error", self.LINES), self.LINES)
        warnings = ["WARN x", "deprecated x", "retrying x", '"GET /" 404 12', "UserWarning: x"]
        view = view_of(FILL + [f"WARN {n} odd" for n in names] + FILL)
        self.assertEqual(self.grep(view, "more distinct warning", warnings), warnings)


class I63_ConverterOutput(unittest.TestCase):
    def test_output_is_utf8_whatever_the_system_encoding(self):
        code = "import sys; sys.stdout.buffer.write('Caf\\u00e9 \\u2013'.encode('utf-8'))"
        real = subprocess.run

        def system_encoding(cmd, **kw):     # what subprocess does on a Windows machine when no encoding is given
            if kw.get("text") and not kw.get("encoding"):
                kw["encoding"] = "cp1252"
            return real(cmd, **kw)
        with mock.patch.object(ithildin.subprocess, "run", system_encoding):
            self.assertEqual(ithildin._run([sys.executable, "-c", code]).stdout, "Café –")

    def test_a_pandoc_that_hangs_gives_a_message(self):
        with mock.patch.object(ithildin.subprocess, "run", side_effect=subprocess.TimeoutExpired("pandoc", 180)):
            with self.assertRaises(SystemExit) as caught:
                ithildin.extract_with_pandoc("x.rst")
        self.assertIn("pandoc", str(caught.exception.code))


class I64_FailuresWithoutAnErrorWord(unittest.TestCase):
    """Test runners, linkers and shells report failures in words that were not on the error list."""

    FAILURES = ["--- FAIL: TestX (0.01s)", "FAIL src/a.test.js", "not ok 77 - x", "    not ok 3 - x", "  \u2715 handles x (3 ms)",
                " \u00d7 handles x", "\u2716 handles x", "\u2717 build", "undefined reference to `x'", "No space left on device",
                "pod OOMKilled", "exited with code 137", "exit status 1", "make: exit code: 2", "# fail 3",
                "Tests run: 40, Failures: 3, Errors: 0", "Tests run: 40, Failures: 0, Errors: 10, Skipped: 0",
                "x: 3 failed, 0 errors", "x: 5 errors, 0 failures", "errors: 4, failed: 0", "2 failed, no errors", "Failures: 3", "7 failures"]
    HEALTHY = ["0 failed", "Failures: 0, Errors: 0", "test_fail_over ... ok", "# fail 0", "\u2139 fail 0", "Failed: 0",
               "ok 77 - x", "\u2713 handles x", "exited with code 0", "exit status 0", "12 passed, 0 failed, 0 errors in 10 s",
               "not ok 5 - x # TODO later", "not ok 6 - x # SKIP no network", "using --fail-fast", "set fail-fast mode",
               "GET /api/fail 200", "3 passed, no failures", "it is not okay to rely on this", "=== FAILURES ==="]
    STEPS = "parse render fetch store merge split rank index cache queue route sign".split()

    def go_log(self, failing=None):
        """`go test -v`: the message comes before the result, among more line patterns than a summary lists."""
        out = []
        for i in range(400):
            a, b = self.STEPS[i % 12], self.STEPS[i * 7 // 5 % 12]
            out += [f"=== RUN   Test{a.title()}Case{i}", f"{a} step {b} done for {i}"]
            if i == failing:
                out += [f"    a_test.go:{i + 3}: total: got 23, want 24", f"--- FAIL: Test{a.title()}Case{i} (0.00s)"]
            else:
                out += [f"    a_test.go:{i + 3}: checked", f"--- PASS: Test{a.title()}Case{i} (0.00s)"]
        return out + (["PASS", "ok  \tdemo\t0.022s"] if failing is None else ["FAIL", "FAIL\tdemo\t0.022s", "FAIL"])

    def test_failures_are_errors(self):
        for line in self.FAILURES:
            with self.subTest(line=line):
                self.assertEqual(squeeze._severity(line), 2)

    def test_healthy_lines_are_not(self):
        for line in self.HEALTHY:
            with self.subTest(line=line):
                self.assertEqual(squeeze._severity(line), 0)

    def test_a_failing_go_test_is_shown_with_its_line_and_message(self):
        lines = self.go_log(failing=211)
        view = view_of(lines)
        at = next(k for k, line in enumerate(lines, 1) if line.startswith("--- FAIL"))
        self.assertIn(f"L{at} {lines[at - 1]}", view)
        self.assertIn(f"L{at - 1}     a_test.go:214: total: got 23, want 24", view)

    def test_a_passing_run_reports_no_errors_and_says_what_that_means(self):
        header = view_of(self.go_log()).split("\n")[0]
        self.assertIn("no lines matched the error words", header)
        self.assertNotIn("error lines", header)

    def test_the_message_after_a_result_line_stays_with_it(self):
        view = view_of(FILL + ["--- FAIL: TestX (0.01s)", "    x_test.go:12: got 3, want 4"] + FILL)
        self.assertIn("L1502     x_test.go:12: got 3, want 4", view)

    def test_passing_tests_listed_after_a_failure_are_not_part_of_it(self):
        view = view_of(FILL + ["  \u2715 adds tax"] + [f"    \u2713 case {i} works" for i in range(50)] + FILL)
        self.assertIn("L1501   \u2715 adds tax", view)
        self.assertNotIn("L1503 ", view)

    @unittest.skipIf(os.name == "nt", "needs grep")
    def test_the_printed_grep_finds_these_too(self):
        r = subprocess.run(["grep", "-i", "-E", squeeze.GREP_ERR], input="\n".join(self.FAILURES).encode(), stdout=subprocess.PIPE)
        self.assertEqual(r.stdout.decode().splitlines(), self.FAILURES)

    def test_a_long_line_of_marks_or_spaces_is_not_slow(self):
        code = ("import sys; sys.path.insert(0, %r); import squeeze; "
                "[squeeze._severity(x * 200000) for x in (' ', '1 ', 'exit ', 'not ok ', 'fail 0 ')]" % os.path.dirname(squeeze.__file__))
        self.assertLess(seconds(code), 5)


class I65_DifferentFailuresAreNotRepeats(unittest.TestCase):
    """Errors were grouped by a message with its numbers masked, so a new trace or status code was a "repeat"."""

    def trace(self, path, func="load", line=10):
        return ["ERROR [web] unhandled exception", "Traceback (most recent call last):",
                f'  File "/srv/{path}", line {line}, in {func}', "KeyError: 'id'"]

    def spread(self, blocks):
        return view_of([line for b in blocks for line in FILL[:40] + b])

    def test_a_different_stack_trace_is_shown_with_its_line(self):
        for odd in (self.trace("b.py", line=99), self.trace("a.py", "save")):
            with self.subTest(odd=odd[2]):
                view = self.spread([self.trace("a.py")] * 30 + [odd] + [self.trace("a.py")] * 17)
                self.assertIn(f"L{30 * 44 + 43} {odd[2]}", view)
                self.assertIn("repeats 47×", view)
                self.assertIn("(2 distinct)", view)

    def test_every_common_trace_format(self):
        for a, b in [("\tat com.x.Cart.load(Cart.java:10)", "\tat com.x.Cart.save(Cart.java:10)"),
                     ("    at load (/srv/a.js:1:2)", "    at load (/srv/b.js:1:2)"),
                     ("   at X.Load() in /srv/a.cs:line 3", "   at X.Save() in /srv/a.cs:line 3"),
                     ("\tfrom /srv/a.rb:3:in `load'", "\tfrom /srv/b.rb:3:in `load'")]:
            with self.subTest(b=b):
                view = self.spread([["ERROR boom", a]] * 9 + [["ERROR boom", b]] + [["ERROR boom", a]] * 9)
                self.assertIn(b, view)
                self.assertIn("repeats 18×", view)

    def test_a_different_status_or_exit_code_is_shown(self):
        for text in ("ERROR upstream returned %s", "ERROR upstream status=%s after 7 ms", 'ERROR {"statusCode": %s}',
                     "ERROR HTTP %s from api", 'x "GET /a HTTP/1.1" %s 12 error', "ERROR job exited with code %s",
                     "ERROR step failed, exit status %s"):
            with self.subTest(text=text):
                view = self.spread([[text % 503]] * 30 + [[text % 401]] + [[text % 503]] * 18)
                self.assertIn(text % 401, view)
                self.assertIn("repeats 48×", view)

    def test_repeats_that_differ_only_in_numbers_are_still_one_entry(self):
        for make in (lambda i: [f"ERROR order {88000 + i} failed after {i} ms"],
                     lambda i: [f"ERROR order {i} returned 503 in {i} ms"],
                     lambda i: [f"ERROR query returned {100 + i % 400} rows, then failed"],
                     lambda i: self.trace("a.py", line=i),
                     lambda i: [f"ERROR order {i} failed", f"\tat com.x.Cart$$Lambda${i}/0x{i:08x}.run(Unknown Source)",
                                f"\tat com.x.Cart.load(Cart.java:{i})"],
                     # the same recursive call, to a depth that varies
                     lambda i: ["ERROR too deep"] + [f"    at walk (/srv/a.js:{i}:2)"] * (1 + i % 9)):
            blocks = [make(i) for i in range(1, 1001)]
            with self.subTest(block=blocks[0]):
                view = view_of([line for b in blocks for line in b + ["INFO tick"]])
                self.assertIn("(1 distinct)", view)
                self.assertIn("repeats 1000×", view)

    def test_an_error_already_shown_as_a_block_is_not_listed_again_from_inside_another(self):
        inner = ["ERROR lost", "    at load (/srv/a.js:1:2)"]
        view = self.spread([inner, ["ERROR outer", "  x"], ["ERROR outer", "  ERROR lost"], *[["INFO x"]] * 20])
        self.assertIn("(2 distinct)", view)


class I66_NestedJsonFailures(unittest.TestCase):
    """Failures were looked for two levels into an array's items, never inside lists or in objects keyed by name."""

    def pods(self, reason=None, where="waiting"):
        items = [{"kind": "Pod", "metadata": {"namespace": "prod", "labels": {"app": "web"}, "name": f"web-{i}"},
                  "status": {"phase": "Running", "containerStatuses": [
                      {"name": "app", "restartCount": 0, "ready": True, "state": {"running": {"startedAt": "x"}}}]}}
                 for i in range(300)]
        if reason:
            items[211]["metadata"]["name"] = "billing-7f9"
            items[211]["status"]["containerStatuses"][0].update(restartCount=48, state={where: {"reason": reason}})
        return {"kind": "List", "items": items}

    def runs(self, bad=()):
        return [{"id": f"run{i}", "steps": [{"name": n, "status": bad[i] if n == "test" and i in bad else "ok"}
                                            for n in ("build", "test", "deploy")]} for i in range(400)]

    def services(self, failed=()):
        return {f"svc-{i}": {"status": "failed" if i in failed else "ok", "port": i} for i in range(10000)}

    def view(self, obj, **kw):
        return view_of(json.dumps(obj), "json", **kw)

    def test_a_crash_looping_pod_is_shown_with_its_name_and_path(self):
        path = ".items[211].status.containerStatuses[0].state"
        for reason in ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError"):
            self.assertIn(f'[211] metadata.name="billing-7f9"; {path}.waiting.reason="{reason}" (name="app")',
                          self.view(self.pods(reason)))
        for reason in ("OOMKilled", "Error"):
            self.assertIn(f'{path}.terminated.reason="{reason}"', self.view(self.pods(reason, "terminated")))

    def test_a_failed_step_is_shown_with_its_path(self):
        view = self.view(self.runs({123: "failed"}))
        self.assertIn("items that look like errors or failures: 1 (indexes 123)", view)
        self.assertIn('[123] id="run123"; .[123].steps[1].status="failed" (name="test")', view)

    def test_a_failure_in_an_object_keyed_by_name_is_shown(self):
        view = self.view(self.services({7123}))
        self.assertIn('values that look like errors or failures: 1 (keys "svc-7123")', view)
        self.assertIn('["svc-7123"] status="failed"', view)
        # the same with the failure one list further in, and with plain values
        obj = self.services()
        obj["svc-7123"]["checks"] = [{"ok": True}, {"error": "disk full"}]
        self.assertIn('.["svc-7123"].checks[1].error="disk full"', self.view(obj))
        self.assertIn('error="boom"', self.view({**{f"k{i}": "v" * 9 for i in range(2000)}, "error": "boom", "a": 1, "b": 2, "c": 3, "d": 4}))

    def test_healthy_versions_report_no_failures(self):
        healthy = [self.pods(), self.pods("ContainerCreating"), self.pods("Completed", "terminated"), self.runs(), self.services()]
        for obj in healthy:
            self.assertNotIn("look like errors", self.view(obj))

    def test_a_record_with_a_level_is_taken_at_its_word_about_nested_text_too(self):
        recs = [{"level": "info", "id": i, "parts": [{"message": "error budget is fine" if i else "ok"}]} for i in range(900)]
        self.assertNotIn("look like errors", self.view(recs))

    def test_one_of_each_nested_failure_comes_first(self):
        bad = {**dict.fromkeys(range(300), "failed"), 350: "timed out"}
        self.assertIn('.[350].steps[1].status="timed out"', self.view(self.runs(bad)))

    def test_a_failure_below_the_depth_shown_is_still_reported(self):
        obj = {"a": {"b": {"c": {"d": {"e": {"f": {"g h": {"state": "failed"}}}}}}}, "pad": ["x" * 90] * 200}
        self.assertIn('["g h"] state="failed"', self.view(obj))
        self.assertIn('.a.b.c.d.e.f["g h"].state="failed"', self.view(obj, budget=30))

    def test_deep_nesting_is_not_slow_or_fatal(self):
        code = ("import sys; sys.path.insert(0, %r); import squeeze; "
                "squeeze.squeeze('[' * 5000 + '1' + ']' * 5000 + ' ' * 9000); "
                "squeeze.squeeze('{\"a\":[' * 400 + '1' + ']}' * 400 + ' ' * 9000)" % os.path.dirname(squeeze.__file__))
        self.assertLess(seconds(code), 5)


class I67_IthildinSaysWhatItDidNotRead(unittest.TestCase):
    """Content was left out without a word, so "0 hits" read as "not in the document"."""

    W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"'

    def office(self, name, extra, heading=True):
        """A small Word file or two-slide deck with `extra` parts added."""
        path = support.tmp("regressions2", name)
        if name.endswith(".docx"):
            style = '<w:pPr><w:outlineLvl w:val="0"/></w:pPr>' if heading else ""
            support.make_docx(path, f"<w:p>{style}<w:r><w:t>Scope</w:t></w:r></w:p><w:p><w:r><w:t>Body text.</w:t></w:r></w:p>")
        else:
            support.make_pptx(path, [("Slide 1", ["Body text."], None), ("Slide 2", [], None)])
        with zipfile.ZipFile(path, "a") as z:
            for part, xml in extra.items():
                z.writestr(part, xml)
        return path

    def para(self, root, *texts):
        return f"<w:{root} {self.W}>" + "".join(f"<w:p><w:r><w:t>{t}</w:t></w:r></w:p>" for t in texts) + f"</w:{root}>"

    def assertSaid(self, path, *texts):
        """The map, and a search that finds nothing, both name each text; a search that finds something does not."""
        for out in (ith("map", path), ith("find", path, "zzz")):
            for text in texts:
                self.assertIn(text, next((l for l in out.split("\n") if l.startswith("NOTE: ")), ""), out)

    def test_word_headers_and_footers_are_read_once_under_their_own_heading(self):
        parts = {"word/header1.xml": self.para("hdr", "Limit 5 bar", "Rev C"), "word/header2.xml": self.para("hdr", "Limit 5 bar"),
                 "word/footer1.xml": self.para("ftr", "Confidential", ""), "word/footer2.xml": self.para("ftr", "3")}
        path = self.office("hdr.docx", parts)
        doc = ithildin.load(path)
        self.assertEqual([t for _, t in doc.lines], ["Scope", "Body text.", "Headers and footers", "Limit 5 bar", "Rev C", "Confidential"])
        self.assertEqual(doc.headings[-1]["title"], "Headers and footers")
        self.assertIn("1 hits in 1 sections (S2)", ith("find", path, "limit 5 bar"))
        self.assertEqual(ithildin.load(self.office("hdr2.docx", parts, heading=False)).headings, [])

    def test_unread_word_parts_are_named(self):
        path = self.office("cmt.docx", {"word/comments.xml": self.para("comments", "").replace("<w:p>", '<w:comment w:id="1"><w:p>')
                                        .replace("</w:p>", "</w:p></w:comment>").replace("<w:t></w:t>", "<w:t>Do not ship</w:t>"),
                                        "word/charts/chart1.xml": "<c/>", "word/diagrams/data1.xml": "<d/>"})
        self.assertSaid(path, "comments", "chart labels", "SmartArt")
        self.assertNotIn("NOTE", ith("find", path, "body"))
        # Word writes the part even when there are no comments; a header that cannot be read is named, not fatal
        self.assertNotIn("NOTE", ith("map", self.office("cmt0.docx", {"word/comments.xml": self.para("comments")})))
        self.assertSaid(self.office("hdr3.docx", {"word/header1.xml": "<broken"}), "headers and footers")

    def test_unread_slide_parts_are_named_with_their_slides(self):
        def notes(text):
            return (f'<p:notes {self.A}><p:sp><p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{text}</a:t>'
                    '</a:r></a:p></p:txBody></p:sp><p:sp><p:nvSpPr><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr><p:txBody><a:p>'
                    '<a:fld><a:t>2</a:t></a:fld></a:p></p:txBody></p:sp></p:notes>')

        def rels(*targets):
            return "<Relationships>" + "".join(f'<Relationship Id="r{i}" Target="{t}"/>' for i, t in enumerate(targets)) + "</Relationships>"
        path = self.office("unread.pptx", {
            "ppt/notesSlides/notesSlide1.xml": notes(""), "ppt/notesSlides/notesSlide2.xml": notes("Say this"),
            "ppt/charts/chart1.xml": "<c/>", "ppt/charts/style1.xml": "<c/>", "ppt/diagrams/data1.xml": "<d/>",
            "ppt/slides/_rels/slide1.xml.rels": rels("../notesSlides/notesSlide1.xml", "../charts/chart1.xml"),
            "ppt/slides/_rels/slide2.xml.rels": rels("../notesSlides/notesSlide2.xml", "/ppt/charts/chart1.xml")})
        self.assertSaid(path, "speaker notes (slide 2)", "chart labels (slides 1-2)", "SmartArt text")
        self.assertNotIn("NOTE", ith("map", self.office("plain.pptx", {"ppt/notesSlides/notesSlide1.xml": notes("")})))

    def pdf(self, pages):
        result = mock.Mock(returncode=0, stdout="".join("\n".join(p) + "\n\f" for p in pages))
        with mock.patch.object(ithildin.shutil, "which", return_value="/usr/bin/pdftotext"), \
                mock.patch.object(ithildin, "_run", return_value=result), mock.patch.dict(sys.modules, {"pypdf": None}):
            doc = ithildin.extract_pdf("/x.pdf")
        ithildin.finish(doc)
        return doc

    def body(self, i):
        return [f"Topic {'abcdefghijklmnopqrstuvwxyz'[i]} is about part {'zyxwvutsrqponmlkjihgfedcba'[i]} and how to look after it.",
                f"Replace {'abcdefghijklmnopqrstuvwxyz'[i]} each year, before the next shift begins, and log it."]

    def test_pages_without_text_are_listed(self):
        for footer in ([], ["Page 7"]):         # a scanned page often has a printed page number added
            doc = self.pdf([(self.body(i) if i not in (3, 14, 15, 16) else []) + footer for i in range(20)])
            for out in (ithildin.render_map(doc, 2500), ithildin.render_find(doc, ["zzz"], False, 20, 0)):
                self.assertIn("NOTE: No text found on pages 4, 15-17", out)
        self.assertEqual(self.pdf([self.body(i) for i in range(6)]).notes, [])

    def test_removed_running_lines_are_quoted_once(self):
        doc = self.pdf([["Do not run above 5 bar", *self.body(i), f"Page {i + 1}"] for i in range(8)])
        for out in (ithildin.render_map(doc, 2500), ithildin.render_find(doc, ["run above 5 bar"], False, 20, 0)):
            self.assertEqual(out.count("Do not run above 5 bar"), 1, out)
            self.assertNotIn('"Page 1"', out)
        # page numbers alone are not worth a note
        self.assertEqual(self.pdf([[*self.body(i), f"Page {i + 1} of 8"] for i in range(8)]).notes, [])

    def test_straight_and_curly_quotes_match_each_other(self):
        path = doc_file("quotes.md", "# A\n\nThe Landlord\u2019s Consent is needed.\n\nSold \u201cas is\u201d here.\n\nThe tenant's \"own\" risk.\n")
        for pattern in ("Landlord's Consent", "landlord\u2019s", '"as is"', "\u201cas is\u201d", "tenant\u2019s \u201cown\u201d"):
            self.assertIn(f"{pattern!r}: 1 hits", ith("find", path, pattern))
        self.assertIn("1 hits", ith("find", path, "--regex", "landlord'?s"))
        self.assertIn("The Landlord\u2019s Consent is needed.", ith("find", path, "Landlord's"))     # shown as written
        long = doc_file("quotes2.md", "x " * 400 + "the Landlord\u2019s Consent " + "y " * 400)
        self.assertIn("Landlord\u2019s Consent", ith("find", long, "Landlord's Consent"))


def stdlib(module):
    return support.read(os.path.join(sysconfig.get_paths()["stdlib"], module + ".py"))


class I69_SourceCodeIsNotALog(unittest.TestCase):
    MODULES = ("dataclasses", "ipaddress", "pickletools")

    def hook(self, command, stdout):
        event = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": command},
                 "tool_response": {"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False}}
        r = support.run_py(support.HOOK_PY, data=json.dumps(event))
        self.assertEqual(r.stderr.decode(), "")
        return r.stdout.decode()

    def test_standard_library_modules_pass_through_by_pipe_and_hook(self):
        for module in self.MODULES:
            text = stdlib(module)
            view, info = squeeze.squeeze(text, original_path="x")
            self.assertIsNone(view, (module, info))
            for command in (f"cat {module}.py", f"git show HEAD:{module}.py"):
                self.assertEqual(self.hook(command, text), "", command)

    def test_the_file_name_in_a_plain_cat_decides(self):
        # Nothing in this text says it is code: only the name does.
        yaml = "".join(f"- name: step-{i}\n  image: base\n  replicas: {i % 5}\n" for i in range(600))
        self.assertEqual(squeeze.detect(yaml), "log")
        for command in ("cat deploy.yaml", "cat -n 'my dir/deploy.yaml'", " cat a.yaml b.yml ", "cat -- /etc/x.yaml"):
            self.assertEqual(self.hook(command, yaml), "", command)
        for command in ("cat deploy.yaml; ./run", "cat a.yaml | ./run b.yaml", "cat a.yaml\n./run.sh", "./run a.yaml",
                        "cat deploy", "cat a.yaml app.log", "cat 'a.yaml", "cat"):
            self.assertIn("lembas squeeze: log", self.hook(command, yaml), command)

    def test_a_data_file_is_still_recognised_by_its_content(self):
        lines = "".join(json.dumps({"id": i, "state": "ok"}) + "\n" for i in range(1000))
        self.assertIn("lembas squeeze: jsonl", self.hook("cat events.json", lines))

    def test_output_that_quotes_code_is_still_a_log(self):
        gcc = "".join(f"w.c:{i}:7: warning: unused variable 'x{i}' [-Wunused-variable]\n   {i} |   int x{i};\n"
                      f"      |       ^~\n" for i in range(200))
        pytest = "".join(f"    def test_case_{i}():\n        result = total(items)\n>       assert result == {i}\n"
                         f"E       assert 3 == {i}\n\ntest_many.py:{i}: AssertionError\n" for i in range(200))
        deep = "".join("Traceback (most recent call last):\n" + "".join(
            f'  File "/srv/app/layer{j}.py", line {i + j}, in call\n    return self.next(request)\n' for j in range(20))
            + f"KeyError: {i}\n" for i in range(30))
        rust = "".join(f"warning: unused import\n  --> src/lib{i}.rs:{i}:5\n   |\n{i} | use std::fmt;\n   |     ^^^\n\n"
                       for i in range(200))
        for name, text in (("gcc", gcc), ("pytest", pytest), ("deep traceback", deep), ("rustc", rust)):
            self.assertEqual(squeeze.detect(text), "log", name)

    def test_c_headers_are_code(self):
        header = "#ifndef KEYS_H\n#define KEYS_H\n" + "".join(f"#define KEY_{i} {i}\n" for i in range(900)) + "#endif\n"
        self.assertEqual(squeeze.detect(header), "code")


class WordNotes(unittest.TestCase):
    def docx(self, heading=True):
        def note(tag, i, text, kind=""):
            return f'<w:{tag} w:id="{i}"{kind}>{support.w_p(text)}</w:{tag}>'

        def ref(tag, i):
            return f'<w:p><w:r><w:t>Open daily</w:t><w:{tag}Reference w:id="{i}"/><w:t>.</w:t></w:r></w:p>'
        path = support.tmp("regressions2", "notes.docx")
        body = (support.w_p("Hours", outline=0) if heading else "") + ref("footnote", 7) + ref("footnote", 3) + ref("endnote", 2)
        support.make_docx(path, body)
        with zipfile.ZipFile(path, "a") as z:
            for tag, notes in (("footnote", note("footnote", 0, "rule", ' w:type="separator"') + note("footnote", 3, "except holidays")
                                + note("footnote", 7, "except on Sundays")), ("endnote", note("endnote", 2, "see annex"))):
                z.writestr(f"word/{tag}s.xml", f'<w:{tag}s xmlns:w="{support.W_NS}">{notes}</w:{tag}s>')
        return path

    def test_notes_are_numbered_as_word_shows_them_and_can_be_found(self):
        lines = [t for _, t in ithildin.load(self.docx()).lines]
        self.assertEqual(lines, ["Hours", "Open daily. [^1]", "Open daily. [^2]", "Open daily. [^e1]", "Footnotes",
                                 "[^1]: except on Sundays", "[^2]: except holidays", "Endnotes", "[^e1]: see annex"])
        self.assertIn("1 hits", ith("find", self.docx(), "Sundays"))

    def test_notes_do_not_invent_an_outline(self):
        self.assertEqual(ithildin.load(self.docx(heading=False)).headings, [])


class UnderlinedHeadings(unittest.TestCase):
    def test_setext_headings_are_part_of_the_outline(self):
        doc = ithildin.load(doc_file("setext.md", "Title\n=====\ntext\n\n1.2 Part\n--------\nmore\n"))
        self.assertEqual([(h["title"], h["level"], h["num"]) for h in doc.headings], [("Title", 1, ""), ("1.2 Part", 2, "1.2")])
        self.assertEqual(doc.headings[0]["gist"], "text")
        self.assertEqual([t for _, t in doc.lines], ["Title", "=====", "text", "1.2 Part", "--------", "more"])

    def test_rules_front_matter_lists_and_code_are_not_headings(self):
        for text in ("---\ntitle: x\n---\nbody\n", "- item\n---\n", "para one\npara two\n---\n", "text\n\n---\n",
                     "```\ncode\n----\n```\n", "| a |\n---\n", "> quote\n---\n", "text\n--\n"):
            self.assertEqual(ithildin.extract_markdown(doc_file("s2.md", text)).headings, [], text)


class ReviewFollowUps(unittest.TestCase):
    """Problems an independent review found in the first version of the fixes above."""

    def test_a_progress_bar_with_a_failure_count_ends_on_its_final_state(self):
        bar = "\r".join(f"[{i}/200] running, 2 failed" for i in range(1, 201)) + "\rDone: 200 run, 198 passed"
        view = view_of(FILL + [bar] + FILL)
        self.assertIn("Done: 200 run", view)
        self.assertEqual(view.count("running, 2 failed"), 1)
        self.assertLess(len(squeeze.clean(bar + "\nnext")), 100)

    def test_every_error_overwritten_on_one_line_is_shown_or_counted(self):
        line = "\r".join(f"ERROR {name} " + name * 30 for name in ("alpha", "beta", "gamma", "delta")) + "\rok, 0 failed"
        view = view_of(FILL + [line] + FILL)
        for name in ("alpha", "beta", "gamma", "delta", "ok, 0 failed"):
            self.assertIn(name, view)
        letters = "abcdefghijklmnopqrst"
        view = view_of(FILL + ["\r".join(f"ERROR {a} {'x' * 300}" for a in letters) + "\rok"] + FILL)
        self.assertIn("more errors on this line", view)

    def test_the_cause_in_the_middle_of_a_long_trace_is_shown(self):
        trace = (["ERROR Servlet failed", "javax.servlet.ServletException: wrapper"]
                 + [f"    at org.app.Filter{i}.run(Filter.java:{i})" for i in range(18)]
                 + ["Caused by: java.sql.SQLException: password expired"]
                 + [f"    at org.db.Pool{i}.get(Pool.java:{i})" for i in range(22)])
        for budget in (1500, 300):
            self.assertIn("password expired", view_of(FILL + trace + FILL, budget=budget))
        other = [l.replace("password expired", "disk full") for l in trace]
        view = view_of(FILL + trace + FILL + other + FILL)
        self.assertIn("password expired", view)
        self.assertIn("disk full", view)

    def test_a_stack_frame_named_after_an_exception_is_not_an_error_of_its_own(self):
        def block(frame):
            return ["ERROR job failed", "java.lang.IllegalStateException: x", f"    at org.app.{frame}Exception.<init>(E.java:1)"]
        self.assertIn("(1 distinct)", view_of(FILL + block("Foo") + FILL + block("Foo") + FILL))
        # Two traces are two errors (I-65), not three or four.
        self.assertIn("(2 distinct)", view_of(FILL + block("Foo") + FILL + block("Bar") + FILL))
        # In the part of a long trace that is left out, only errors are picked out, not such frames.
        names = [a + b for a in "ABCDEFG" for b in "abcdefg"]
        view = view_of(FILL + block("Foo") + [f"    at org.app.{x}Exception.<init>(E.java:1)" for x in names] + FILL)
        self.assertIn("trace lines omitted]", view)
        self.assertNotIn("DdException", view)

    def test_errors_in_unparsed_lines_and_in_records_with_a_status(self):
        recs = [json.dumps({"log": f"INFO tick {i}", "stream": "stdout", "status": "running"}) for i in range(1000)]
        self.assertIn("disk corrupt", view_of(recs[:500] + ["ERROR: disk corrupt, aborting"] + recs[500:], "jsonl"))
        bad = json.dumps({"log": "ERROR disk corrupt", "stream": "stdout", "status": "running"})
        self.assertIn("disk corrupt", view_of(recs[:500] + [bad] + recs[500:]))
        info = [json.dumps({"level": "info", "msg": f"error budget is {i}"}) for i in range(1000)]
        self.assertNotIn("look like errors", view_of(info))

    def test_note_marks_do_not_break_up_the_text_they_belong_to(self):
        path = support.tmp("regressions2", "marks.docx")

        def split(before, after):
            return (f'<w:p><w:r><w:t xml:space="preserve">{before}</w:t><w:footnoteReference w:id="1"/>'
                    f'<w:t xml:space="preserve">{after}</w:t></w:r></w:p>')
        support.make_docx(path, split("within 30 days", " of receipt") + "<w:tbl><w:tr><w:tc>" + split("100", " USD")
                          + "</w:tc><w:tc>" + support.w_p("one") + support.w_p("two") + "</w:tc></w:tr></w:tbl>")
        with zipfile.ZipFile(path, "a") as z:
            z.writestr("word/footnotes.xml", f'<w:footnotes xmlns:w="{support.W_NS}"><w:footnote w:id="1">'
                       + support.w_p("Business days.") + support.w_p("Second.") + "</w:footnote></w:footnotes>")
        self.assertEqual([t for _, t in ithildin.load(path).lines],
                         ["within 30 days of receipt [^1]", "| 100 USD [^1] | one two |", "Footnotes", "[^1]: Business days. Second."])

    def test_text_files_and_indented_code_keep_their_underlines(self):
        text = "REPORT\n======\n\nName  Qty\n---------\nfoo 1\n"
        self.assertEqual([t for _, t in ithildin.load(doc_file("u.txt", text)).lines],
                         ["REPORT", "======", "Name Qty", "---------", "foo 1"])
        self.assertEqual(ithildin.load(doc_file("u.md", "Intro\n\n    code here\n---\nafter\n")).headings, [])

    def test_a_long_script_does_not_slow_the_hook(self):
        code = (f"import sys; sys.path.insert(0, {os.path.dirname(support.HOOK_PY)!r}); import squeeze_hook; "
                "squeeze_hook.NARROWING.search(sys.stdin.read())")
        for line in ("git add x\n", "A=1\n", "sudo make y \\\n"):
            self.assertLess(seconds(code, line * 8000), 3, line)

    def test_a_cache_that_cannot_be_written_does_not_stop_the_answer(self):
        cache = os.path.dirname(support.tmp("full", "x"))
        with mock.patch.dict(os.environ, ITHILDIN_CACHE=cache), \
                mock.patch.object(ithildin.os, "replace", side_effect=OSError("disk full")):
            self.assertEqual(len(ithildin.load(doc_file("full.md", "# A\ntext\n")).headings), 1)
        self.assertEqual(os.listdir(cache), [])


if __name__ == "__main__":
    unittest.main()
