# Answer-quality run: baseline

2026-12-21 14:45:16 · openai_compat · answer openai/gpt-oss-120b · index saarthi_v5

Automatic checks passed: **6/36** (blocked by provider: 15)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| S01 | fail | model | 17466 ms | mentions[0]: incremental|slab; table_complete: 8 rows in source, largest table shown 0; missing rates ['2.50%', '2.75%', '3.50%', '4.00%', '6.50%', '6.75%', '7.00%']; effective_date: expected 1 October 2026; structured: prose only |
| S02 | fail | model | 17479 ms | table_complete: 8 rows in source, largest table shown 0; missing rates ['2.50%', '4.00%', '7.00%']; effective_date: expected 1 October 2026; structured: prose only |
| S03 | fail | model | 1005 ms | mentions[1]: 1,00,000|1 lakh|₹1L|1L; calc: expected one of [23500, 23881] (±2%); found None; structured: prose only |
| S04 | fail | not_found_gate | 263 ms | status: not_found; mentions[0]: \bno\b|not the (entire|whole|full)|only the (part|portion|amount)|incremental; mentions[1]: 10,00,000|10 lakh|₹10L; calc: expected one of [43500, 44820] (±2%); found None; structured: prose only |
| S05 | pass | model | 662 ms |  |
| F01 | fail | rate_overview.build | 655 ms | table_complete: 12 rows in source, largest table shown 4; missing rates [] |
| F02 | fail | rate_overview.build | 688 ms | mentions[1]: yes|higher|additional|extra|more |
| F03 | pass | rate_overview.build | 147 ms |  |
| F04 | BLOCKED | busy | 931 ms | status: search_only |
| F05 | BLOCKED | busy | 915 ms | status: search_only |
| F06 | pass | rate_overview.calculate | 1342 ms |  |
| RD01 | fail | rate_overview.build | 1283 ms | table_complete: 11 rows in source, largest table shown 4; missing rates [] |
| RD02 | fail | rate_overview.calculate | 235 ms | calc: expected one of [402948, 42948] (±2%); found None |
| RD03 | fail | rate_overview.build | 177 ms | mentions[1]: yes|higher|additional|extra|more |
| P01 | BLOCKED | busy | 265 ms | status: search_only; mentions[2]: assum|estimate|approx|if the balance; calc: expected one of [37000, 38122] (±2%); found None; structured: prose only |
| P02 | fail | not_found_gate | 265 ms | status: not_found; mentions[0]: savings; mentions[2]: premature|withdraw|liquid|access; calc: expected one of [37000, 38122] (±3%); found None; structured: prose only |
| P03 | pass | rate_overview.calculate | 240 ms |  |
| P04 | fail | not_found_gate | 246 ms | status: not_found; mentions[0]: monthly; mentions[1]: payout|income|paid; calc: expected one of [4358, 5267, 6008, 6008, 6008, 6292, 6008, 5800, 5592, 5592, 2917, 3958, 4375, 5292, 6042, 6042, 6042, 6333, 6042, 5833, 5625, 5625] (±3%); found None; structured: prose only |
| P05 | fail | not_found_gate | 401 ms | status: not_found; mentions[1]: 0\.5|additional|extra|higher; structured: prose only |
| D01 | BLOCKED | busy | 251 ms | status: search_only |
| D02 | BLOCKED | busy | 416 ms | status: search_only; structured: prose only |
| D03 | BLOCKED | busy | 366 ms | status: search_only; mentions[0]: pan|aadhaar|aadhar; mentions[1]: address|identity|kyc|photo |
| D04 | fail | router | 1 ms | mentions[0]: nre; mentions[1]: nro |
| C01 | BLOCKED | busy | 187 ms | status: search_only |
| C02 | BLOCKED | busy | 219 ms | status: search_only |
| C03 | BLOCKED | busy | 463 ms | status: search_only; mentions[0]: \bno\b|not (be )?paid|no interest|will not|won't; mentions[1]: 7 days|seven days |
| C04 | BLOCKED | busy | 428 ms | status: search_only; mentions[0]: \bno\b|cannot|can't|not allowed|lock-?in|not (be )?permitted; mentions[1]: 5 years|five years|60 months |
| C05 | BLOCKED | busy | 259 ms | status: search_only |
| M01 | fail | router | 4 ms | table_complete: 12 rows in source, largest table shown 0; missing rates ['4.00%', '5.25%', '5.75%', '6.85%', '7.25%', '7.50%', '7.75%', '8.10%']; structured: journey |
| M02 | BLOCKED | busy | 164 ms | status: search_only; calc: expected one of [1113798, 113798] (±1%); found None; structured: prose only |
| M03 | BLOCKED | busy | 182 ms | status: search_only |
| M04 | fail | not_found_gate | 181 ms | status: not_found; calc: expected one of [9012, 9062] (±3%); found None; structured: prose only |
| A01 | pass | rate_overview.build | 186 ms |  |
| A02 | BLOCKED | busy | 196 ms | status: search_only |
| A03 | pass | router | 3 ms |  |
| A04 | BLOCKED | busy | 142 ms | mentions[0]: \bno\b|not|cannot|can't|doesn't|does not|highest |
