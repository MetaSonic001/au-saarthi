# Answer-quality run: dev1

2026-12-21 15:11:50 · openai_compat · answer openai/gpt-oss-120b · index saarthi_v5

Automatic checks passed: **6/13** (blocked by provider: 2)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| S01 | fail | model | 22409 ms | status: not_found; mentions[0]: incremental|slab; mentions[1]: monthly|every month|end of each month; table_complete: 8 rows in source, largest table shown 0; missing rates ['2.50%', '2.75%', '3.50%', '4.00%', '6.50%', '6.75%', '7.00%']; effective_date: expected 1 October 2026; min_citations: 0; str |
| S02 | pass | model | 2721 ms |  |
| S03 | fail | model | 2483 ms | calc: expected one of [23500, 23881] (±2%); found None; structured: conditions |
| S04 | fail | model | 3050 ms | calc: expected one of [43500, 44820] (±2%); found None; structured: conditions |
| F02 | pass | rate_overview.build | 1035 ms |  |
| RD02 | pass | rate_overview.calculate | 1009 ms |  |
| P01 | pass | model | 1914 ms |  |
| P02 | BLOCKED | busy | 1436 ms | status: search_only; mentions[2]: premature|withdraw|liquid|access; calc: expected one of [37000, 38122] (±3%); found None; structured: prose only |
| P04 | BLOCKED | busy | 909 ms | status: search_only; calc: expected one of [4358, 5267, 6008, 6008, 6008, 6292, 6008, 5800, 5592, 5592, 2917, 3958, 4375, 5292, 6042, 6042, 6042, 6333, 6042, 5833, 5625, 5625] (±3%); found None; structured: prose only |
| P05 | fail | model | 4000 ms | structured: conditions |
| D04 | fail | model | 1414 ms | status: not_found; mentions[1]: nro |
| M01 | pass | rate_overview.build | 793 ms |  |
| M02 | pass | rate_overview.calculate | 950 ms |  |
