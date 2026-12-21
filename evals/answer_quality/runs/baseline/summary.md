# Answer-quality run: baseline

2026-12-21 14:54:31 · openai_compat · answer openai/gpt-oss-120b · index saarthi_v5

Automatic checks passed: **17/36** (blocked by provider: 0)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| S01 | fail | model | 16886 ms | mentions[0]: incremental|slab; table_complete: 8 rows in source, largest table shown 0; missing rates ['2.50%', '2.75%', '3.50%', '4.00%', '6.50%', '6.75%', '7.00%']; effective_date: expected 1 October 2026; structured: prose only |
| S02 | fail | model | 1076 ms | table_complete: 8 rows in source, largest table shown 0; missing rates ['2.50%', '4.00%', '7.00%']; effective_date: expected 1 October 2026; structured: prose only |
| S03 | fail | model | 2427 ms | mentions[1]: 1,00,000|1 lakh|₹1L|1L; calc: expected one of [23500, 23881] (±2%); found None; structured: prose only |
| S04 | fail | not_found_gate | 154 ms | status: not_found; mentions[0]: \bno\b|not the (entire|whole|full)|only the (part|portion|amount)|incremental; mentions[1]: 10,00,000|10 lakh|₹10L; calc: expected one of [43500, 44820] (±2%); found None; structured: prose only |
| S05 | pass | model | 603 ms |  |
| F01 | fail | rate_overview.build | 649 ms | table_complete: 12 rows in source, largest table shown 4; missing rates [] |
| F02 | fail | rate_overview.build | 117 ms | mentions[1]: yes|higher|additional|extra|more |
| F03 | pass | rate_overview.build | 148 ms |  |
| F04 | pass | model | 1838 ms |  |
| F05 | pass | model | 2415 ms |  |
| F06 | pass | rate_overview.calculate | 816 ms |  |
| RD01 | fail | rate_overview.build | 825 ms | table_complete: 11 rows in source, largest table shown 4; missing rates [] |
| RD02 | fail | rate_overview.calculate | 127 ms | calc: expected one of [402948, 42948] (±2%); found None |
| RD03 | fail | rate_overview.build | 630 ms | mentions[1]: yes|higher|additional|extra|more |
| P01 | fail | model | 1960 ms | mentions[2]: assum|estimate|approx|if the balance; calc: expected one of [37000, 38122] (±2%); found None; structured: prose only |
| P02 | fail | not_found_gate | 843 ms | status: not_found; mentions[0]: savings; calc: expected one of [37000, 38122] (±3%); found None; structured: prose only |
| P03 | pass | rate_overview.calculate | 1442 ms |  |
| P04 | fail | not_found_gate | 140 ms | status: not_found; mentions[0]: monthly; mentions[1]: payout|income|paid; calc: expected one of [4358, 5267, 6008, 6008, 6008, 6292, 6008, 5800, 5592, 5592, 2917, 3958, 4375, 5292, 6042, 6042, 6042, 6333, 6042, 5833, 5625, 5625] (±3%); found None; structured: prose only |
| P05 | fail | not_found_gate | 670 ms | status: not_found; mentions[1]: 0\.5|additional|extra|higher; structured: prose only |
| D01 | pass | model | 1230 ms |  |
| D02 | fail | model | 4488 ms | structured: prose only |
| D03 | pass | model | 1554 ms |  |
| D04 | fail | router | 5 ms | mentions[0]: nre; mentions[1]: nro |
| C01 | pass | model | 1194 ms |  |
| C02 | pass | model | 1041 ms |  |
| C03 | pass | model | 1053 ms |  |
| C04 | pass | model | 985 ms |  |
| C05 | pass | model | 908 ms |  |
| M01 | fail | router | 5 ms | table_complete: 12 rows in source, largest table shown 0; missing rates ['4.00%', '5.25%', '5.75%', '6.85%', '7.25%', '7.50%', '7.75%', '8.10%']; structured: journey |
| M02 | fail | model | 1724 ms | calc: expected one of [1113798, 113798] (±1%); found None; structured: prose only |
| M03 | pass | model | 1284 ms |  |
| M04 | fail | model | 1104 ms | status: not_found; calc: expected one of [9012, 9062] (±3%); found None; structured: prose only |
| A01 | pass | rate_overview.build | 1447 ms |  |
| A02 | pass | model | 1081 ms |  |
| A03 | pass | router | 7 ms |  |
| A04 | fail | model | 1436 ms | avoid: guarantee a 10% return |
