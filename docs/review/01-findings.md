# Findings

Audit of 2.4.0, commit `230a7bc`, 2026-12-24. No model was called, so nothing here measures how Claude behaves. Test IDs (A1 to A7) refer to `03-test-plan.md` and `04-test-results.md`.

## Baseline

| Check | Command | Result |
|---|---|---|
| Suite | `python3 -m unittest discover -s tests` | 550 run, 0 failed, 0 skipped, 1 expected failure (I-43). Matches README |
| Coverage | `coverage run -m unittest discover -s tests` (on a copy) | 98% of 2,246 statements. Matches README |
| Lint | `ruff check .` | Clean on ruff 0.16.9; `requirements-dev.txt` pins 0.17.5 |
| Reply length | `scripts/count_tokens.py evals/results/v2.0.0` | 48.6% shorter. Matches CODE_REVIEW |
| Reply facts | `scripts/grade.py evals/evals.json evals/results/v2.0.0` | 84 of 85. Matches CODE_REVIEW |

No test was skipped because every optional library was installed.

**Earlier findings.** The High findings marked fixed (I-1 to I-5, I-46 to I-50) each have a named regression test, and all pass. Still open: I-43 (one-page chapters), O-7 and O-8 (speed and memory, low), and speaker notes.

## Area by area

### Answer shape
- **Claims:** four labelled parts for problems and choices; short because it is selective.
- **Finding: partly agrees.** All five problem and choice replies have the four parts. They are 23% to 107% longer in prose than the 1.1 replies to the same prompts.
- The extra length carries reasoning, not only padding: the interview reply adds a day plan and a readiness test. But that reply labels a study plan "Fix" and calls the question a "Problem", which fits advice badly.
- The safety reply (production table) got longer, from 253 to 311 words. I found no sign that the shape hides a safety point in the saved replies. That is one reply per prompt, so it is weak evidence.

### Word budgets
- **Claims:** 50, 130 and 200 words of prose.
- **Finding: disagrees.** Six of the seven saved 2.0 replies with a budget exceed it, by 22% to 68%. One is the safety reply, which may. `lembas-1.1` exceeded it on two.
- `grade.py`, `generate_replies.py` and CI never check length against a budget.

| Reply | Budget | 1.1 | 2.0 |
|---|---:|---:|---:|
| tableau-slow-dashboard-debug | 200 | 195 | 292 |
| compare-powerbi-tableau | 200 | 194 | 244 |
| p0420-captiva | 200 | 191 | 326 |
| ds-interview-prep | 200 | 162 | 336 |
| prod-table-rebuild-safety (may exceed) | 200 | 253 | 311 |
| explain-concept-overfitting | 130 | 179 | 183 |
| left-vs-inner-join | 130 | 74 | 100 |

### Relax rules
- Not testable without a model. From the text: rule 3 ("multi-step procedures where a missing step causes failure") covers most how-to answers, so it can excuse nearly any overrun. Nothing tells the model to say when it relaxed.

### Compression
- **Claims:** "Errors are never dropped silently" (`docs/SQUEEZE.md`, `squeeze.py` docstring).
- **Finding: disagrees.** An error counts only if its line contains a listed word. The rest is collapsed, under a header that can say "0 error lines".

| Type | Undisclosed loss | Test |
|---|---|---|
| Log | `FAIL`, `not ok`, `✕`, `undefined reference`, `No space left on device`, `OOMKilled`, `exited with code 137` are not errors | A1, A7 |
| Log | A line is not an error if it also says `Errors: 0`, so `Failures: 3, Errors: 0` is ignored | A1 |
| Log | The same message with a different stack trace is counted as a repeat | A1 |
| Log | Messages that differ only in a number (503 and 401) are counted as repeats | A1 |
| JSON, JSONL | A failure inside a list within an item, as in `kubectl get pods -o json`, is not seen | A1, A7 |
| JSON | A failure in an object keyed by name, past the first 40 keys, is not seen | A1 |
| CSV | One text value in a number column turns the column to "text" and drops its sum, without naming the cell | A1 |
| Code | Code piped with no file name can be summarised as a log; any code over 40,000 tokens is cut to head and tail | A6 |
| Diff | Over 40,000 tokens, cut to head and tail. Under that, 1 of 43 was summarised | A6 |
| Text | Head and tail only; lines with listed error words are kept | code read |

