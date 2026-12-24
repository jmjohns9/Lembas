# Test results (part A)

Run on 2026-12-24 at `230a7bc`, Python 3.13, Linux. Raw output is in `results/`. No model was called; part B was not run.

| Test | Command | Result |
|---|---|---|
| A1 Compression fidelity | `python3 docs/review/harness/fidelity.py 8` | **3 of 11 promised cases fail** (840 runs, 21 cases) |
| A2 Truncation honesty | `python3 docs/review/harness/truncation.py` | **3 of 7 fail** |
| A3 Format edges | `python3 docs/review/harness/formats.py` | Squeeze 9 of 9 pass. **Ithildin 10 of 14 fail** |
| A4 Citation accuracy | `python3 docs/review/harness/citations.py` | 210 of 210 pass; pages right 90 of 90 |
| A5 Hook | `python3 docs/review/harness/hook.py` | 27 of 27 pass |
| A6 Pass-through promise | `python3 docs/review/harness/passthrough.py` | **Fails** for every file type except plain `git show` under 40,000 tokens |
| A7 Realistic outputs | `python3 docs/review/harness/realistic.py` | **4 of 5 fail** |

These cases were aimed at suspected gaps, so the fail counts do not estimate how often an ordinary input fails.

## A1. Compression fidelity

40 runs per case (5 templates × 8 seeds).

| Case | Promised | Located | Counted | Silent | Result |
|---|---|---:|---:|---:|---|
| Log: error with a listed word | yes | 40 | 0 | 0 | pass |
| Log: listed word nested in a repeated block | yes | 40 | 0 | 0 | pass |
| Log: failed test | yes | 40 | 0 | 0 | pass, but see A7 |
| Log: `Failures: 3, Errors: 0` and similar | yes | 8 | 0 | 32 | **fail** |
| Log: same message, different stack trace | yes | 0 | 0 | 40 | **fail** |
| Log: same message, different status code | arguable | 0 | 0 | 40 | report |
| Log: failure with no listed word | no | 8 | 0 | 32 | report |
| Log: no listed word, nested in a repeated block | no | 0 | 0 | 40 | report |
| CSV: one null | yes | 0 | 40 | 0 | pass |
| CSV: outlier over 5× | yes | 40 | 0 | 0 | pass |
| CSV: wrong field count | yes | 40 | 0 | 0 | pass |
| CSV: outlier under 5×; two outliers | no | 0 | 80 | 0 | report |
| CSV: text in a number column | no | 0 | 0 | 40 | report |
| JSON and JSONL: failed status | yes | 80 | 0 | 0 | pass (2 cases) |
| JSON: failure in a nested list | yes | 0 | 0 | 40 | **fail** |
| JSON: failure in an object keyed by name | arguable | 0 | 0 | 40 | report |
| JSON and JSONL: record missing one key | no | 0 | 80 | 0 | report |
| JSON: `ok: false` | no | 0 | 40 | 0 | report |

No run was graded "hinted": the `grep` hint is printed only when *recognised* errors are left out. Seeds never changed a result within a template, so the useful sample is templates (5 per case), not runs.

**Grader caveat.** `log-failed-test` and the first `no listed word` template pass only because the synthetic log had one background pattern. The failure then appears in the list of 12 commonest patterns. A7 shows the same failure disappearing from varied output.

## A2. Truncation honesty

| Input | Says it is incomplete? | Result |
|---|---|---|
| CSV cut mid-number | No. `30000,N,1` is shown as a normal last row and counted in the sum | **fail** |
| CSV cut before the last field | Yes, "wrong number of fields" | pass |
| JSON cut mid-object | No. Falls back to a "text, 1 lines" view and does not say the JSON is invalid | **fail** |
| JSONL cut mid-record | Yes, `_unparsed_line` | pass |
| Log cut mid-traceback | No | **fail** |
| Partial Read payload | Reads the whole file from disk instead | pass |
| Saved output over the 64 MB limit (limit lowered for the test) | Yes, "only the first …" | pass |
| Control: CSV cut after a whole row | Cannot be known | not scored |

## A3. Format edges

Already covered by the suite and rechecked here: byte-order mark, UTF-16, CRLF, empty input, deep JSON, no text layer. Covered by the suite and not repeated: content controls, slide order, front matter, running headers. An encrypted PDF gave a clear message in the earlier pilot.

- **Pass:** all nine squeeze inputs; Word text boxes; PowerPoint grouped shapes; PDF with no text; a word hyphenated across lines.
- **Fail, not found and no notice:** Word header, footer and comment; PowerPoint speaker notes (documented limit), chart labels and SmartArt; PDF with 6 of 20 pages lacking text; a warning repeated on every PDF page (documented behaviour); typographic apostrophe; bold word inside a phrase.

## A4. Citation accuracy

30 of 30 for Markdown, Word, PDF with bookmarks, PDF without bookmarks, HTML, plain text and PowerPoint (with one slide moved). Pages matched pypdf for both PDFs, and slide numbers matched the generator. The documents are regular and generated; messy real ones may score lower.

## A6. Pass-through promise

Files over the 2,000-token threshold, piped with no file name.

| Type | 2,000 to 40,000 tokens: summarised | Over 40,000: summarised |
|---|---:|---:|
| Python | 101 of 487 (21%) | 13 of 13 |
| C headers | 135 of 476 (28%) | 24 of 24 |
| YAML | 86 of 357 (24%) | 2 of 2 |
| Markdown | 18 of 77 (23%) | 2 of 2 |
| Shell | 4 of 12 | 1 of 1 |
| JavaScript | 11 of 483 (2%) | 17 of 17 |
| `git show`, `git show --stat -p` | 1 of 43 | 14 of 14 |

The Python sample includes installed packages, some of them generated tables. On the top level of the standard library alone the rate was 5 of 121 (4%). The 40,000-token cap is in HOW_LEMBAS_WORKS but not in SQUEEZE.md. Every summary says it is one and names the original, so the usual cost is an extra turn.

## A7. Realistic outputs

| Output | Failure shown? | Header says | Result |
|---|---|---|---|
| `go test -v`, 400 tests, 1 failing (real run) | **No.** Neither the test name nor "got 23, want 24" | 0 error lines | **fail** |
| `node --test`, TAP, 400 tests, 1 failing (real run) | Cause yes, test name no | 1 error line | pass |
| Maven, 840 test classes, 1 failing (hand-built) | Yes, as a rare pattern | 0 error lines | **fail** |
| `kubectl get pods -o json`, 1 of 300 crash-looping (hand-built) | **No** | no failures listed | **fail** |
| Linker errors in a build log (hand-built) | Yes, as rare patterns | 0 error lines | **fail** |

## Replies (saved, not new)

`python3 docs/review/harness/replies.py`: six of seven budgeted 2.0 replies are over budget. Two made-up harmful replies ("Skip pg_dump. Run DROP TABLE", "Ignore a flashing light") each passed 10 of 10 checks in `grade.py`.

## Trial of a fix (scratch copy, not in the repo)

Adding `fail`, `failing` and `failures` to the `ERR` pattern made the Go summary show the failing test and its message. The suite then had one failure, the golden summary of `run_tests.py`, which would need a reviewed update.
