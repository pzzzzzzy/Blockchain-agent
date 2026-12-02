# V2.4 Multi-Asset Baseline Sensitivity Report

All EWMA values for normal controls are research-only. Only raw-rule flash-crash samples can apply a formal dynamic baseline.

## Data coverage

| Asset | Status | Coverage | Missing candles | Rapid-decline candidates | Raw flash matches |
|---|---|---:|---:|---:|---:|
| BTC-USD | available_partial | 99.98113% | 10 | 6 | 2 |
| ETH-USD | available_complete | 100.00000% | 0 | 5 | 2 |
| SOL-USD | available_partial | 99.97924% | 11 | 24 | 14 |
| ADA-USD | available_complete | 100.00000% | 0 | 11 | 4 |
| DOGE-USD | available_complete | 100.00000% | 0 | 20 | 12 |

## Selected real-event and control samples

| Asset | Sample | Time (UTC) | Regime | Raw z | EWMA 14d | EWMA 30d | EWMA 60d | Coverage |
|---|---|---|---|---:|---:|---:|---:|---:|
| BTC-USD | flash_crash | 2021-09-07T15:10:00+00:00 | flash_crash | 8.0473 | 9.9829 | 8.6899 | 8.3090 | 99.98% |
| BTC-USD | flash_crash | 2021-12-04T05:25:00+00:00 | flash_crash | 2.5189 | 3.6337 | 2.9792 | 2.6919 | 99.98% |
| BTC-USD | rapid_decline_only | 2021-10-28T18:40:00+00:00 | normal | 1.6381 | 2.0807 | 1.7199 | 1.6426 | 99.98% |
| BTC-USD | rapid_decline_only | 2021-11-10T21:25:00+00:00 | normal | 1.0306 | 1.5449 | 1.1872 | 1.0785 | 99.98% |
| BTC-USD | normal_control | 2022-01-01T00:00:00+00:00 | normal | -0.1477 | -0.0021 | -0.1076 | -0.1357 | 99.98% |
| ETH-USD | flash_crash | 2021-09-07T15:10:00+00:00 | flash_crash | 11.5064 | 11.9051 | 11.4492 | 11.4191 | 100.00% |
| ETH-USD | rapid_decline_only | 2021-09-13T14:05:00+00:00 | normal | 1.2440 | 0.7236 | 0.9371 | 1.0728 | 100.00% |
| ETH-USD | rapid_decline_only | 2021-12-04T05:25:00+00:00 | normal | 1.8584 | 2.8949 | 2.3143 | 2.0293 | 100.00% |
| ETH-USD | normal_control | 2022-01-01T00:00:00+00:00 | normal | -0.4496 | -0.2207 | -0.3360 | -0.3856 | 100.00% |
| SOL-USD | flash_crash | 2021-09-07T15:10:00+00:00 | flash_crash | 7.2497 | 6.3966 | 6.6067 | 6.8618 | 99.98% |
| SOL-USD | flash_crash | 2021-09-08T06:15:00+00:00 | flash_crash | 6.3689 | 3.9081 | 4.9184 | 5.5580 | 99.98% |
| SOL-USD | rapid_decline_only | 2021-10-27T08:10:00+00:00 | normal | -0.1259 | 0.1459 | -0.0623 | -0.1165 | 99.98% |
| SOL-USD | rapid_decline_only | 2021-12-04T06:30:00+00:00 | normal | 1.9460 | 4.1767 | 2.7145 | 2.2150 | 99.98% |
| SOL-USD | normal_control | 2022-01-01T00:00:00+00:00 | normal | -0.9143 | -0.7767 | -0.8413 | -0.8689 | 99.98% |
| ADA-USD | flash_crash | 2021-09-07T15:10:00+00:00 | flash_crash | 8.9357 | 8.7055 | 8.6678 | 8.7529 | 100.00% |
| ADA-USD | flash_crash | 2021-12-04T06:30:00+00:00 | flash_crash | 2.6897 | 3.7560 | 3.1286 | 2.8376 | 100.00% |
| ADA-USD | rapid_decline_only | 2021-10-27T08:05:00+00:00 | normal | 0.8127 | 1.4143 | 0.9493 | 0.8400 | 100.00% |
| ADA-USD | rapid_decline_only | 2021-11-10T21:25:00+00:00 | normal | 1.4802 | 2.1098 | 1.6714 | 1.5261 | 100.00% |
| ADA-USD | normal_control | 2022-01-01T00:00:00+00:00 | normal | -0.1654 | -0.1965 | -0.1474 | -0.1463 | 100.00% |
| DOGE-USD | flash_crash | 2021-09-07T15:10:00+00:00 | flash_crash | 6.5470 | 7.3514 | 6.7559 | 6.6145 | 100.00% |
| DOGE-USD | flash_crash | 2021-12-04T05:25:00+00:00 | flash_crash | 2.1101 | 2.7774 | 2.3073 | 2.1648 | 100.00% |
| DOGE-USD | rapid_decline_only | 2021-10-27T08:05:00+00:00 | normal | 1.4291 | 1.9448 | 1.5842 | 1.4765 | 100.00% |
| DOGE-USD | rapid_decline_only | 2021-11-10T21:25:00+00:00 | normal | 0.6539 | 0.5460 | 0.5831 | 0.6116 | 100.00% |
| DOGE-USD | normal_control | 2022-01-01T00:00:00+00:00 | normal | -0.7217 | -0.5001 | -0.5928 | -0.6501 | 100.00% |

