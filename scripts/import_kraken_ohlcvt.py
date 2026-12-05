#!/usr/bin/env python3
"""Import one extracted Kraken OHLCVT CSV into the local volatility baseline."""

import argparse
from pathlib import Path

from btc_risk_agent.config import settings
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.kraken_history import archive_history_rows, read_candles


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("csv_paths", type=Path, nargs="+", help="Extracted Kraken 5-minute OHLCVT CSV files")
    parser.add_argument("--venue", default="kraken")
    parser.add_argument("--pair", default="BTC-USD")
    parser.add_argument("--db", default=settings.history_db_path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    candles = []
    for csv_path in args.csv_paths:
        with csv_path.open(newline="", encoding="utf-8-sig") as handle:
            candles.extend(read_candles(handle))

    rows = list(archive_history_rows(candles, args.venue, args.pair.upper()))
    HistoryStore(args.db).upsert_many(rows)
    days = sum(row[3] == "rv_24h_pct" for row in rows)
    print(f"Imported {days} complete UTC days for {args.pair.upper()} into {args.db}")


if __name__ == "__main__":
    main()
