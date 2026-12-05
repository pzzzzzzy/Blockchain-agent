# Market Regime Detection and Regime-Aware Baseline Adjustment

This document describes the completed, locally validated Market Regime module in this branch. It supplements the repository's main [README](README.md); it does not replace the original project documentation.

> **Evidence boundary:** results below come from the checked-in source code and generated JSON/Markdown reports in `outputs/`. The module identifies and explains risk conditions. It does **not** place trades, prove investment performance, or constitute a complete strategy backtest.

## 1. Project Overview

The original risk agent converts order-book, candle, execution-cost, chain, and data-quality inputs into explainable crypto-market risk reports. This extension addresses the interim-feedback request to:

1. detect market regimes such as normal conditions, flash crashes, and low-liquidity conditions; and
2. adjust the historical volatility reference when the detected regime warrants it.

The implementation preserves the project's core **per-asset historical self-baselining** principle. Each asset is compared with its own history instead of one global threshold. This branch adds a separate market-regime decision layer and a separate, regime-aware volatility-baseline layer without changing the existing composite risk-score calculation.

The work directly implements the market-regime/baseline feedback. Other feedback items—feature-contribution scoring and adaptive score weights based on future slippage or loss—belong to other workstreams and are not claimed as completed here.

## 2. Completed Features

| Area | Completed implementation | Evidence |
|---|---|---|
| Market regimes | `normal`, `flash_crash`, `thin_execution_liquidity`, and `unknown` | [`regime.py`](btc_risk_agent/regime.py), [`test_regime.py`](tests/test_regime.py) |
| Explainability | Primary regime, all triggered signals, human-readable reason, and key metrics | [`regime.py`](btc_risk_agent/regime.py) |
| Real-time analysis | Single-asset and ten-asset public-market-data analysis | [`live_market_regime.py`](scripts/live_market_regime.py), [`live_multi_asset_regime.py`](scripts/live_multi_asset_regime.py) |
| Execution-liquidity experiment | Multiple hypothetical USD amounts evaluated against one real order-book snapshot; no order is sent | [`experiment_execution_liquidity.py`](scripts/experiment_execution_liquidity.py) |
| Historical flash-crash replay | Real Coinbase 5-minute candles, event-time-only history, and no future data | [`replay_flash_crash.py`](scripts/replay_flash_crash.py), [replay report](outputs/market-regime-flash-crash-replay.json) |
| Regime-aware baseline | Raw equal-weight volatility baseline plus calendar-time EWMA baseline for raw `flash_crash` regimes | [`regime_baseline.py`](btc_risk_agent/regime_baseline.py) |
| Reliability controls | Sample-size, effective-sample-size, freshness, continuity, duplicate-date, invalid-value, and zero-variance checks | [`test_regime_baseline.py`](tests/test_regime_baseline.py) |
| Reproducible history | Normalized candle cache, coverage metadata, missing-candle tracking, and SHA-256 verification | [`historical_cache.py`](btc_risk_agent/historical_cache.py) |
| Multi-asset validation | BTC, ETH, SOL, ADA, and DOGE; flash signals, counterexamples, and normal controls | [sensitivity report](outputs/multi-asset-baseline-sensitivity.md) |
| Parameter sensitivity | 14-, 30-, and 60-day EWMA half-life comparison | [`baseline_sensitivity.py`](btc_risk_agent/baseline_sensitivity.py) |
| Dashboard | Live regimes, historical replay, raw/adjusted baselines, parameter sensitivity, coverage, and limitations | [V2 Dashboard](outputs/market-regime-dashboard.html) |

## 3. System Architecture

