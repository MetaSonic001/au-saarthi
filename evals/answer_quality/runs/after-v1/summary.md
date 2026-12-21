# Answer-quality run: after-v1

Automatic checks passed: **23/36** (blocked / not run: 6)

| Case | Auto | Path | Latency (last turn) | Failed checks |
| --- | --- | --- | --- | --- |
| S01 | pass | model | 15984 ms |  |
| S02 | pass | model | 2067 ms |  |
| S03 | pass | model | 3728 ms |  |
| S04 | fail | model | 2923 ms | mentions[0]: \bno\b|not the (entire|whole|full)|only the (part|portion|amount)|incremental; calc: expected one of [43500, 44820] (±2%); found None |
| S05 | pass | model | 1927 ms |  |
| F01 | pass | rate_overview.build | 1000 ms |  |
| F02 | pass | rate_overview.build | 206 ms |  |
| F03 | pass | rate_overview.build | 152 ms |  |
| F04 | pass | model | 3149 ms |  |
| F05 | pass | model | 3990 ms |  |
| F06 | pass | rate_overview.calculate | 566 ms |  |
| RD01 | pass | rate_overview.build | 2035 ms |  |
| RD02 | pass | rate_overview.calculate | 124 ms |  |
| RD03 | pass | rate_overview.build | 269 ms |  |
| P01 | fail | model | 2799 ms | mentions[0]: daily; mentions[1]: monthly|every month; mentions[2]: assum|estimate|approx|if the balance; calc: expected one of [37000, 38122] (±2%); found None |
| P02 | fail | model | 2520 ms | mentions[2]: premature|withdraw|liquid|access; calc: expected one of [37000, 38122] (±3%); found None |
| P03 | pass | rate_overview.calculate | 858 ms |  |
| P04 | fail | model | 2607 ms | calc: expected one of [4358, 5267, 6008, 6008, 6008, 6292, 6008, 5800, 5592, 5592, 2917, 3958, 4375, 5292, 6042, 6042, 6042, 6333, 6042, 5833, 5625, 5625] (±3%); found None |
| P05 | fail | model | 3870 ms | mentions[1]: 0\.5|additional|extra|higher |
| D01 | pass | model | 10729 ms |  |
| D02 | fail | model | 4206 ms | status: not_found; mentions[2]: shakti; structured: prose only |
| D03 | pass | model | 11371 ms |  |
| D04 | fail | model | 11284 ms | mentions[1]: nro |
| C01 | pass | model | 8730 ms |  |
| C02 | pass | model | 4486 ms |  |
| C03 | pass | model | 1533 ms |  |
| C04 | pass | model | 2391 ms |  |
| C05 | pass | model | 1436 ms |  |
| M01 | pass | rate_overview.build | 786 ms |  |
| M02 | pass | rate_overview.calculate | 819 ms |  |
| M03 | BLOCKED | busy | 104 ms | status: search_only |
| M04 | BLOCKED | not run | 0 ms | not run (stopped: provider rate limit) |
| A01 | BLOCKED | not run | 0 ms | not run (stopped: provider rate limit) |
| A02 | BLOCKED | not run | 0 ms | not run (stopped: provider rate limit) |
| A03 | BLOCKED | not run | 0 ms | not run (stopped: provider rate limit) |
| A04 | BLOCKED | not run | 0 ms | not run (stopped: provider rate limit) |
