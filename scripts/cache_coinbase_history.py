"""Download, repair, verify, and cache a bounded Coinbase candle history."""

import argparse
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from btc_risk_agent.historical_cache import (
    HistoricalClose,
    assess_coverage,
    contiguous_ranges,
    normalize_rows,
    utc_datetime,
    utc_iso,
    write_candle_cache,
)


COINBASE_URL_TEMPLATE = "https://api.exchange.coinbase.com/products/{pair}/candles"
MAX_CANDLES_PER_REQUEST = 300


def fetch_window(
    client: httpx.Client,
    url: str,
    start: datetime,
    end: datetime,
    granularity: int,
    retries: int,
) -> list[list[object]]:
    for attempt in range(1, retries + 1):
        try:
            response = client.get(
                url,
                params={
                    "granularity": granularity,
                    "start": utc_iso(start),
                    "end": utc_iso(end),
                },
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                raise RuntimeError(f"unexpected Coinbase response: {payload!r}")
            return payload
        except Exception as exc:
            if attempt == retries:
                raise RuntimeError(
                    f"failed Coinbase window {utc_iso(start)} to {utc_iso(end)}"
                ) from exc
            time.sleep(attempt)
    raise AssertionError("unreachable")


def fetch_initial_history(
    client: httpx.Client,
    url: str,
    start: datetime,
    end: datetime,
    granularity: int,
    retries: int,
) -> tuple[list[HistoricalClose], int, int]:
    # Use 299 intervals so an inclusive API endpoint cannot exceed 300 rows.
    chunk = timedelta(seconds=granularity * (MAX_CANDLES_PER_REQUEST - 1))
    cursor = start
    rows: list[list[object]] = []
    requests_made = 0
    while cursor < end:
        chunk_end = min(cursor + chunk, end)
        rows.extend(fetch_window(client, url, cursor, chunk_end, granularity, retries))
        requests_made += 1
        cursor = chunk_end
        time.sleep(0.11)
    points, rejected = normalize_rows(rows, start, end, granularity)
    return points, requests_made, rejected


def repair_missing_history(
    client: httpx.Client,
    url: str,
    points: list[HistoricalClose],
    start: datetime,
    end: datetime,
    granularity: int,
    retries: int,
    repair_passes: int,
) -> tuple[list[HistoricalClose], int, int]:
    by_timestamp = {point.timestamp: point for point in points}
    requests_made = 0
    rejected_total = 0
    for _repair_pass in range(repair_passes):
        _, missing = assess_coverage(by_timestamp.values(), start, end, granularity)
        if not missing:
            break
        before = len(by_timestamp)
        for range_start, range_end in contiguous_ranges(missing, granularity):
            rows = fetch_window(
                client,
                url,
                datetime.fromtimestamp(range_start, tz=timezone.utc),
                datetime.fromtimestamp(range_end, tz=timezone.utc),
                granularity,
                retries,
            )
            repaired, rejected = normalize_rows(rows, start, end, granularity)
            rejected_total += rejected
            requests_made += 1
            by_timestamp.update({point.timestamp: point for point in repaired})
            time.sleep(0.11)
        if len(by_timestamp) == before:
            break
    return sorted(by_timestamp.values(), key=lambda item: item.timestamp), requests_made, rejected_total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pair", default="BTC-USD")
    parser.add_argument("--start", default="2021-10-30T00:00:00Z")
    parser.add_argument("--end", default="2021-12-05T00:00:00Z")
    parser.add_argument("--granularity", type=int, default=300)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument("--repair-passes", type=int, default=3)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("outputs/history-cache/coinbase-btc-usd-20211030-20211205-5m.json"),
    )
    args = parser.parse_args()
    start = utc_datetime(args.start)
    end = utc_datetime(args.end)
    url = COINBASE_URL_TEMPLATE.format(pair=args.pair)

    with httpx.Client(
        headers={"User-Agent": "btc-risk-agent reproducible historical experiment"},
        timeout=30.0,
    ) as client:
        points, initial_requests, rejected = fetch_initial_history(
            client, url, start, end, args.granularity, args.retries
        )
        points, repair_requests, repair_rejected = repair_missing_history(
            client,
            url,
            points,
            start,
            end,
            args.granularity,
            args.retries,
            args.repair_passes,
        )

    coverage, _ = assess_coverage(points, start, end, args.granularity)
    record = write_candle_cache(
        args.output,
        points,
        start,
        end,
        args.granularity,
        source={
            "provider": "Coinbase Exchange REST",
            "url": url,
            "pair": args.pair,
            "initial_requests": initial_requests,
            "repair_requests": repair_requests,
            "rejected_api_rows": rejected + repair_rejected,
        },
    )
    print(f"Cache: {args.output.resolve()}")
    print(
        f"Coverage: {coverage.unique_valid_candles}/{coverage.expected_candles} "
        f"({coverage.coverage_pct:.5f}%) | missing={coverage.missing_candles}"
    )
    print(f"SHA-256: {record['points_sha256']}")
    if not coverage.complete:
        raise SystemExit("Cache remains incomplete; historical experiment is blocked.")


if __name__ == "__main__":
    main()
