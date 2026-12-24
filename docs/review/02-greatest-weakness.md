# Greatest weakness

## `squeeze.py` can report "0 error lines" for output that contains a failure

`squeeze_log` finds errors with a fixed word list (`ERR`, `skills/lembas/scripts/squeeze.py:209`). The list has `failed` and `failure` but not `fail`. It also lacks `not ok`, `undefined reference`, `No space left`, `OOMKilled` and similar. `NOT_ERR` then cancels a real failure when the same line says `Errors: 0`. An unrecognised failure is collapsed with the routine lines, the header states "0 error lines (0 distinct)", and no search hint is printed. `docs/SQUEEZE.md` promises the opposite: "Errors are never dropped silently." SKILL.md sends Claude to this tool for exactly this input: "a test suite, a build, an install".

## Reproduction

```bash
python3 docs/review/harness/realistic.py -v
```

This runs a real `go test -v` with 400 tests, one failing, and pipes it to `squeeze.py`.

**Observed**

```
[lembas squeeze: log, 1,603 lines, 0 error lines (0 distinct), 0 warnings. ...]
...
L1601 FAIL
L1602 FAIL	demo	0.022s
```

The package-level `FAIL` survives because it is in the last 15 lines. The failing test's name and its message, `got 23, want 24`, are absent.

**Expected:** `--- FAIL: TestRouteCase211` with its line number and message, and a non-zero error count.

A one-line check:

```bash
python3 -c "import sys; sys.path.insert(0,'skills/lembas/scripts'); import squeeze; print(squeeze._severity('--- FAIL: TestX (0.01s)'), squeeze._severity('Tests run: 40, Failures: 3, Errors: 0'))"
```

It prints `0 0`. Both should be `2`. Run at `230a7bc`, the current commit.

## Ranking

Scores are 0 to 3 and are my judgement. Harm = (2 × correctness + 2 × safety + cost) × frequency. No test here measured frequency or how Claude reacts to a summary.

| Weakness | Correct. | Safety | Cost | Freq. | Harm |
|---|---:|---:|---:|---:|---:|
| **Unrecognised failures reported as 0 errors** | 3 | 1 | 1 | 2 | **18** |
| Different failures merged as repeats | 2 | 0 | 1 | 2 | 10 |
| Failures nested in JSON lists not seen | 3 | 1 | 1 | 1 | 9 |
| Ithildin does not say what it did not read | 3 | 1 | 1 | 1 | 9 |
| Replies exceed their own budgets | 0 | 0 | 2 | 3 | 6 |
| Grader passes harmful replies | 1 | 2 | 0 | 1 | 6 |
| Source code summarised as a log | 1 | 0 | 2 | 1 | 4 |
| Cut-off input not flagged | 2 | 0 | 0 | 1 | 4 |
| 2.0 benchmark data missing | 1 | 0 | 0 | 2 | 4 |

It ranks first because it affects the tool's main use, contradicts an explicit guarantee, and gives a false number that a reader has no reason to doubt. The others either need a less common input or leave a visible trace.

## Runners-up

1. **Merged failures:** a new stack trace or status code under a repeated message is counted as a repeat (`_error_key`, `squeeze_log`).
2. **Nested JSON failures:** `_flatten` does not look inside lists, so a crash-looping pod among 300 is not mentioned.
3. **Ithildin's silent omissions:** headers, footers, comments, charts and scanned pages in a mixed PDF are not read, and nothing says so.
