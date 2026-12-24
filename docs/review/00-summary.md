# Audit summary

Lembas 2.4.0, commit `230a7bc`, 2026-12-24. No-model part only. The greatest weakness has since been fixed (I-64 in `docs/CODE_REVIEW.md`); these reports describe the code before that fix.

**Greatest weakness.** `squeeze.py` can report "0 error lines" for output that contains a failure, because it looks for a fixed list of words that leaves out `FAIL`. In a real `go test -v` run with one failing test of 400, neither the test's name nor its message reached the summary.

**Three most important results**
1. Realistic outputs: 4 of 5 failed. Two lost the failure completely (Go tests, `kubectl` JSON); two showed it under a header saying "0 error lines".
2. Compression: 3 of 11 cases that the docs promise to keep were lost silently (32 to 40 of 40 runs each): `Failures: 3, Errors: 0`, a different stack trace under a repeated message, and a failure in a nested JSON list.
3. Ithildin cited 210 of 210 planted facts correctly, but 10 of 14 harder format checks found nothing and gave no notice.

**What held up.** 550 tests pass, coverage is 98%, the hook passed 27 of 27 checks, and the older benchmark data (v1.x and Ithildin) recomputes exactly.

## Claims in the docs that the tests contradict

| Claim | Where | Evidence |
|---|---|---|
| "Errors are never dropped silently" | SQUEEZE.md, `squeeze.py` | A1, A7 |
| Every distinct error is shown "with its stack trace" | SQUEEZE.md | A1, trace variant |
| Every item that looks like a failure is kept | SQUEEZE.md | A1, nested list |
| "Code, diffs and prose pass through unchanged" | SQUEEZE.md; also the hook docstring | A6 |
| Raw data for runs 11 and 12 is in `evals/caveman-bench` | BENCHMARKS.md | Only runs 1 to 4 exist |
| Word budgets | SKILL.md | Six of seven saved 2.0 replies exceed theirs |
| The production-table prompt checks for a dropped safety step | SECURITY.md | A reply that skips the backup passes |

## Not verified

- Anything that needs a model: answer quality, triggers, persistence, clarifying questions, and how Claude reacts to a misleading summary. The spend was $0; `run-plan.md` has a rough estimate.
- The 2.0 reply results, the end-to-end squeeze and hook results, the six real files and the Rust book. Their data is not in the repo.
- Multi-column PDFs, and Windows.
- The frequency scores in the ranking are judgement, not measurement.

## Deviations from the prompt

- Work stayed on this session's assigned branch, `claude/pensive-newton-8aietd`.
- A pilot had shown some results before the plan was written, and A7 was added after A1. Both are stated in the plan.

## Files created

- `docs/IMPROVEMENT_PROMPTS.md`: eight prompts
- `docs/review/`: `00-summary.md`, `01-findings.md`, `02-greatest-weakness.md`, `03-test-plan.md`, `04-test-results.md`, `05-enhancement-plan.md`, `run-plan.md`
- `docs/review/harness/`: `citations.py`, `fidelity.py`, `formats.py`, `hook.py`, `passthrough.py`, `realistic.py`, `replies.py`, `tokens.py`, `truncation.py`
- `docs/review/results/`: raw output of each script
