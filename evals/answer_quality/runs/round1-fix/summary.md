# Answer-quality run: round1-fix

2026-12-21 17:30:56 · openai_compat · answer openai/gpt-oss-120b · index saarthi_v5

Automatic checks passed: **3/6** (blocked by provider: 0)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| R09 | fail | table_fallback | 3159 ms | mentions[0]: cumulative; mentions[2]: maturity; mentions[3]: discount|lower rate|slightly lower|compound |
| P03 | pass | model | 3560 ms |  |
| P07 | fail | table_fallback | 6600 ms | calc: expected one of [402948, 42948] (±1%); found None |
| U01 | pass | model | 715 ms |  |
| D02 | fail | not_found | 7396 ms | status: not_found; mentions[2]: shakti |
| A05 | pass | router | 4 ms |  |
