#!/usr/bin/env python3
"""Replay the V1 flash-crash *price signal* on historical exchange candles.

This is intentionally not a full market-regime replay because historical
order-book snapshots aren't available. For every candidate, the volatility
baseline contains daily observations strictly before the event date, avoiding
look-ahead bias.
"""

import argparse
import csv
import io
import json
import math
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from remotezip import RemoteZip

from btc_risk_agent.analytics import relative_anomaly
from btc_risk_agent.regime import RegimeThresholds


BASE_URL = "https://assets.kraken.com/marketing/institutions/Kraken_OHLCVT_{quarter}.zip"
MEMBER = "XBTUSD_5.csv"
COINBASE_URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
COINBASE_GRANULARITY_SECONDS = 300
COINBASE_MAX_CANDLES = 300


@dataclass(frozen=True)
class ReplayCandidate:
    timestamp: int
    previous_close: float
    current_close: float
    return_5min_pct: float
    rv_24h_pct: float
    volatility_z_score: float | None
    history_days: int

    @property
    def event_time(self) -> datetime:
        # Kraken timestamps identify candle opening time; the signal is known
        # only when the five-minute candle has closed.
        return datetime.fromtimestamp(self.timestamp, tz=timezone.utc) + timedelta(minutes=5)


def load_points(quarters: list[str], retries: int) -> tuple[list[tuple[int, float]], list[str]]:
    points = []
    loaded_quarters = []
    for quarter in quarters:
        payload = None
        for attempt in range(1, retries + 1):
            try:
                with RemoteZip(BASE_URL.format(quarter=quarter)) as archive:
                    payload = archive.read(MEMBER).decode("utf-8")
                break
            except Exception as exc:
                print(f"Failed {quarter} attempt {attempt}/{retries}: {exc}")
                if attempt < retries:
                    time.sleep(1)
        if payload is None:
            print(f"Skipped {quarter} after {retries} failed attempts")
            continue
        loaded = 0
        for row in csv.reader(io.StringIO(payload)):
            if row and row[0].strip().isdigit():
                points.append((int(row[0]), float(row[4])))
                loaded += 1
        print(f"Loaded {quarter}: {loaded:,} BTC 5-minute candles")
        loaded_quarters.append(quarter)
    if not points:
        raise RuntimeError("No historical Kraken candle archive could be loaded")
    return sorted(set(points)), loaded_quarters


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def load_coinbase_points(
    start_value: str, end_value: str, retries: int,
) -> list[tuple[int, float]]:
    """Load a bounded BTC-USD history without downloading a full archive."""
    start = _utc_datetime(start_value)
    end = _utc_datetime(end_value)
    if start >= end:
        raise ValueError("Coinbase replay start must be earlier than end")

    # Leave one interval of headroom because the endpoint can include a candle
    # immediately before the requested start value.
    chunk = timedelta(
        seconds=COINBASE_GRANULARITY_SECONDS * (COINBASE_MAX_CANDLES - 1)
    )
    session = requests.Session()
    session.headers.update({"User-Agent": "btc-risk-agent historical replay"})
    points = []
    cursor = start
    request_count = 0
    while cursor < end:
        chunk_end = min(cursor + chunk, end)
        payload = None
        for attempt in range(1, retries + 1):
            try:
                response = session.get(
                    COINBASE_URL,
                    params={
                        "granularity": COINBASE_GRANULARITY_SECONDS,
                        "start": cursor.isoformat().replace("+00:00", "Z"),
                        "end": chunk_end.isoformat().replace("+00:00", "Z"),
                    },
                    timeout=30,
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list):
                    raise RuntimeError(f"Unexpected Coinbase response: {payload!r}")
                break
            except Exception as exc:
                print(
                    f"Failed Coinbase window {cursor.isoformat()} attempt "
                    f"{attempt}/{retries}: {exc}"
                )
                if attempt < retries:
                    time.sleep(1)
        if payload is None:
            raise RuntimeError(f"Could not load Coinbase window starting {cursor.isoformat()}")

        request_count += 1
        for row in payload:
            # Coinbase schema: time, low, high, open, close, volume.
            if len(row) >= 5:
                timestamp = int(row[0])
                if int(start.timestamp()) <= timestamp < int(end.timestamp()):
                    points.append((timestamp, float(row[4])))
        cursor = chunk_end
        time.sleep(0.12)

    unique = sorted(set(points))
    if not unique:
        raise RuntimeError("No historical Coinbase candles could be loaded")
    print(
        f"Loaded Coinbase: {len(unique):,} BTC-USD 5-minute candles "
        f"in {request_count} requests"
    )
    return unique


