#!/usr/bin/env python3
"""Download free Kraken quarterly 5-minute data and build all comparison baselines."""

import argparse
import io
from pathlib import Path

from btc_risk_agent.config import settings
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.kraken_history import archive_history_rows, read_candles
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quarters", nargs="+", default=["2026Q2", "2026Q3"])
    parser.add_argument("--pairs", nargs="+", default=DEFAULT_COMPARISON_PAIRS)
    parser.add_argument("--db", default=settings.history_db_path)
    args = parser.parse_args()
    requested = list(dict.fromkeys(pair.upper() for pair in args.pairs))
    unknown = sorted(set(requested) - set(MEMBERS))
    if unknown:
        parser.error(f"unsupported pairs: {', '.join(unknown)}")

    try:
        from remotezip import RemoteZip
    except ModuleNotFoundError:
        parser.error('the optional remotezip package is required to read quarterly ZIP files')

    rows = []
    for quarter in args.quarters:
        with RemoteZip(BASE_URL.format(quarter=quarter)) as archive:
            for pair in requested:
                payload = archive.read(MEMBERS[pair]).decode("utf-8")
                # Only the official archive documents that omitted bars mean
                # no trades. Keep quarters separate so an absent file is never filled.
                rows.extend(archive_history_rows(
                    read_candles(io.StringIO(payload)), "kraken", pair, fill_no_trade_intervals=True,
                ))
                print(f"Loaded {quarter} {MEMBERS[pair]}")

    store = HistoryStore(args.db)
    store.upsert_many(rows)
    for pair in requested:
        days = {day for _, row_pair, day, metric, _, _ in rows if row_pair == pair and metric == "rv_24h_pct"}
        if days:
            print(f"Imported {len(days)} complete UTC days for {pair}: {min(days)} to {max(days)}")
        else:
            print(f"No complete UTC days for {pair}")
    print(f"History database: {Path(args.db).resolve()}")


if __name__ == "__main__":
    main()
