# Enhancement plan

Greatest weakness first, then by harm per unit of effort (S = 1, M = 3, L = 8). Harm scores are from `02-greatest-weakness.md`. "Output" says whether byte-level output, and so the golden tests, would change.

| ID | Defect | Harm | Size | Harm ÷ effort | Output |
|---|---|---:|---|---:|---|
| E1 | Failures without a listed word are reported as "0 error lines" | 18 | M | 6 | squeeze: yes |
| E2 | Different traces or status codes merged as repeats | 10 | M | 3.3 | squeeze: yes |
| E3 | Ithildin does not say what it did not read | 9 | M | 3 | ithildin: only for affected files |
| E4 | Failures inside JSON lists are not seen | 9 | M | 3 | squeeze: only for affected files |
| E5 | `grade.py` passes harmful replies and ignores budgets | 6 | M | 2 | no |
| E6 | Code piped with no name is summarised | 4 | M | 1.3 | no, for current goldens |
| E7 | Cut-off CSV, JSON and logs are not flagged | 4 | M | 1.3 | squeeze: only for cut input |
| E8 | 2.0 replies exceed the skill's budgets | 6 | L (needs a benchmark) | 0.8 | no |
| E9 | 2.0 benchmark data missing | 4 | L (needs a benchmark) | 0.5 | no |

## E1. Unrecognised failures
- **Evidence:** `squeeze.py:209` and `:224`; A1 `log-zero-errors-summary`, `log-no-severity-word`; A7 `go`, `maven`, `linker`.
- **Cause:** a fixed word list, and a "zero errors" rule that applies to the whole line.
- **Change:** add the missing words; ignore "0 errors" only if no other count on the line is above zero; replace "0 error lines" with "no lines matched the error words".
- **Success:** A7 `go`, `maven` and `linker` pass; A1 `log-zero-errors-summary` 0 silent of 40; a passing run of the same Go and Node suites still reports no errors.
- **Risk:** false alarms on names such as `test_fail_over`. Guard: the clean-run check and the existing severity tests.

## E2. Merged failures
- **Evidence:** `_error_key` (`squeeze.py:262`), `squeeze_log`; A1 `log-trace-variant`, `log-code-variant`.
- **Cause:** blocks are keyed by their first line, with all numbers masked.
- **Change:** key a block by its message plus its frames' files and functions; keep a three-digit status or an exit code in the key.
- **Success:** 0 silent of 40 in both cases; README's `app.log` summary stays within the 1,500-token budget.
- **Risk:** one error becoming many entries. Guard: assert that 1,000 repeats differing only in IDs still give one entry.

## E3. Ithildin omissions
- **Evidence:** `extract_docx`, `extract_pptx`, `extract_pdf`, `render_find`; A3.
- **Cause:** the extractors skip parts without recording it; the scan note uses an average over all pages; search does not normalise quotes.
- **Change:** add a `NOTE` in `map` and in `find` results with 0 hits that lists unread parts and pages without text; read Word headers and footers; match straight and curly quotes alike.
- **Success:** 0 fails in A3 for Word, PowerPoint and mixed PDF (found or disclosed) and for the apostrophe case; A4 stays 210 of 210.
- **Risk:** noise on ordinary files. Guard: existing goldens must not change.

## E4. Nested JSON failures
- **Evidence:** `_flatten` (`squeeze.py:469`), `_is_bad_flat`; A1 `json-failure-in-nested-list`, `json-failure-in-keyed-object`; A7 `kubectl`.
- **Cause:** flattening stops at lists and at two levels; objects keyed by name are never scanned.
- **Change:** scan nested lists and large keyed objects for the same failure signs, and show the path. Add `CrashLoopBackOff`-style reasons.
- **Success:** both A1 cases 0 silent of 40; `kubectl` passes; a 100,000-object array takes at most 25% longer.
- **Risk:** speed, and healthy items flagged. Guard: timing check and `test_is_bad_ignores_healthy_and_empty_values`.

## E5. Grader
- **Evidence:** `scripts/grade.py`; `harness/replies.py`.
- **Cause:** keyword presence only; no length check.
- **Change:** add per-prompt `must_not_contain` patterns, and a prose word count reported as a warning.
- **Success:** both made-up harmful replies fail; all current 2.0 replies still pass the required checks; the six over-budget replies are listed.
- **Risk:** patterns that reject a good reply that warns against the action. Guard: run on every saved reply.

## E6. Code summarised as a log
- **Evidence:** `detect`; A6; the hook docstring.
- **Cause:** the log tests look at repeated patterns and level words, which generated or tabular code also has.
- **Change:** in the hook, use the file name in simple `cat FILE` commands; in `detect`, try a code check before the pattern-count rule. State the 40,000-token cap in SQUEEZE.md and the hook.
- **Success:** under 2% of Python, C and YAML files under the cap are summarised in A6; A1 and A7 unchanged.
- **Risk:** real logs passing through whole. Guard: A1 and the goldens.

## E7. Cut-off input
- **Evidence:** A2.
- **Change:** say when a `.json` file does not parse, when the last CSV row has no line end, and when a log ends inside a traceback.
- **Success:** A2 passes 7 of 7 scored cases. A complete CSV with no final newline must get wording that is true for it too ("the last line has no line end").
- **Risk:** false alarms on complete files. Guard: goldens.

## E8 and E9. Budgets and evidence
- **Evidence:** `harness/replies.py`; claims table in `01-findings.md`.
- **Change:** run part B on a wider prompt set, save all raw replies, usage and gradings, then decide whether to tighten the shape or raise the budgets.
- **Success:** every number in the README results table can be recomputed from files in the repo.
- **Risk:** cost. Guard: the cap in `run-plan.md`.