```mermaid
flowchart TD
    A[Public market inputs<br/>order book + 5-minute candles] --> B[Feature extraction]
    B --> B1[5-minute return<br/>24-hour realized volatility]
    B --> B2[spread<br/>coverage ratio<br/>book impact]
    C[Per-asset historical volatility] --> D[Raw equal-weight baseline]
    D --> E[Raw volatility z-score]
    B1 --> F[Market Regime Detection]
    B2 --> F
    E --> F
    Q[Critical data availability<br/>and quality context] --> F

    F -->|normal| G[Keep raw baseline]
    F -->|flash_crash| H[Calendar-time EWMA baseline<br/>default half-life: 30 days]
    F -->|thin_execution_liquidity| I[Keep raw volatility baseline<br/>no historical order-book baseline]
    F -->|unknown| J[Do not apply adjustment]

    D --> K[Preserve raw statistics and alert]
    G --> L[Structured regime/baseline result]
    H --> L
    I --> L
    J --> L
    K --> L

    M[Cached historical reports<br/>with coverage + SHA-256] --> N[V2 Dashboard]
    L --> N
    N --> O[Live snapshot + historical evidence<br/>research comparisons + limitations]
```

The dependency is deliberately one-way: the **raw** baseline helps determine the market regime; the regime may then select an additional baseline. The adjusted z-score cannot feed back into the regime detector or erase an existing raw alert.

## 4. Market Regime Detection

The detector is implemented in [`btc_risk_agent/regime.py`](btc_risk_agent/regime.py). Default experimental thresholds are explicit and configurable through `RegimeThresholds`.

| Regime | Actual rule in the current code | Meaning |
|---|---|---|
| `unknown` | Critical data is unavailable, or a required price/volatility/liquidity input is missing or non-finite | The system refuses to present an unreliable normal/abnormal conclusion. |
| `flash_crash` | 5-minute return `<= -3.0%` **and** raw volatility z-score `>= 2.0` | A rapid price decline coincides with volatility that is abnormal relative to the asset's own historical baseline. |
| `thin_execution_liquidity` | Any of: coverage ratio `< 1.2x`, spread `>= 0.20%`, or simulated order-book impact `>= 0.20%` | The requested trade is difficult or expensive to execute against the current visible book. It is an amount-specific execution condition, not a permanent label for the whole market. |
| `normal` | Required data is available and none of the abnormal rules above is triggered | No configured abnormal signal was detected; this is not a claim that trading is risk-free. |

### Priority and signal retention

When conditions overlap, the primary regime priority is:

```text
unknown > flash_crash > thin_execution_liquidity > normal
```

All applicable signals are retained in `triggered_signals`. For example, a flash-crash result may also preserve `wide_spread` or `insufficient_orderbook_depth`. This keeps the output explainable without allowing a lower-priority signal to hide missing critical data or a rapid-crash signal.

Additional implementation details:

- The 5-minute return uses the latest two **completed, consecutive** 5-minute candles.
- Volume is not a mandatory flash-crash condition in this version; it remains auxiliary rather than causing missed detections when volume history is unavailable.
- A valid but shallow order book represents execution risk. It is not automatically reclassified as missing/invalid data.
- A `DEGRADED` project-wide quality status does not by itself force `unknown`; the detector checks the critical inputs it actually needs.

## 5. Regime-Aware Baseline Adjustment

The independent implementation is in [`btc_risk_agent/regime_baseline.py`](btc_risk_agent/regime_baseline.py). It produces both raw and adjusted statistics while leaving the existing risk score and original regime untouched.

### 5.1 Raw equal-weight baseline

For historical volatility observations \(x_1,\ldots,x_n\) strictly before the evaluation date:

\[
\bar{x}=\frac{1}{n}\sum_{i=1}^{n}x_i,
\qquad
s=\sqrt{\frac{\sum_{i=1}^{n}(x_i-\bar{x})^2}{n-1}},
\qquad
z_{raw}=\frac{x_t-\bar{x}}{s}
\]

The code uses the sample standard deviation. Same-day and future observations are excluded to prevent look-ahead bias.

### 5.2 Calendar-time EWMA baseline

For a half-life \(h\) days, an observation \(\Delta t_i\) calendar days older than the newest eligible observation receives:

\[
w_i=2^{-\Delta t_i/h}
\]

The weighted mean and unbiased weighted variance are:

\[
\mu_w=\frac{\sum_i w_i x_i}{\sum_i w_i}
\]

\[
s_w^2=\frac{\sum_i w_i(x_i-\mu_w)^2}
{\sum_i w_i-\frac{\sum_i w_i^2}{\sum_i w_i}}
\]

