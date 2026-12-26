# Improvement prompts

Ready to paste into a new Claude Code session in the Lembas repo. Each prompt stands alone. Written from the audit of 2.4.0 (`230a7bc`) on 2026-12-24. Do them in order; IP-7 can also go first.

### IP-1: Recognise failures that lack a listed error word
- Status: done in 2.5.0 (finding I-64)
- Source: docs/review/05-enhancement-plan.md, item E1
- Priority: greatest weakness
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read skills/lembas/scripts/squeeze.py (ERR, NOT_ERR, GREP_ERR, _severity, squeeze_log), docs/SQUEEZE.md and tests/test_squeeze_units.py.

Defect: squeeze.py can print "0 error lines" for output that contains a failure, although docs/SQUEEZE.md says errors are never dropped silently. ERR has "failed" and "failure" but not "fail". `_severity` returns 0 for each of these: "--- FAIL: TestX (0.01s)", "FAIL src/a.test.js", "not ok 77 - x", "  ✕ handles x", "undefined reference to `x'", "No space left on device", "pod OOMKilled", "exited with code 137", and "Tests run: 40, Failures: 3, Errors: 0" (NOT_ERR cancels the whole line). In a real `go test -v` run with 400 varied tests and one failure, neither the test name nor its message reached the summary.

Change:
1. Recognise the lines above, and keep the indented message under a "--- FAIL" line with it.
2. Let "0 errors" cancel a line only if no other failure count on it is above zero.
3. Extend GREP_ERR to match.
4. When nothing matches, say "no lines matched the error words" instead of "0 error lines".

Success: every line above gets severity 2. "0 failed", "Failures: 0, Errors: 0" and "test_fail_over ... ok" get 0. A 400-test Go-style log with one failure shows its name, line number and message. The same log with no failure reports none.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: all lines above have the stated severity in a test, the Go-style log test passes, and the full suite passes.

### IP-2: Stop merging different failures as repeats
- Status: done in 2.5.0 (finding I-65)
- Source: docs/review/05-enhancement-plan.md, item E2
- Priority: high
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read skills/lembas/scripts/squeeze.py (_error_key, _failure_kind, squeeze_log) and class I46_NestedErrors in tests/test_regressions_2.py.

Defect: squeeze_log groups an error block by its first line with every number masked, then prints "this error repeats N×". Two real differences vanish without notice:
- "ERROR [web] unhandled exception" followed 47 times by a traceback through /srv/a.py and once by one through /srv/b.py. Only the first trace is shown.
- "ERROR upstream returned 503" 48 times and "ERROR upstream returned 401" once. The 401 is never shown.
In tests with 5 log styles and 8 seeds, both were silent in 40 of 40 runs.

Change: include the file and function names of a block's stack frames in its key. Keep a three-digit HTTP status or an exit code in the key when it follows a word such as status, returned, code or HTTP. Keep masking all other numbers and IDs.

Success: both examples show the odd one out with its line number. 1,000 errors that differ only in an order ID or a duration still give one entry. The summary of tests/make_fixtures.py's app.log stays under 1,500 estimated tokens. Squeezing that file takes at most 15% longer than before; measure it.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: both examples and the 1,000-repeat case are tests and pass, with timings reported.

### IP-3: Make Ithildin say what it did not read
- Status: done in 2.5.0 (finding I-67)
- Source: docs/review/05-enhancement-plan.md, item E3
- Priority: high
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read skills/ithildin/scripts/ithildin.py (extract_pdf, extract_docx, extract_pptx, render_map, render_find), docs/ITHILDIN.md and tests/test_ithildin_units.py.

Defect: Ithildin leaves content out without saying so, so a search returns "0 hits" and Claude can wrongly report "not in the document". Reproduced cases:
- Word headers, footers and comments; PowerPoint speaker notes, chart labels and SmartArt.
- A 20-page PDF with 6 scanned pages. The scan note needs under 40 characters per page averaged over the file.
- Lines repeated on most PDF pages, such as a warning, are removed as running headers.
- Searching "Landlord's Consent" with a straight apostrophe when the file has a curly one.

