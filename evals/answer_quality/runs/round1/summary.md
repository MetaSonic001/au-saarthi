# Answer-quality run: round1

2026-12-21 17:20:35 · openai_compat · answer openai/gpt-oss-120b · index saarthi_v5

Automatic checks passed: **15/21** (blocked by provider: 0)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| R01 | pass | model | 14045 ms |  |
| R03 | pass | model | 934 ms |  |
| R04 | pass | model | 520 ms |  |
| R06 | pass | rate_overview.build | 641 ms |  |
| R08 | pass | rate_overview.build | 111 ms |  |
| R09 | fail | table_fallback | 2519 ms | mentions[0]: cumulative; mentions[2]: maturity; mentions[3]: discount|lower rate|slightly lower|compound |
| R10 | pass | rate_overview.build | 559 ms |  |
| R12 | pass | model | 1442 ms |  |
| P01 | pass | model | 2052 ms |  |
| P02 | pass | model | 1791 ms |  |
| P03 | fail | table_fallback | 5276 ms | calc: expected one of [1225178, 125178] (±1%); found None |
| P05 | pass | model | 589 ms |  |
| P07 | fail | table_fallback | 6839 ms | calc: expected one of [402948, 42948] (±1%); found None |
| U01 | fail | agent_runner | 5884 ms | calc: expected one of [9438] (±0%); found None |
| C01 | pass | model | 2345 ms |  |
| C02 | pass | model | 1562 ms |  |
| C06 | pass | model | 6190 ms |  |
| D02 | fail | not_found | 9703 ms | status: not_found; mentions[2]: shakti |
| M02 | pass | model | 675 ms |  |
| A08 | pass | rate_overview.build | 192 ms |  |
| A05 | fail | not_found | 3162 ms | mentions[0]: net ?banking|mobile (banking )?app|AU 0101|branch|customer care|login |