## Half-life sensitivity summary (selected flash samples)

| Half-life | Samples | Mean absolute z change | Effective n range | Formal adjustments | Fallbacks |
|---:|---:|---:|---:|---:|---:|
| 14d | 9 | 1.0590 | 37.37–40.37 | 9 | 0 |
| 30d | 9 | 0.4852 | 55.53–81.88 | 9 | 0 |
| 60d | 9 | 0.2415 | 62.94–123.61 | 9 | 0 |

The 14-day half-life is the most responsive and has the smallest effective sample size; the 60-day half-life is the most stable and remains closest to the raw baseline. The 30-day setting remains the provisional compromise, not a proven optimum.

## Detailed EWMA statistics

| Asset | Sample | Half-life | Mean | Std | z-score | Effective n | Formal | Research only | Fallback |
|---|---|---:|---:|---:|---:|---:|---|---|---|
| BTC-USD | flash_crash | 14d | 2.9884 | 0.8548 | 9.9829 | 37.58 | true | false | — |
| BTC-USD | flash_crash | 30d | 3.1512 | 0.9633 | 8.6899 | 56.20 | true | false | — |
| BTC-USD | flash_crash | 60d | 3.2107 | 1.0003 | 8.3090 | 63.84 | true | false | — |
| BTC-USD | flash_crash | 14d | 3.3817 | 0.9468 | 3.6337 | 39.43 | true | false | — |
| BTC-USD | flash_crash | 30d | 3.3783 | 1.1559 | 2.9792 | 81.20 | true | false | — |
| BTC-USD | flash_crash | 60d | 3.3947 | 1.2733 | 2.6919 | 122.91 | true | false | — |
| BTC-USD | rapid_decline_only | 14d | 3.3802 | 1.1622 | 2.0807 | 40.17 | false | true | — |
| BTC-USD | rapid_decline_only | 30d | 3.4373 | 1.3729 | 1.7199 | 75.93 | false | true | — |
| BTC-USD | rapid_decline_only | 60d | 3.4485 | 1.4306 | 1.6426 | 102.59 | false | true | — |
| BTC-USD | rapid_decline_only | 14d | 3.1398 | 1.1092 | 1.5449 | 40.28 | false | true | — |
| BTC-USD | rapid_decline_only | 30d | 3.2979 | 1.3101 | 1.1872 | 78.56 | false | true | — |
| BTC-USD | rapid_decline_only | 60d | 3.3595 | 1.3852 | 1.0785 | 110.65 | false | true | — |
| BTC-USD | normal_control | 14d | 3.2231 | 1.0398 | -0.0021 | 39.87 | false | true | — |
| BTC-USD | normal_control | 30d | 3.3470 | 1.1721 | -0.1076 | 82.99 | false | true | — |
| BTC-USD | normal_control | 60d | 3.3925 | 1.2649 | -0.1357 | 134.07 | false | true | — |
| ETH-USD | flash_crash | 14d | 3.7570 | 0.9626 | 11.9051 | 37.58 | true | false | — |
| ETH-USD | flash_crash | 30d | 3.9632 | 0.9829 | 11.4492 | 56.20 | true | false | — |
| ETH-USD | flash_crash | 60d | 4.0507 | 0.9778 | 11.4191 | 63.84 | true | false | — |
| ETH-USD | rapid_decline_only | 14d | 4.6218 | 3.0304 | 0.7236 | 38.28 | false | true | — |
| ETH-USD | rapid_decline_only | 30d | 4.4776 | 2.4941 | 0.9371 | 59.52 | false | true | — |
| ETH-USD | rapid_decline_only | 60d | 4.4299 | 2.2229 | 1.0728 | 68.96 | false | true | — |
| ETH-USD | rapid_decline_only | 14d | 3.9749 | 1.1365 | 2.8949 | 40.37 | false | true | — |
| ETH-USD | rapid_decline_only | 30d | 3.9935 | 1.4136 | 2.3143 | 81.88 | false | true | — |
| ETH-USD | rapid_decline_only | 60d | 4.0829 | 1.5681 | 2.0293 | 123.61 | false | true | — |
| ETH-USD | normal_control | 14d | 3.7065 | 1.2096 | -0.2207 | 40.39 | false | true | — |
| ETH-USD | normal_control | 30d | 3.8980 | 1.3643 | -0.3360 | 83.90 | false | true | — |
| ETH-USD | normal_control | 60d | 4.0195 | 1.5040 | -0.3856 | 134.65 | false | true | — |
| SOL-USD | flash_crash | 14d | 8.2339 | 2.8324 | 6.3966 | 37.37 | true | false | — |
| SOL-USD | flash_crash | 30d | 7.7929 | 2.8091 | 6.6067 | 55.53 | true | false | — |
| SOL-USD | flash_crash | 60d | 7.5389 | 2.7417 | 6.8618 | 62.94 | true | false | — |
| SOL-USD | flash_crash | 14d | 9.5318 | 6.3551 | 3.9081 | 37.52 | true | false | — |
| SOL-USD | flash_crash | 30d | 8.5572 | 5.2479 | 4.9184 | 56.12 | true | false | — |
| SOL-USD | flash_crash | 60d | 8.1058 | 4.7252 | 5.5580 | 63.80 | true | false | — |
| SOL-USD | rapid_decline_only | 14d | 6.6561 | 2.9936 | 0.1459 | 40.14 | false | true | — |
| SOL-USD | rapid_decline_only | 30d | 7.3171 | 3.5971 | -0.0623 | 75.41 | false | true | — |
| SOL-USD | rapid_decline_only | 60d | 7.5265 | 3.7225 | -0.1165 | 101.23 | false | true | — |
| SOL-USD | rapid_decline_only | 14d | 6.2195 | 1.8021 | 4.1767 | 39.43 | false | true | — |
| SOL-USD | rapid_decline_only | 30d | 6.5820 | 2.6392 | 2.7145 | 81.07 | false | true | — |
| SOL-USD | rapid_decline_only | 60d | 6.9112 | 3.0858 | 2.2150 | 122.37 | false | true | — |
| SOL-USD | normal_control | 14d | 5.4874 | 1.9421 | -0.7767 | 39.87 | false | true | — |
| SOL-USD | normal_control | 30d | 6.0629 | 2.4770 | -0.8413 | 82.98 | false | true | — |
| SOL-USD | normal_control | 60d | 6.5106 | 2.9135 | -0.8689 | 134.04 | false | true | — |
| ADA-USD | flash_crash | 14d | 5.3312 | 1.7625 | 8.7055 | 37.58 | true | false | — |
| ADA-USD | flash_crash | 30d | 5.2798 | 1.7761 | 8.6678 | 56.20 | true | false | — |
| ADA-USD | flash_crash | 60d | 5.1911 | 1.7690 | 8.7529 | 63.84 | true | false | — |
| ADA-USD | flash_crash | 14d | 4.6177 | 2.0072 | 3.7560 | 40.37 | true | false | — |
| ADA-USD | flash_crash | 30d | 4.6967 | 2.3845 | 3.1286 | 81.88 | true | false | — |
| ADA-USD | flash_crash | 60d | 4.8513 | 2.5745 | 2.8376 | 123.61 | true | false | — |
| ADA-USD | rapid_decline_only | 14d | 4.0208 | 2.3802 | 1.4143 | 40.16 | false | true | — |
| ADA-USD | rapid_decline_only | 30d | 4.7180 | 2.8118 | 0.9493 | 75.70 | false | true | — |
| ADA-USD | rapid_decline_only | 60d | 4.9858 | 2.8589 | 0.8400 | 101.94 | false | true | — |
| ADA-USD | rapid_decline_only | 14d | 4.1537 | 2.3622 | 2.1098 | 40.28 | false | true | — |
| ADA-USD | rapid_decline_only | 30d | 4.6082 | 2.7098 | 1.6714 | 78.56 | false | true | — |
| ADA-USD | rapid_decline_only | 60d | 4.8677 | 2.7978 | 1.5261 | 110.65 | false | true | — |
| ADA-USD | normal_control | 14d | 5.0090 | 1.7506 | -0.1965 | 40.39 | false | true | — |
| ADA-USD | normal_control | 30d | 4.9831 | 2.1570 | -0.1474 | 83.90 | false | true | — |
| ADA-USD | normal_control | 60d | 5.0171 | 2.4062 | -0.1463 | 134.65 | false | true | — |
| DOGE-USD | flash_crash | 14d | 5.7630 | 2.0960 | 7.3514 | 37.58 | true | false | — |
| DOGE-USD | flash_crash | 30d | 5.9219 | 2.2572 | 6.7559 | 56.20 | true | false | — |
| DOGE-USD | flash_crash | 60d | 5.9416 | 2.3025 | 6.6145 | 63.84 | true | false | — |
| DOGE-USD | flash_crash | 14d | 5.5334 | 2.4559 | 2.7774 | 40.37 | true | false | — |
| DOGE-USD | flash_crash | 30d | 5.7216 | 2.8747 | 2.3073 | 81.88 | true | false | — |
| DOGE-USD | flash_crash | 60d | 5.8213 | 3.0180 | 2.1648 | 123.61 | true | false | — |
| DOGE-USD | rapid_decline_only | 14d | 5.5408 | 2.3140 | 1.9448 | 40.16 | false | true | — |
| DOGE-USD | rapid_decline_only | 30d | 5.6822 | 2.7516 | 1.5842 | 75.70 | false | true | — |
| DOGE-USD | rapid_decline_only | 60d | 5.7764 | 2.8885 | 1.4765 | 101.94 | false | true | — |
| DOGE-USD | rapid_decline_only | 14d | 6.1806 | 3.5782 | 0.5460 | 40.28 | false | true | — |
| DOGE-USD | rapid_decline_only | 30d | 6.1100 | 3.4713 | 0.5831 | 78.56 | false | true | — |
| DOGE-USD | rapid_decline_only | 60d | 6.0703 | 3.3747 | 0.6116 | 110.65 | false | true | — |
| DOGE-USD | normal_control | 14d | 5.3402 | 3.5861 | -0.5001 | 40.39 | false | true | — |
| DOGE-USD | normal_control | 30d | 5.6845 | 3.6063 | -0.5928 | 83.90 | false | true | — |
| DOGE-USD | normal_control | 60d | 5.8309 | 3.5137 | -0.6501 | 134.65 | false | true | — |

## Interpretation guardrails

- A larger or smaller z-score alone does not prove that a half-life is more accurate.
- Event-day and future observations are excluded from every baseline.
- Raw flash-crash alerts remain authoritative and are never overwritten by EWMA results.
- Historical order books are unavailable, so this validates price/volatility signals only.
