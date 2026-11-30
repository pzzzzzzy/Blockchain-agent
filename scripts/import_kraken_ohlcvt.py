#!/usr/bin/env python3
"""Import one extracted Kraken OHLCVT CSV into the local volatility baseline."""

import argparse
import csv
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

from btc_risk_agent.analytics import sum_24h_volume
from btc_risk_agent.history import HistoryStore


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv_paths", type=Path, nargs="+", help="Extracted Kraken OHLCVT CSV files, preferably 5-minute")
    parser.add_argument("--venue", default="kraken")
    parser.add_argument("--pair", default="BTC-USD")
    parser.add_argument("--db", default="data/risk_history.db")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    points: List[Tuple[int, float, float]] = []
    for csv_path in args.csv_paths:
        with csv_path.open(newline="") as handle:
            reader = csv.reader(handle)
            for row in reader:
                if not row or not row[0].strip().isdigit():
                    continue
                points.append((int(row[0]), float(row[4]), float(row[6])))

    store = HistoryStore(args.db)
    rows = []
    points = sorted(set(points))
    final_index_by_day = {}
    for index, (timestamp, _, _) in enumerate(points):
        day = datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
        final_index_by_day[day] = index

    start_index = 0
    for day, end_index in sorted(final_index_by_day.items()):
        end_time = points[end_index][0]
        while start_index < end_index and points[start_index][0] < end_time - 24 * 60 * 60:
            start_index += 1
        window = points[start_index:end_index + 1]
        values = [close for _, close, _ in window]
        if len(values) < 2 or end_time - points[start_index][0] < 23 * 60 * 60:
            continue
        log_returns = [math.log(b / a) for a, b in zip(values, values[1:]) if a > 0 and b > 0]
        rv = math.sqrt(sum(value * value for value in log_returns)) * 100
        rows.append((args.venue, args.pair, day, "rv_24h_pct", rv, "kraken_ohlcvt"))
        volume_window = window[-288:]
        if all(b[0] - a[0] == 300 for a, b in zip(volume_window, volume_window[1:])):
            volume = sum_24h_volume([volume for _, _, volume in volume_window])
            if volume is not None:
                rows.append((args.venue, args.pair, day, "volume_24h", volume, "kraken_ohlcvt"))
    store.delete_source(args.venue, args.pair, "rv_24h_pct", "kraken_ohlcvt")
    store.delete_source(args.venue, args.pair, "volume_24h", "kraken_ohlcvt")
    store.upsert_many(rows)
    print(f"Imported {len(rows)} daily metric observations into {args.db}")


if __name__ == "__main__":
    main()