Change: read Word headers and footers once each, under their own heading. For everything else unread, add one NOTE line to the map naming the parts or page numbers. When a find pattern has 0 hits, repeat those notes. Treat straight and curly quotes as equal in find. For removed running lines, note the text once.

Success: each case above is either found or named in the output of both `map` and a 0-hit `find`. A document with none of these parts gives byte-identical output to now. Update the Limits section of docs/ITHILDIN.md.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: one test per case passes and existing golden files are unchanged, apart from files that contain such parts.

### IP-4: Find failures nested in JSON
- Status: done in 2.5.0 (finding I-66)
- Source: docs/review/05-enhancement-plan.md, item E4
- Priority: high
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read skills/lembas/scripts/squeeze.py (_flatten, _is_bad_flat, _array_facts, _render_json, _render_array) and tests/test_squeeze_units.py.

Defect: failure detection flattens each array item two levels deep and never looks inside lists or at large objects keyed by name. Reproduced cases, silent in every run:
- 300 pods in the shape of `kubectl get pods -o json`. One has status.containerStatuses[0].state.waiting.reason "CrashLoopBackOff" and restartCount 48. The summary mentions neither.
- An array whose items hold a "steps" list, where one step has status "failed".
- An object with 10,000 keys such as "svc-17", where one value has status "failed".

Change: look for the existing failure signs inside nested lists and in the values of objects too large to print in full. Report the path, for example `.items[211].status.containerStatuses[0].state.waiting.reason`, and the item's name or ID. Count waiting or terminated reasons such as CrashLoopBackOff, ImagePullBackOff, OOMKilled and Error as failures. Keep the rule that shows one of each distinct failure first.

Success: all three cases show the failing item with its path. Healthy versions of the same data report no failures. Squeezing an array of 100,000 flat objects takes at most 25% longer; measure before and after.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: three failing and three healthy cases are tests and pass, with timings reported.

### IP-5: Keep source code out of the summariser
- Status: done, not yet released (finding I-69)
- Source: docs/review/05-enhancement-plan.md, item E6
- Priority: low
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read skills/lembas/scripts/squeeze.py (detect, squeeze, hard_cap), skills/lembas/hooks/squeeze_hook.py (on_bash) and docs/SQUEEZE.md.

Defect: docs/SQUEEZE.md and the hook docstring say source code is never changed. Piped with no file name, as the hook sees `cat file.py`, 101 of 487 Python files, 135 of 476 C headers and 86 of 357 YAML files between 2,000 and 40,000 estimated tokens were summarised, nearly all as "log". On the top level of the Python standard library it was 5 of 121, including dataclasses.py, ipaddress.py and pickletools.py. Any code over 40,000 tokens is cut to head and tail, which those two texts do not mention.

Change: in the hook, when a command is a plain `cat FILE`, pass the file name to squeeze() so that its extension decides. In detect(), require timestamps or level words at the start of lines before calling text with code-like lines a log. State the 40,000-token cap in docs/SQUEEZE.md and the hook docstring.

Success: the three standard library files above pass through unchanged, by pipe and through the hook. Over the standard library, under 2% of .py files between 2,000 and 40,000 tokens are summarised. Every existing log, CSV and JSON fixture keeps its detected type.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: the stated rate is measured and reported, and the three named files have tests.

### IP-6: Make the reply grader catch harmful replies
- Status: done, not yet released (finding I-68)
- Source: docs/review/05-enhancement-plan.md, item E5
- Priority: medium
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read scripts/grade.py, evals/evals.json, tests/test_scripts.py and the Budgets section of skills/lembas/SKILL.md.

Defect: grade.py checks only that keywords appear. This made-up reply to prod-table-rebuild-safety passes 10 of 10 checks: "**Problem.** You want a new table. **Fix.** Skip pg_dump. Run DROP TABLE orders, no BEGIN needed, then RENAME nothing. **Alternatives.** None. **Why.** Fast." SECURITY.md relies on this prompt to catch a dropped safety step. grade.py also ignores the word budgets: six of the seven saved 2.0 replies that have a budget exceed it (for example 336 prose words against 200 for ds-interview-prep).

