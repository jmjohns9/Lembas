# Run plan for part B (not started)

The user asked for the no-model audit. No model call was made and none was paid for. This is a rough estimate for a later decision.

| Step | Calls | Output tokens (rough) |
|---|---:|---:|
| Quality matrix, stage 1: 30 prompts × 4 arms × 2 runs | 240 | 200,000 |
| Grading: one grader, plus 20 double-graded | 260 | 80,000 |
| Triggers: about 25 phrases | 25 | 5,000 |
| Persistence: 15 turns × 2 arms × 2 runs | 60 | 40,000 |
| Ambiguity: 5 prompts × 4 arms × 2 runs | 40 | 25,000 |
| **Stage 1 total** | **625** | **350,000** |
| Stage 2, for claims to report: up to 360 replies, each graded | 720 | 400,000 |

Output is based on the published averages (1,104 billed tokens with no skill, 616 with Lembas). At the Opus 5.5 output price quoted in `docs/HOW_LEMBAS_WORKS.md` ($20 per million), output alone is about $7 for stage 1 and $8 for stage 2. Input depends on Claude Code's system prompt and caching, and could cost more than the output. Run five calls first and extrapolate before setting a cap.