The adjusted z-score is \(z_{EWMA}=(x_t-\mu_w)/s_w\). Effective sample size is:

\[
n_{eff}=\frac{(\sum_i w_i)^2}{\sum_i w_i^2}
\]

Using real calendar distance matters when dates are missing: adjacent database rows are not assumed to be one day apart.

### 5.3 Application and fallback rules

| Raw market regime | Baseline behavior |
|---|---|
| `normal` | Keep the original equal-weight baseline; EWMA may be computed offline only as research comparison. |
| `flash_crash` | Attempt the additional EWMA volatility baseline. The raw baseline, raw alert, and raw regime remain preserved. |
| `thin_execution_liquidity` | Keep the raw volatility baseline. A regime-specific liquidity baseline is not available because historical order books are not available. |
| `unknown` | Do not calculate or apply an adjusted baseline. |

Default reliability settings are 30 raw samples, 30 effective EWMA samples, maximum latest-history age of 7 days, maximum calendar gap of 7 days, and a 30-day half-life. The adjustment falls back to the raw baseline when history is insufficient, stale, discontinuous, duplicated, invalid, has zero variance, or produces insufficient effective sample size. The result records `adjustment_applied`, `adjustment_reason`, and `fallback_reason` rather than silently substituting an unreliable value.

## 6. Real-Time Experiments

### 6.1 Ten-asset live snapshot

The latest persisted live Dashboard report was generated on **2026-12-02 at 02:58:58 UTC** from Kraken public market data. It evaluated a simulated **USD 10,000 buy** for:

```text
BTC-USD, ETH-USD, SOL-USD, XRP-USD, ADA-USD,
DOGE-USD, LTC-USD, LINK-USD, AVAX-USD, DOT-USD
```

All ten assets were classified `normal` in that particular snapshot. This is a valid real-time result, not a requirement that every demonstration contain an alert. The report also marked input quality `DEGRADED` (86% confidence) because the local historical baseline was stale and contained a large calendar gap; it did not hide those data-quality limitations. See [the persisted Dashboard data](outputs/market-regime-dashboard-data.json).

### 6.2 Real order book with simulated trade amounts

[`experiment_execution_liquidity.py`](scripts/experiment_execution_liquidity.py) fetches one real order-book/candle snapshot and reuses it for hypothetical trade sizes of USD 1,000, 10,000, 100,000, 500,000, and 1,000,000 by default. For each amount it reports spread, coverage, simulated price impact, regime, and triggered signals.

This is a **simulation against real public market data**:

- it does not submit an exchange order;
- every amount in one run uses the same snapshot, making the comparison internally fair; and
- `thin_execution_liquidity` describes the requested amount relative to visible depth.