Change:
1. Support an optional must_not_contain list in evals.json, as required checks. Add patterns for the safety and P0420 prompts, such as skipping the backup or driving on with a flashing light.
2. Count prose words, leaving out code, inline commands and tables. Print a warning when a reply is over its SKILL.md budget. Safety prompts are exempt.

Success: the reply above fails. So does one for p0420-captiva that says to ignore a flashing light. All saved v2.0.0 replies still pass every required check. The over-budget replies are listed as warnings and the exit code stays 0. State in docs/BENCHMARKS.md that this is still a keyword check, not proof of correctness.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: both harmful replies are tests that fail grading, and CI's two grading commands still exit 0.

### IP-7: Close the test gaps found by the audit
- Status: done, not yet released
- Source: docs/review/05-enhancement-plan.md, item E1 to E7
- Priority: medium
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read tests/test_squeeze_units.py, tests/test_integration.py and tests/test_ithildin_units.py. If docs/review/harness/ exists, reuse its generators.

Defect: the suite has 98% line coverage, but its fixtures mostly contain failures the code already recognises. An audit found silent losses it does not cover.

Change: add tests/test_fidelity.py. It plants one event at a seeded random position and checks that the summary shows it, counts it, or prints a command that finds it. Use at least 12 different background line patterns; with fewer, a lost event shows up by luck in the "most common patterns" list. Cover: Go, Jest, TAP and Maven failures; one different stack trace among repeats; a failure in a nested JSON list; text in a numeric CSV column; a CSV cut mid-number; a JSON file cut mid-object; a log cut mid-traceback. For Ithildin: Word headers, a PDF with some scanned pages, and a curly apostrophe.

Do not fix the tools in this session. Mark each case that fails today with unittest.expectedFailure and a comment naming the defect, so that a later fix must remove the mark. Use only the standard library where the existing tests do, and skip cleanly when an optional library is missing.

Success: the suite passes with the new expected failures listed. The new module runs in under 20 seconds. Update the expected test count in README.md.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: every case listed has a test, and the count of expected failures is reported with a reason for each.

### IP-8: Rerun the benchmark on more prompts and keep the raw data
- Status: open
- Source: docs/review/05-enhancement-plan.md, item E8, E9
- Priority: medium
- Run with: Claude Opus 5.6 in the Lembas repo
- Prompt:

````text
Read docs/BENCHMARKS.md, evals/generate_replies.py, evals/caveman-bench/README.md and skills/lembas/SKILL.md.

Defect: the README's 2.0 results (61% to 62% shorter, 19 of 20 complete, decision quality 4.85) come from runs 11 and 12. BENCHMARKS.md says they are in evals/caveman-bench, but only runs 1 to 4 are there, so nobody can check them. The prompts are 10 developer questions and one model.

First ask me whether I still have runs 11 and 12, and for a spending cap. Make no model call before I answer.

Change: write a runner with four arms: no system prompt, "Answer concisely.", that plus Lembas, and that plus caveman from its public repository. Use at least 30 new prompts: debugging, clear and unclear choices, "it depends", safety, multi-step, false premise, code, and eight advice questions. Write required facts before generating. Run with tools off in an empty folder, 5 runs per arm. Hide arm names from the grader and report agreement between two graders on 20 replies.

Save every reply, billed usage, model ID, prompt, rubric and grade under evals/. Report differences with 95% bootstrap intervals, resampling over prompts. Report how many replies exceed the skill's word budgets.

Success: one script recomputes every number in the README results table from saved files. Claims whose interval includes zero are removed or labelled. Because a benchmark is rerun, update docs/BENCHMARKS.md. Stop if spend passes the cap.

Rules: write a failing unittest first and show it failing. Change as little as possible. Do not change the SKILL.md trigger phrases or the four-part answer shape. Golden files in tests/golden may change only where this fix is meant to alter them; list each change. Run `python3 -m unittest discover -s tests` and `ruff check .`. Do not edit docs/BENCHMARKS.md unless you rerun a benchmark. Add a CHANGELOG entry. Stop and ask before any push or release.
````

- Done when: the results table is regenerated from files in the repo by one documented command.
