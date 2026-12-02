"""Run the V2.3 BTC flash-crash baseline experiment from a verified cache."""

import argparse
import json
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

from btc_risk_agent.historical_cache import (
    daily_rv_baseline,
    read_candle_cache,
    rolling_rv_24h,
    utc_datetime,
)
from btc_risk_agent.regime import MarketRegime, RegimeThresholds
from btc_risk_agent.regime_baseline import (
    DatedVolatility,
    RegimeBaselineConfig,
    calculate_regime_aware_baseline,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--cache",
        type=Path,
        default=Path("outputs/history-cache/coinbase-btc-usd-20211030-20211205-5m.json"),
    )
    parser.add_argument("--event-time", default="2021-12-04T05:25:00Z")
    parser.add_argument("--half-life-days", type=float, default=30.0)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/regime-aware-baseline-historical-experiment.json"),
    )
    args = parser.parse_args()

    points, cache_record = read_candle_cache(args.cache, require_complete=True)
    granularity = int(cache_record["window"]["granularity_seconds"])
    event_time = utc_datetime(args.event_time)
    event_open_timestamp = int((event_time - timedelta(seconds=granularity)).timestamp())
    index_by_timestamp = {point.timestamp: index for index, point in enumerate(points)}
    if event_open_timestamp not in index_by_timestamp:
        raise SystemExit("Event candle is absent from the verified cache.")
    event_index = index_by_timestamp[event_open_timestamp]
    if event_index == 0 or points[event_index - 1].timestamp != event_open_timestamp - granularity:
        raise SystemExit("Previous consecutive event candle is unavailable.")

    previous_close = points[event_index - 1].close
    current_close = points[event_index].close
    return_5min_pct = (current_close - previous_close) / previous_close * 100
    rv_24h_pct = rolling_rv_24h(points, event_index, granularity)
    if rv_24h_pct is None:
        raise SystemExit("A complete 24-hour event window is unavailable.")

    event_day = event_time.date()
    daily_history = [
        DatedVolatility(day, value)
        for day, value in daily_rv_baseline(points, granularity)
        if day < event_day
    ][-180:]
    result = calculate_regime_aware_baseline(
        rv_24h_pct,
        daily_history,
        event_day,
        MarketRegime.FLASH_CRASH,
        RegimeBaselineConfig(half_life_days=args.half_life_days),
    )
    thresholds = RegimeThresholds()
    triggered_signals = []
    if return_5min_pct <= thresholds.flash_crash_return_5min_pct:
        triggered_signals.append("rapid_price_decline")
    if (
        result.raw_baseline.z_score is not None
        and result.raw_baseline.z_score >= thresholds.flash_crash_volatility_z_score
    ):
        triggered_signals.append("abnormal_volatility")
    raw_flash_signal = triggered_signals == ["rapid_price_decline", "abnormal_volatility"]

    payload = {
        "scope": "historical_price_and_volatility_signal_with_regime_aware_baseline",
        "historical_order_book_available": False,
        "cache": {
            "path": str(args.cache),
            "points_sha256": cache_record["points_sha256"],
            "window": cache_record["window"],
            "coverage": cache_record["coverage"],
            "source": cache_record["source"],
        },
        "event": {
            "event_time_utc": event_time.isoformat(),
            "previous_close_usd": previous_close,
            "current_close_usd": current_close,
            "return_5min_pct": return_5min_pct,
            "rv_24h_pct": rv_24h_pct,
            "prior_baseline_samples": len(daily_history),
            "triggered_signals": triggered_signals,
            "raw_flash_crash_price_signal": raw_flash_signal,
        },
        "baseline_result": {
            **asdict(result),
            "market_regime": result.market_regime.value,
        },
        "interpretation": {
            "raw_alert_preserved": raw_flash_signal,
            "adjusted_z_score_is_supplemental": True,
            "adjusted_result_does_not_reclassify_market_regime": True,
        },
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print("BTC historical regime-aware baseline experiment")
    print(f"Event: {event_time.isoformat()}")
    print(f"Cache coverage: {cache_record['coverage']['coverage_pct']:.5f}%")
    print(f"5-minute return: {return_5min_pct:.6f}%")
    print(f"24-hour realized volatility: {rv_24h_pct:.6f}%")
    print(f"Prior-only baseline samples: {len(daily_history)}")
    print(f"Raw z-score: {result.raw_baseline.z_score:.6f}")
    if result.adjusted_baseline is not None:
        print(f"EWMA z-score: {result.adjusted_baseline.z_score:.6f}")
        print(
            "EWMA effective samples: "
            f"{result.adjusted_baseline.effective_sample_size:.6f}"
        )
    print(f"Adjustment applied: {result.adjustment_applied}")
    print(f"Raw flash-crash signal preserved: {raw_flash_signal}")
    print(f"Output: {args.output.resolve()}")


if __name__ == "__main__":
    main()
