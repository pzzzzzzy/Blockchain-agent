#!/usr/bin/env python3
"""Range-download only the requested member from Kraken's free quarterly ZIPs."""

import argparse
from pathlib import Path

from remotezip import RemoteZip


BASE_URL = "https://assets.kraken.com/marketing/institutions/Kraken_OHLCVT_{quarter}.zip"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--quarters", nargs="+", default=["2026Q2", "2026Q3"])
    parser.add_argument("--member", default="XBTUSD_5.csv")
    parser.add_argument("--output-dir", type=Path, default=Path("data/kraken"))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for quarter in args.quarters:
        url = BASE_URL.format(quarter=quarter)
        destination = args.output_dir / f"{quarter}_{args.member}"
        with RemoteZip(url) as archive:
            info = archive.getinfo(args.member)
            payload = archive.read(args.member)
        destination.write_bytes(payload)
        print(
            f"Downloaded {args.member} from {quarter}: "
            f"{info.compress_size} compressed bytes -> {destination}"
        )


if __name__ == "__main__":
    main()