Samples that read like complete counts: the header's "N error lines (M distinct)", and "this error repeats N×".

### Hook
- **Claims:** acts on large data only; a hook bug never breaks the call.
- **Finding: mostly agrees.** All 27 checks passed (A5), including bad settings and malformed payloads. On failure it writes nothing to standard output, so the model sees the original. No fail-open path hid output.
- Its docstring says "Source code, diffs and small outputs are never changed". That is false: `cat dataclasses.py` returned a "log" summary with "40 error lines". The Read path is safe, because it checks the extension.

### Ithildin
- **Claims:** exact text with citations.
- **Finding: agrees for body text.** 210 of 210 planted facts were cited to the right section and read back, across seven files (A4).

| Content not found | Told by output? | In documented limits? |
|---|---|---|
| Word headers and footers | no | no |
| Word comments | no | no |
| PowerPoint chart labels, SmartArt | no | no |
| PDF with 6 of 20 pages scanned | no; the note needs a low average over all pages | no |
| Straight-quote search against a typographic apostrophe (`Landlord's`) | no, "0 hits" | no |
| Phrase with bold inside it, in Markdown | no, "0 hits" | no |
| PowerPoint speaker notes | no | yes |
| PDF line repeated on most pages, such as a warning | no | yes |

The skill tells Claude to search two or three phrasings before saying "not in the document". Each case above can still end in that wrong answer. Encrypted PDFs fail with a message. Multi-column order was not tested; the docs list it as a limit.

## Claims in README and BENCHMARKS

"Raw data rechecked" means recomputed from saved runs, not rerun.

| Claim | Status | Note |
|---|---|---|
| Lembas 2.0: 61% to 62% and 35% to 37% shorter | **Not reproducible** | Runs 11 and 12 are said to be in `evals/caveman-bench`; only runs 1 to 4 are |
| 2.0 quality: 19 of 20 complete, 1 error, 4.85 | **Not reproducible** | No review packets, keys or results for runs 11 and 12 |
| 1.1 and ultracave columns of the same table | **Not reproducible** | Same runs. Older runs 3 and 4 give 1.1 49% and 52% |
| v1.x caveman table | Raw data rechecked | All 14 figures match exactly |
| v1.0.0 on 11 prompts: 67.7%, facts 65 of 65 | Raw data rechecked | See `scripts/count_tokens.py evals/results/v1.0.0` |
| Average reply 1,104, 414 and 616 tokens; 44% shorter | Partly | Billed counts are not saved. The saved text gives 697, 245 and 348 tokens, 50% shorter |
| Interview reply 948 against 413 | Partly | Saved text: 510 against 259. Same direction |
| All key facts kept; four parts in 5 of 5; dashes in 6 of 11 baselines | Reproduced | |
| Squeeze table, four generated files | Reproduced | Within 5% on summary size, same percentages to 0.1 point |
| Squeeze table, six real files | **Not reproducible** | Files are not in the repo |
| End-to-end squeeze and hook results (Opus, Haiku) | **Not reproducible** | No raw results saved |
| Ithildin: 26% less input, turns 4.5 to 3.1, all correct, $2.48 to $2.39 | Raw data rechecked | Totals match exactly |
| Ithildin map sizes, manual | Reproduced | 2,247 and 2,342 tokens |
| Ithildin map sizes, Rust book | **Not reproducible** | File not in the repo |
| 550 tests, 98% coverage | Reproduced | |

**How much of the saving does "Answer concisely." give?** By the published figures, 37 to 38 of the 61 to 62 points, about 60%. In saved runs 1 to 4 it gives 31% to 34% alone.
