"""Deterministic historical-candle cache and completeness checks.

The cache stores normalized close observations, an inspectable coverage report,
and a SHA-256 checksum.  It is independent from live clients and risk scoring
so historical experiments can be reproduced without another API request.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Sequence


@dataclass(frozen=True)
class HistoricalClose:
    timestamp: int
    close: float


@dataclass(frozen=True)
class CandleCoverage:
    expected_candles: int
    input_candles: int
    unique_valid_candles: int
    duplicate_timestamps: int
    invalid_candles: int
    unexpected_timestamps: int
    missing_candles: int
    first_missing_utc: str | None
    last_missing_utc: str | None
    coverage_pct: float
    complete: bool


def utc_datetime(value: str | datetime) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def expected_timestamps(start: datetime, end: datetime, granularity: int) -> list[int]:
    start = utc_datetime(start)
    end = utc_datetime(end)
    if granularity <= 0:
        raise ValueError("granularity must be positive")
    if start >= end:
        raise ValueError("start must be earlier than end")
    start_ts = int(start.timestamp())
    end_ts = int(end.timestamp())
    if start_ts % granularity or end_ts % granularity:
        raise ValueError("start and end must align to granularity")
    return list(range(start_ts, end_ts, granularity))


def normalize_rows(
    rows: Iterable[Sequence[object]], start: datetime, end: datetime, granularity: int
) -> tuple[list[HistoricalClose], int]:
    """Normalize Coinbase-style rows and report malformed/out-of-window rows."""
    start_ts = int(utc_datetime(start).timestamp())
    end_ts = int(utc_datetime(end).timestamp())
    by_timestamp: dict[int, HistoricalClose] = {}
    rejected = 0
    for row in rows:
        try:
            timestamp = int(row[0])
            close = float(row[4])
        except (IndexError, TypeError, ValueError):
            rejected += 1
            continue
        if (
            timestamp < start_ts
            or timestamp >= end_ts
            or timestamp % granularity
            or not math.isfinite(close)
            or close <= 0
        ):
            rejected += 1
            continue
        by_timestamp[timestamp] = HistoricalClose(timestamp, close)
    return sorted(by_timestamp.values(), key=lambda item: item.timestamp), rejected


def assess_coverage(
    points: Iterable[HistoricalClose],
    start: datetime,
    end: datetime,
    granularity: int,
) -> tuple[CandleCoverage, list[int]]:
    expected = expected_timestamps(start, end, granularity)
    expected_set = set(expected)
    input_points = list(points)
    valid_by_timestamp: dict[int, HistoricalClose] = {}
    duplicate_count = 0
    invalid_count = 0
    unexpected_count = 0
    for point in input_points:
        if not math.isfinite(point.close) or point.close <= 0:
            invalid_count += 1
            continue
        if point.timestamp not in expected_set:
            unexpected_count += 1
            continue
        if point.timestamp in valid_by_timestamp:
            duplicate_count += 1
        valid_by_timestamp[point.timestamp] = point

    missing = sorted(expected_set.difference(valid_by_timestamp))
    actual = len(valid_by_timestamp)
    coverage_pct = actual / len(expected) * 100 if expected else 0.0

    def timestamp_iso(timestamp: int | None) -> str | None:
        if timestamp is None:
            return None
        return utc_iso(datetime.fromtimestamp(timestamp, tz=timezone.utc))

    report = CandleCoverage(
        expected_candles=len(expected),
        input_candles=len(input_points),
        unique_valid_candles=actual,
        duplicate_timestamps=duplicate_count,
        invalid_candles=invalid_count,
        unexpected_timestamps=unexpected_count,
        missing_candles=len(missing),
        first_missing_utc=timestamp_iso(missing[0] if missing else None),
        last_missing_utc=timestamp_iso(missing[-1] if missing else None),
        coverage_pct=coverage_pct,
        complete=(
            not missing
            and not duplicate_count
            and not invalid_count
            and not unexpected_count
        ),
    )
    return report, missing


def contiguous_ranges(timestamps: Iterable[int], granularity: int) -> list[tuple[int, int]]:
    """Return half-open ranges covering missing aligned timestamps."""
    ordered = sorted(set(timestamps))
    if not ordered:
        return []
    ranges: list[tuple[int, int]] = []
    range_start = ordered[0]
    previous = ordered[0]
    for timestamp in ordered[1:]:
        if timestamp != previous + granularity:
            ranges.append((range_start, previous + granularity))
            range_start = timestamp
        previous = timestamp
    ranges.append((range_start, previous + granularity))
    return ranges


def points_checksum(points: Iterable[HistoricalClose]) -> str:
    normalized = [[point.timestamp, point.close] for point in sorted(points, key=lambda item: item.timestamp)]
    payload = json.dumps(normalized, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def write_candle_cache(
    path: Path,
    points: Iterable[HistoricalClose],
    start: datetime,
    end: datetime,
    granularity: int,
    source: dict[str, object],
) -> dict[str, object]:
    normalized = sorted(points, key=lambda item: item.timestamp)
    coverage, _ = assess_coverage(normalized, start, end, granularity)
    record: dict[str, object] = {
        "schema_version": 1,
        "generated_at_utc": utc_iso(datetime.now(timezone.utc)),
        "source": source,
        "window": {
            "start_utc": utc_iso(utc_datetime(start)),
            "end_utc": utc_iso(utc_datetime(end)),
            "granularity_seconds": granularity,
        },
        "coverage": asdict(coverage),
        "points_sha256": points_checksum(normalized),
        "points": [[point.timestamp, point.close] for point in normalized],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return record


def read_candle_cache(path: Path, require_complete: bool = True) -> tuple[list[HistoricalClose], dict[str, object]]:
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("schema_version") != 1:
        raise ValueError("unsupported historical-cache schema")
    try:
        points = [HistoricalClose(int(row[0]), float(row[1])) for row in record["points"]]
        start = utc_datetime(record["window"]["start_utc"])
        end = utc_datetime(record["window"]["end_utc"])
        granularity = int(record["window"]["granularity_seconds"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("malformed historical cache") from exc
    actual_checksum = points_checksum(points)
    if actual_checksum != record.get("points_sha256"):
        raise ValueError("historical-cache checksum mismatch")
    coverage, _ = assess_coverage(points, start, end, granularity)
    if asdict(coverage) != record.get("coverage"):
        raise ValueError("historical-cache coverage metadata mismatch")
    if require_complete and not coverage.complete:
        raise ValueError(
            f"historical cache is incomplete: {coverage.missing_candles} candles missing"
        )
    return points, record


def rolling_rv_24h(
    points: Sequence[HistoricalClose], index: int, granularity: int = 300
) -> float | None:
    intervals = 24 * 60 * 60 // granularity
    if index < intervals:
        return None
    window = points[index - intervals:index + 1]
    if any(
        current.timestamp - previous.timestamp != granularity
        for previous, current in zip(window, window[1:])
    ):
        return None
    closes = [point.close for point in window]
    if any(not math.isfinite(close) or close <= 0 for close in closes):
        return None
    returns = [math.log(current / previous) for previous, current in zip(closes, closes[1:])]
    return math.sqrt(sum(value * value for value in returns)) * 100


def daily_rv_baseline(
    points: Sequence[HistoricalClose], granularity: int = 300
) -> list[tuple[date, float]]:
    final_index_by_day: dict[date, int] = {}
    for index, point in enumerate(points):
        close_day = datetime.fromtimestamp(
            point.timestamp + granularity, tz=timezone.utc
        ).date()
        final_index_by_day[close_day] = index
    observations: list[tuple[date, float]] = []
    for day, index in sorted(final_index_by_day.items()):
        value = rolling_rv_24h(points, index, granularity)
        if value is not None:
            observations.append((day, value))
    return observations