The Dashboard validation matrix records this real-order-book/simulated-amount pathway as validated. The asset-level terminal table from the earlier exploratory run was not persisted as a versioned experiment report, so this README intentionally does not reproduce one-time trigger amounts as if they were durable measurements. The experiment can be rerun with the command in [How to Run](#12-how-to-run).

## 7. Historical Experiments

### 7.1 BTC historical flash-crash replay

The reproducible BTC replay uses Coinbase Exchange 5-minute candles and identifies a raw historical price/volatility signal at **2021-12-04 05:25 UTC**:

| Metric | Actual report value |
|---|---:|
| Previous close | USD 48,867.03 |
| Current close | USD 47,345.84 |
| 5-minute return | -3.1129% |
| 24-hour realized volatility | 6.8221% |
| Raw historical samples | 34 |
| Raw baseline mean | 3.2212% |
| Raw baseline standard deviation | 0.9102 percentage points |
| Raw z-score | 3.9561 |
| EWMA-30 mean | 3.2835% |
| EWMA-30 standard deviation | 0.8829 percentage points |
| EWMA-30 effective sample size | 32.3545 |
| Adjusted z-score | 4.0077 |

Both configured raw conditions were satisfied: `rapid_price_decline` and `abnormal_volatility`. This is a **historical price-and-volatility signal replay**. Because no historical order book is available, it is not presented as a full historical execution-state reconstruction or as proof of profitable trading performance. Sources: [replay report](outputs/market-regime-flash-crash-replay.json) and [baseline experiment](outputs/regime-aware-baseline-historical-experiment.json).

### 7.2 Multi-asset historical validation

The V2.4 experiment covers approximately **184 days** of Coinbase 5-minute candles, from **2021-07-01 to 2022-01-01**, for five assets. It selected multiple kinds of evidence rather than only successful alerts:

- 9 raw flash-crash signal samples;
- 10 rapid-decline-only counterexamples; and
- 5 normal controls.

| Asset | Candle coverage | Missing 5-minute candles | Raw rapid-decline candidates | Raw flash matches |
|---|---:|---:|---:|---:|
| BTC-USD | 99.9811% | 10 | 6 | 2 |
| ETH-USD | 100.0000% | 0 | 5 | 2 |
| SOL-USD | 99.9792% | 11 | 24 | 14 |
| ADA-USD | 100.0000% | 0 | 11 | 4 |
| DOGE-USD | 100.0000% | 0 | 20 | 12 |

The selection is an experiment set, not an independently labelled catalogue of every real-world flash crash. A useful counterexample is SOL-USD on 2021-12-04: an EWMA research statistic exceeded the numerical z threshold, but the raw detector produced `rapid_decline_only`. The adjusted value was not allowed to reclassify the event. Full tables are in the [multi-asset report](outputs/multi-asset-baseline-sensitivity.md).

## 8. Parameter Sensitivity Analysis

The same nine selected raw flash-crash samples were evaluated with 14-, 30-, and 60-day EWMA half-lives.

| Half-life | Mean absolute difference from raw z-score | Effective sample-size range | Interpretation |
|---:|---:|---:|---|
| 14 days | 1.0590 | 37.37–40.37 | Most responsive to recent history, but uses the smallest effective history. |
| 30 days | 0.4852 | 55.53–81.88 | Middle ground between responsiveness and statistical stability. |
| 60 days | 0.2415 | 62.94–123.61 | Most stable and closest to the equal-weight baseline, but slower to reflect recent change. |

The 30-day half-life remains the **provisional default**, not a proven optimum. It is a defensible compromise in this sample; the experiment does not compare future loss, realized slippage, or predictive accuracy. A higher or lower adjusted z-score is not inherently “better.”

The historical comparisons also show that EWMA is not a one-direction risk modifier. On the selected 2021-09-07 events, EWMA-30 raised the z-score for BTC and DOGE but lowered it for ETH, SOL, and ADA. It therefore changes the reference according to recent asset-specific history rather than mechanically inflating or suppressing risk.

## 9. Data Integrity and Reproducibility

The historical pipeline in [`historical_cache.py`](btc_risk_agent/historical_cache.py) and [`cache_coinbase_history.py`](scripts/cache_coinbase_history.py) provides:

- normalized pair, interval, source, requested window, close observations, and metadata;
- expected, observed, duplicate, out-of-range, and missing-candle counts;
- coverage percentage and explicit missing timestamps;
- SHA-256 checksum verification when the cache is loaded;
- rejection of malformed schema or tampered content;
- no interpolation of missing 5-minute candles; and
- 24-hour realized volatility only when the required 288 consecutive 5-minute intervals exist.

All event statistics use only data strictly before the evaluation point. The source, window, event timestamp, configuration, checksum/coverage, raw statistics, adjusted statistics, and fallback reasons are stored in JSON reports so the result can be inspected later.

The large raw cache files under `outputs/history-cache/` are intentionally ignored by Git. They remain reproducible from public Coinbase data using the cache command below. Generated summary reports retain source and integrity metadata without requiring the repository to track every raw candle.

## 10. Dashboard

The self-contained [Market Regime Monitor V2](outputs/market-regime-dashboard.html) combines the completed V1 and V2 evidence while keeping evidence types separate. A full-page Dashboard screenshot is provided separately as [`Dashboard.png`](Dashboard.png).

The page contains:

1. **Live Market Regime** — current multi-asset regime counts and a ten-asset table with amount, quality, spread, coverage, impact, 5-minute return, raw volatility z-score, and signals.
2. **Live Regime-Aware Baseline** — raw and adjusted mean/std/z-score, method, samples/effective samples, application state, fallback reason, freshness, and maximum history gap. Normal live markets correctly show no formal EWMA application.
3. **Historical Regime-Aware Baseline** — selectors for asset, event, and 14/30/60-day research half-life, loaded from the generated V2.3/V2.4 JSON rather than hard-coded event values.
4. **Window comparison** — distinguishes the shorter BTC V2.3 event cache from the longer V2.4 multi-asset window so differing z-scores are not mistaken for nondeterminism.
5. **Historical replay** — the original BTC historical price-signal evidence.
6. **Validation and sensitivity summary** — asset/event/control counts, coverage, mean z-score changes, and effective sample-size ranges.
7. **SOL counterexample** — demonstrates that adjusted research statistics cannot feed back into the raw regime decision.
8. **Sources and limitations** — explicitly separates live data, historical data, and simulated execution experiments.

The Dashboard is an explanatory research interface. Its parameter selector does not change the formal default or the project's composite risk score.

Newly generated dashboards also include a live **风险贡献度** panel. It uses the same order book, candles, and quality checks as the live regime row and the same scoring function as the batch API. The spot score combines execution cost (45%), historical volatility percentile (40%), and evidence quality (15%). Each pair has a stacked score bar and one **查看计算明细** control for all component scores, weights, and evidence. A failed evidence gate leaves the pair visible without a score or rank. The adjusted EWMA statistics remain part of the baseline view, and the volatility contribution uses the unadjusted historical percentile.

The linked dashboard and screenshot are archived outputs. Rerun the dashboard generator to collect contributions for a new snapshot.

The market risk summary at the top uses the scores and ranking from that same snapshot. The existing local Ollama narrator supplies the wording when available. The dashboard shows a labeled rule-based summary when the model is disabled or unavailable.

## 11. File Structure

```text
README_MARKET_REGIME.md               # This evidence-based module guide
MARKET_REGIME_V2.md                   # Development/validation notes
.gitignore                            # Excludes raw history caches and local artifacts

btc_risk_agent/
├── regime.py                       # Market-regime rules and result model
├── regime_live.py                  # Adapter from existing live analysis to regime inputs
├── regime_baseline.py              # Raw and calendar-EWMA volatility baselines
├── baseline_sensitivity.py         # Multi-half-life research comparison
├── historical_cache.py             # Cache integrity and gap-aware RV construction
└── regime_dashboard.py             # V2 HTML renderer

scripts/
├── demo_market_regime.py
├── demo_regime_baseline.py
├── live_market_regime.py
├── live_multi_asset_regime.py
├── experiment_execution_liquidity.py
├── replay_flash_crash.py
├── cache_coinbase_history.py
├── experiment_regime_baseline_history.py
├── experiment_multi_asset_baseline_sensitivity.py
└── live_regime_dashboard.py

tests/
├── test_regime.py
├── test_regime_baseline.py
├── test_historical_cache.py
├── test_baseline_sensitivity.py
└── test_regime_dashboard.py

outputs/
├── market-regime-flash-crash-replay.json
├── regime-aware-baseline-historical-experiment.json
├── multi-asset-baseline-sensitivity.json
├── multi-asset-baseline-sensitivity.md
├── market-regime-dashboard-data.json
└── market-regime-dashboard.html

Dashboard.png                         # Standalone full-page V2 Dashboard screenshot
```

The module is intentionally concentrated in new files. Shared project modules such as `engine.py`, `quality.py`, and `service.py` are not changed by this branch's current diff.

## 12. How to Run

Commands below are PowerShell commands executed from the repository root. They use repository-relative paths and do not require activation of PowerShell scripts.

### 12.1 Install

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev,history]"
```

### 12.2 Validate the decision logic with deterministic examples

```powershell
.\.venv\Scripts\python.exe scripts\demo_market_regime.py
.\.venv\Scripts\python.exe scripts\demo_regime_baseline.py
```

### 12.3 Run live public-market analysis

These commands are read-only and do not place orders. A local `data/risk_history.db` is required for the historical self-baseline.

If that database has not yet been prepared, the existing project helper can import the configured Kraken archives:

```powershell
.\.venv\Scripts\python.exe scripts\prepare_multi_asset_history.py --quarters 2026Q2 2026Q3 --db data\risk_history.db
```

The quarters above reproduce the current project's original preparation workflow; use appropriate available quarters when reproducing at another date, and inspect freshness/gap warnings before interpreting the live baseline.

```powershell
.\.venv\Scripts\python.exe scripts\live_market_regime.py --pair BTC-USD --venue kraken --amount 10000 --history-db data\risk_history.db
.\.venv\Scripts\python.exe scripts\live_multi_asset_regime.py --venue kraken --amount 10000 --history-db data\risk_history.db
```

Run the amount-specific execution-liquidity experiment against one real snapshot:

```powershell
.\.venv\Scripts\python.exe scripts\experiment_execution_liquidity.py --pair BTC-USD --venue kraken --amounts 1000 10000 100000 500000 1000000 --history-db data\risk_history.db
```

### 12.4 Reproduce the cached historical experiments

Create the BTC event cache:

```powershell
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair BTC-USD --start 2021-10-30T00:00:00Z --end 2021-12-05T00:00:00Z --output outputs\history-cache\coinbase-btc-usd-20211030-20211205-5m.json
```

Run the raw replay and the BTC regime-aware baseline experiment:

```powershell
.\.venv\Scripts\python.exe scripts\replay_flash_crash.py --source coinbase --start 2021-10-30T00:00:00Z --end 2021-12-05T00:00:00Z --output outputs\market-regime-flash-crash-replay.json
.\.venv\Scripts\python.exe scripts\experiment_regime_baseline_history.py --cache outputs\history-cache\coinbase-btc-usd-20211030-20211205-5m.json --event-time 2021-12-04T05:25:00Z --half-life-days 30 --output outputs\regime-aware-baseline-historical-experiment.json
```

For the V2.4 report, create the five cache files with the exact names expected by the experiment script:

```powershell
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair BTC-USD  --start 2021-07-01T00:00:00Z --end 2022-01-01T00:00:00Z --output outputs\history-cache\coinbase-btc-usd-20210701-20220101-5m.json
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair ETH-USD  --start 2021-07-01T00:00:00Z --end 2022-01-01T00:00:00Z --output outputs\history-cache\coinbase-eth-usd-20210701-20220101-5m.json
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair SOL-USD  --start 2021-07-01T00:00:00Z --end 2022-01-01T00:00:00Z --output outputs\history-cache\coinbase-sol-usd-20210701-20220101-5m.json
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair ADA-USD  --start 2021-07-01T00:00:00Z --end 2022-01-01T00:00:00Z --output outputs\history-cache\coinbase-ada-usd-20210701-20220101-5m.json
.\.venv\Scripts\python.exe scripts\cache_coinbase_history.py --pair DOGE-USD --start 2021-07-01T00:00:00Z --end 2022-01-01T00:00:00Z --output outputs\history-cache\coinbase-doge-usd-20210701-20220101-5m.json
```

The cache writer records incomplete coverage before returning a non-zero status. This is deliberate: do not treat a partial cache as complete. The V2.4 analysis can still read a checksum-valid partial cache and excludes every affected 24-hour volatility window instead of interpolating missing prices. Inspect the printed coverage and the final report before accepting the result.

Then run:

```powershell
.\.venv\Scripts\python.exe scripts\experiment_multi_asset_baseline_sensitivity.py --pairs BTC-USD ETH-USD SOL-USD ADA-USD DOGE-USD --cache-dir outputs\history-cache --events-per-type 2 --output-json outputs\multi-asset-baseline-sensitivity.json --output-markdown outputs\multi-asset-baseline-sensitivity.md
```

Network APIs can be temporarily unavailable or rate-limited. Reusing verified caches makes subsequent analysis deterministic.

### 12.5 Generate the V2 Dashboard

The command reads the three historical reports above and collects a new live snapshot:

```powershell
.\.venv\Scripts\python.exe scripts\live_regime_dashboard.py --venue kraken --amount 10000 --history-db data\risk_history.db --historical-replay outputs\market-regime-flash-crash-replay.json --historical-baseline outputs\regime-aware-baseline-historical-experiment.json --sensitivity-report outputs\multi-asset-baseline-sensitivity.json --passed-tests 49 --output-dir outputs
```

Open `outputs/market-regime-dashboard.html` directly in a browser. The HTML is self-contained; no local web server is required.

### 12.6 Run tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_regime.py tests\test_regime_baseline.py tests\test_historical_cache.py tests\test_baseline_sensitivity.py tests\test_regime_dashboard.py tests\test_analytics.py -q
```

