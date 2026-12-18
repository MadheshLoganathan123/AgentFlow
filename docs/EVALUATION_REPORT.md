# AgentFlow MVP — Automated Evaluation Report

- **Dataset Version**: `1.0.0` (`tests/eval/eval_dataset_v1.json`)
- **Measured At (UTC)**: `2026-12-18T03:45:16.704404+00:00`
- **Sectors Evaluated (5)**: fintech, healthcare, climate_energy, ecommerce, cybersecurity
- **Dataset Size**: 5 synthetic profiles, 16 raw postings (14 unique after deduplication)
- **Execution Mode**: Offline deterministic baseline (`ENVIRONMENT=testing`, zero live network dependencies)

## Section 7 Benchmark Results (Measured)

| Metric | Measured Value | Evidence / Sample |
|---|---:|---|
| Profile extraction field accuracy | 100.0% | 20/20 field checks across 5 profiles |
| Job deduplication precision | 100.0% | TP=2, FP=0 |
| Ranking relevance @ 5 | 80.0% | Mean top-5 relevance minus unsuitable intrusion across 5 profiles |
| Ranking relevance @ 10 | 100.0% | Mean relevant coverage in top 10 across 5 profiles |
| Match-explanation completeness | 100.0% | 70/70 ranked explanations |
| Unsupported-claim rate | 0.0% | 15/15 resumes, cover letters & emails verified grounded |
| Citation validity | 100.0% | 15/15 allowlisted sources with SHA-256 hash & timestamp |
| Research source coverage | 100.0% | All 5 target sector companies produced verified sources |
| Readiness blocker accuracy | 100.0% | 5/5 labeled blocker/ready scenarios |
| Duplicate-submission prevention rate | 100.0% | Verified idempotent replay across all E2E workflows |
| Workflow recovery after restart | 100.0% | `JsonFileCheckpointer` resume across simulated restarts |
| End-to-end runs without manual DB repair | 100.0% | 5/5 full runs completed cleanly |
| Median workflow step/e2e duration | 31.69 ms | Local CPU execution |
| Model cost per offline eval run | $0.00 | Deterministic fallback (0 external tokens) |

## Reproduce
```bash
python -m tests.eval.run_evaluation
```