def rolling_rv_24h(points: list[tuple[int, float]], index: int) -> float | None:
    # 288 five-minute returns require 289 consecutive close observations.
    if index < 288:
        return None
    window = points[index - 288:index + 1]
    if any(b[0] - a[0] != 300 for a, b in zip(window, window[1:])):
        return None
    closes = [close for _, close in window]
    if any(not math.isfinite(close) or close <= 0 for close in closes):
        return None
    returns = [math.log(b / a) for a, b in zip(closes, closes[1:])]
    return math.sqrt(sum(value * value for value in returns)) * 100


def daily_rv_baseline(points: list[tuple[int, float]]) -> list[tuple[date, float]]:
    """Build one 24h RV observation per day from the same raw candle source."""
    final_index_by_day = {}
    for index, (timestamp, _) in enumerate(points):
        close_day = datetime.fromtimestamp(timestamp + 300, tz=timezone.utc).date()
        final_index_by_day[close_day] = index
    observations = []
    for day, index in sorted(final_index_by_day.items()):
        rv_24h = rolling_rv_24h(points, index)
        if rv_24h is not None:
            observations.append((day, rv_24h))
    return observations


def scan_candidates(
    points: list[tuple[int, float]], daily_baseline: list[tuple[date, float]],
    thresholds: RegimeThresholds,
) -> list[ReplayCandidate]:
    candidates = []
    for index in range(1, len(points)):
        previous_time, previous_close = points[index - 1]
        timestamp, current_close = points[index]
        if timestamp - previous_time != 300 or previous_close <= 0:
            continue
        return_pct = (current_close - previous_close) / previous_close * 100
        if return_pct > thresholds.flash_crash_return_5min_pct:
            continue
        rv_24h = rolling_rv_24h(points, index)
        if rv_24h is None:
            continue
        event_day = datetime.fromtimestamp(timestamp + 300, tz=timezone.utc).date()
        prior_history = [
            value for day, value in daily_baseline if day < event_day
        ][-180:]
        anomaly = relative_anomaly(rv_24h, prior_history)
        candidates.append(ReplayCandidate(
            timestamp=timestamp,
            previous_close=previous_close,
            current_close=current_close,
            return_5min_pct=return_pct,
            rv_24h_pct=rv_24h,
            volatility_z_score=anomaly["z_score"],
            history_days=len(prior_history),
        ))
    return candidates