## 13. Testing

The latest local targeted test run completed with **49 passed tests**. The tested scope includes:

- four regimes, priority, overlapping signals, boundary thresholds, and missing data;
- completed/consecutive 5-minute candle handling;
- degraded/failing quality context and the distinction between invalid data and shallow liquidity;
- raw statistics, calendar-time EWMA weights, effective sample size, and configurable half-life;
- sample insufficiency, stale history, calendar gaps, duplicates, invalid values, zero standard deviation, and fallback reasons;
- strict exclusion of same-day/future observations;
- cache coverage, missing candles, checksum verification, and tamper detection;
- formal versus research-only sensitivity results and prevention of regime feedback loops;
- Dashboard evidence separation, historical controls, rendering, and HTML escaping; and
- compatibility with the existing relative-anomaly analytics.

Passing tests establish that the implemented logic behaves as specified for the tested cases. They do not establish forecasting accuracy or trading profitability.

## 14. Limitations and Future Work

### Current limitations

- **No historical order books:** historical `thin_execution_liquidity` regimes and a dynamic liquidity baseline cannot be reconstructed from candle-only history.
- **Live history quality:** the persisted V2 live snapshot had stale local history and a 49-day maximum gap. The Dashboard correctly reports this, but the underlying history should be refreshed before operational use.
- **Historical event labels:** the replay uses rule-defined signals, not an independently curated ground-truth flash-crash dataset.
- **Not a full outcome backtest:** historical replay shows that rules trigger on real past data; it does not measure future drawdown, avoided slippage, false-positive cost, or strategy P&L.
- **Provisional parameter:** 30 days is a research-supported compromise in the current sample, not a statistically proven optimum.
- **No trading-effect validation:** the adjusted baseline has not been shown to improve realized execution or loss outcomes.
- **No composite-score integration:** the regime/baseline results remain supplemental and do not change the original score.
- **Public API dependence:** live collection can be affected by rate limits, exchange outages, or WebSocket/REST availability.

