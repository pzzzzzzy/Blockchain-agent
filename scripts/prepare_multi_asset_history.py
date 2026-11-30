#!/usr/bin/env python3
"""Download free Kraken quarterly 5-minute data and build all comparison baselines."""

import argparse
import csv
import io
import math
from datetime import datetime, timezone

from remotezip import RemoteZip

from btc_risk_agent.analytics import sum_24h_volume
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.models import DEFAULT_COMPARISON_PAIRS


BASE_URL = "https://assets.kraken.com/marketing/institutions/Kraken_OHLCVT_{quarter}.zip"
MEMBERS = {
    "BTC-USD": "XBTUSD_5.csv",
    "ETH-USD": "ETHUSD_5.csv",
    "SOL-USD": "SOLUSD_5.csv",
    "XRP-USD": "XRPUSD_5.csv",
    "ADA-USD": "ADAUSD_5.csv",
    "DOGE-USD": "XDGUSD_5.csv",
    "LTC-USD": "LTCUSD_5.csv",
    "LINK-USD": "LINKUSD_5.csv",
    "AVAX-USD": "AVAXUSD_5.csv",
    "DOT-USD": "DOTUSD_5.csv",
}


def daily_metrics(points):
    points = sorted(set(points))
    final_index_by_day = {}
    for index, (timestamp, _, _) in enumerate(points):
        final_index_by_day[datetime.fromtimestamp(timestamp, tz=timezone.utc).date()] = index
    rows = []
    start_index = 0
    for day, end_index in sorted(final_index_by_day.items()):
        end_time = points[end_index][0]
        while start_index < end_index and points[start_index][0] < end_time - 24 * 60 * 60:
            start_index += 1
        window = points[start_index : end_index + 1]
        if len(window) < 2 or end_time - window[0][0] < 23 * 60 * 60:
            continue
        closes = [close for _, close, _ in window]
        returns = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
        volume_window = window[-288:]
        volume = (
            sum_24h_volume([volume for _, _, volume in volume_window])
            if all(b[0] - a[0] == 300 for a, b in zip(volume_window, volume_window[1:])) else None
        )
        rows.append(
            (
                day,
                math.sqrt(sum(value * value for value in returns)) * 100,
                volume,
            )
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quarters", nargs="+", default=["2026Q2", "2026Q3"])
    parser.add_argument("--pairs", nargs="+", default=DEFAULT_COMPARISON_PAIRS)
    parser.add_argument("--db", default="data/risk_history.db")
    args = parser.parse_args()
    requested = [pair.upper() for pair in args.pairs]
    unknown = sorted(set(requested) - set(MEMBERS))
    if unknown:
        parser.error(f"unsupported pairs: {', '.join(unknown)}")

    points = {pair: [] for pair in requested}
    for quarter in args.quarters:
        with RemoteZip(BASE_URL.format(quarter=quarter)) as archive:
            for pair in requested:
                payload = archive.read(MEMBERS[pair]).decode("utf-8")
                for row in csv.reader(io.StringIO(payload)):
                    if row and row[0].strip().isdigit():
                        points[pair].append((int(row[0]), float(row[4]), float(row[6])))
                print(f"Loaded {quarter} {MEMBERS[pair]}")

    store = HistoryStore(args.db)
    for pair in requested:
        observations = daily_metrics(points[pair])
        store.delete_source("kraken", pair, "rv_24h_pct", "kraken_ohlcvt")
        store.delete_source("kraken", pair, "volume_24h", "kraken_ohlcvt")
        store.upsert_many(
            ("kraken", pair, day, "rv_24h_pct", volatility, "kraken_ohlcvt")
            for day, volatility, _ in observations
        )
        store.upsert_many(
            ("kraken", pair, day, "volume_24h", volume, "kraken_ohlcvt")
            for day, _, volume in observations if volume is not None
        )
        print(f"Imported {len(observations)} daily observations for {pair}")


if __name__ == "__main__":
    main()
