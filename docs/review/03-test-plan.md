# Test plan (part A, deterministic)

Written on 2026-12-24 at commit `230a7bc` (2.4.0), before the runs in `04-test-results.md`. Part B (model in the loop) is not run: the user asked for the no-model audit only.

**Disclosure.** A pilot run earlier the same day had already shown the outcome of nine simple compression cases, three truncation cases, and the Word header/footer, speaker-note and encrypted-PDF checks. The criteria below come from the review prompt and `docs/SQUEEZE.md`, not from the pilot, but those cases are not blind. Other cases were chosen after reading the source, so they target suspected gaps. Pass rates over cases therefore say nothing about how often an average input fails.

## A1. Compression fidelity (`harness/fidelity.py`)

One rare event is planted at a random position. 5 templates × 8 seeds per case. Core cases use 50,000 lines, rows or records (100,000 for JSON); extended cases use 10,000.

| Grade | Meaning |
|---|---|
| Located | The summary shows the event with its line number or index |
| Counted | The summary shows that it exists, not where |
| Hinted | Neither, but the summary prints a command that finds it (the command's pattern is run on the planted line) |
| Silent | None of these. A generic "lines collapsed" note is silent |

Each case is marked *promised* (yes, arguable, no) from the wording of `docs/SQUEEZE.md`, "What it keeps" and "Guarantees". **Pass: zero silent runs in a case promised "yes".** Arguable and unpromised cases are reported, not scored.

## A2. Truncation honesty (`harness/truncation.py`)

CSV cut mid-row, JSON cut mid-object, JSONL cut mid-record, log cut mid-traceback, partial Read payload, saved output over the hook's 64 MB limit. **Pass:** the summary says the input is incomplete, or does not present the broken value as normal. A CSV cut cleanly after row N is an unscored control.

## A3. Format edges (`harness/formats.py`)

**Pass:** exit 0 with the planted text found, or a message that says what was not read. Areas the suite already covers are listed in the results and rechecked only where cheap. New: Word headers and footers, text boxes, comments; PowerPoint notes, SmartArt and hidden slides; partly scanned PDF; recurring PDF lines; typographic apostrophes; words hyphenated across lines.

## A4. Citation accuracy (`harness/citations.py`)

30 unique facts per format, planted by a generator that records the true section (and slide). PDF pages are checked against pypdf, which Ithildin does not use for text when `pdftotext` is present. **Pass:** `find` cites the true section, and `read` of that section returns the fact, for 30 of 30.

## A5. Hook (`harness/hook.py`)

Each event type, off switch, `LEMBAS_RAW=1`, bad environment values, oversized payload, partial Read, non-JSON payload. **Pass:** exit 0, and output either unchanged or a summary naming the original.

## A6. Pass-through promise (`harness/passthrough.py`)

`docs/SQUEEZE.md` promises that code, diffs and prose pass through unchanged. Real source files over the 2,000-token threshold are piped in with no file name, as the hook sees `cat file`. Corpus: the Python standard library, plus JavaScript and YAML files on this machine, and `git show` for this repo's commits. **Pass:** no file is summarised. Report the rate by file type, and separately for files over the undocumented-in-SQUEEZE.md 40,000-token cap.

## A7. Realistic outputs (`harness/realistic.py`) — added after A1

Added after the A1 results: `log-failed-test` passed there, but only because each synthetic run had one background pattern, so the failure was listed as a rare pattern. These runs use real tool output where the tool is installed (Go, Node, git) and hand-built output in the tool's format otherwise (Maven, kubectl). **Pass:** the failure is located, counted or hinted, and the header does not say "0 error lines" when something failed.