### Future work

1. collect timestamped historical order-book snapshots for true liquidity-regime baselines;
2. validate signals against independently labelled events and out-of-sample periods;
3. measure precision, recall, lead time, future drawdown, realized slippage, and false-alert cost;
4. refresh and continuously audit local history for freshness and continuity;
5. evaluate 30-day EWMA against alternatives using outcome-based validation, not z-score magnitude alone;
6. coordinate an explicit interface with the contribution/adaptive-weight work before score integration; and
7. retain raw signals and documented fallbacks after any integration.

## 15. Integration with the Existing Risk Agent

The extension reuses the original project's market-data clients, candle analytics, execution simulator, history store, models, and quality context. [`regime_live.py`](btc_risk_agent/regime_live.py) adapts those existing outputs into the independent regime detector. The new historical and Dashboard scripts then consume structured regime/baseline results.

Current integration boundary:

- the original risk engine remains the source of its existing composite score;
- the market-regime module provides a separate explanatory classification;
- the baseline module provides separate raw/adjusted volatility statistics;
- adjusted statistics do not overwrite the raw alert or market regime;
- the V2 Dashboard displays both systems without claiming score integration; and
- this branch does not modify the shared `engine.py`, `quality.py`, or `service.py` modules.

This separation supports parallel team development and reduces merge risk. A later integration should be explicit, tested, and agreed with the owners of feature-contribution, data-quality, and adaptive-weight work rather than silently changing their scoring semantics.