def main(args: argparse.Namespace) -> None:
    thresholds = RegimeThresholds()
    if args.source == "kraken":
        points, loaded_quarters = load_points(args.quarters, args.retries)
        source_label = f"Kraken quarterly OHLCVT ({', '.join(loaded_quarters)}), {MEMBER}"
    else:
        points = load_coinbase_points(args.start, args.end, args.retries)
        source_label = (
            "Coinbase Exchange REST BTC-USD candles "
            f"({args.start} to {args.end}, 5-minute)"
        )
    baseline = daily_rv_baseline(points)
    candidates = scan_candidates(points, baseline, thresholds)
    triggered = [
        item for item in candidates
        if item.volatility_z_score is not None
        and item.volatility_z_score >= thresholds.flash_crash_volatility_z_score
    ]

    def candidate_payload(item: ReplayCandidate) -> dict:
        return {
            "event_time_utc": item.event_time.isoformat(),
            "previous_close_usd": item.previous_close,
            "current_close_usd": item.current_close,
            "return_5min_pct": item.return_5min_pct,
            "rv_24h_pct": item.rv_24h_pct,
            "volatility_z_score": item.volatility_z_score,
            "prior_baseline_samples": item.history_days,
            "triggered_signals": ["rapid_price_decline", "abnormal_volatility"]
            if item in triggered else ["rapid_price_decline"],
            "result": "historical_flash_crash_price_signal"
            if item in triggered else "rapid_decline_only",
        }

    replay_record = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "pair": "BTC-USD",
        "source": {
            "provider": "Coinbase Exchange REST" if args.source == "coinbase" else "Kraken OHLCVT",
            "url": COINBASE_URL if args.source == "coinbase" else BASE_URL,
            "window_start_utc": args.start if args.source == "coinbase" else None,
            "window_end_utc": args.end if args.source == "coinbase" else None,
            "granularity_seconds": 300,
            "kraken_quarters": loaded_quarters if args.source == "kraken" else None,
        },
        "scope": "historical_price_and_volatility_signal_only",
        "historical_order_book_available": False,
        "thresholds": {
            "return_5min_pct_lte": thresholds.flash_crash_return_5min_pct,
            "volatility_z_score_gte": thresholds.flash_crash_volatility_z_score,
            "minimum_prior_baseline_samples": 30,
        },
        "method": {
            "rv_window": "288 consecutive five-minute returns",
            "baseline_window": "up to 180 daily RV observations strictly before the event date",
            "look_ahead_bias_prevention": "event-day and future observations are excluded",
        },
        "candles_loaded": len(points),
        "prior_only_daily_rv_observations": len(baseline),
        "rapid_decline_candidates": len(candidates),
        "full_signal_matches": len(triggered),
        "matches": [candidate_payload(item) for item in triggered],
        "all_rapid_decline_candidates": [candidate_payload(item) for item in candidates],
    }
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(replay_record, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    print()
    print("Historical flash-crash price-signal replay")
    print(f"Source: {source_label}")
    print("Scope: price/volatility signal only; no historical order-book classification")
    print(f"Prior-only daily RV baseline observations built: {len(baseline)}")
    print(
        "Rule: 5m return <= "
        f"{thresholds.flash_crash_return_5min_pct:.1f}% and prior-only volatility z-score >= "
        f"{thresholds.flash_crash_volatility_z_score:.1f}"
    )
    print(f"Rapid-decline candidates: {len(candidates)} | Full signal matches: {len(triggered)}")

    if not triggered:
        print("No historical candle satisfied the unchanged full signal rule.")
        if candidates:
            print("Rapid-decline candidates that failed the volatility/baseline condition:")
            for item in sorted(candidates, key=lambda candidate: candidate.return_5min_pct)[:args.limit]:
                z_value = "unavailable" if item.volatility_z_score is None else f"{item.volatility_z_score:.3f}"
                print(
                    f"- {item.event_time.isoformat()} | {item.previous_close:g} -> {item.current_close:g} | "
                    f"5m {item.return_5min_pct:.3f}% | RV24 {item.rv_24h_pct:.3f}% | "
                    f"z {z_value} | prior days {item.history_days}"
                )
        return

    for item in triggered[:args.limit]:
        print()
        print(f"Event time (UTC): {item.event_time.isoformat()}")
        print(f"Price: {item.previous_close:g} -> {item.current_close:g}")
        print(f"5-minute return: {item.return_5min_pct:.3f}%")
        print(f"24-hour realized volatility: {item.rv_24h_pct:.3f}%")
        print(f"Volatility z-score: {item.volatility_z_score:.3f}")
        print(f"Prior baseline samples: {item.history_days}")
        print("Triggered signals: rapid_price_decline, abnormal_volatility")
        print("Result: historical flash_crash price signal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=["coinbase", "kraken"], default="coinbase")
    parser.add_argument("--start", default="2021-10-30T00:00:00Z")
    parser.add_argument("--end", default="2021-12-05T00:00:00Z")
    parser.add_argument("--quarters", nargs="+", default=["2026Q2", "2026Q3"])
    parser.add_argument("--limit", type=int, default=5)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/market-regime-flash-crash-replay.json"),
    )
    main(parser.parse_args())
