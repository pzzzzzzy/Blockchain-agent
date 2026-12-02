import json
from datetime import datetime, timezone

import pytest

from btc_risk_agent.historical_cache import (
    HistoricalClose,
    assess_coverage,
    contiguous_ranges,
    read_candle_cache,
    write_candle_cache,
)


START = datetime(2026, 1, 1, tzinfo=timezone.utc)
END = datetime(2026, 1, 1, 0, 20, tzinfo=timezone.utc)


def complete_points():
    return [
        HistoricalClose(int(START.timestamp()) + offset, 100.0 + offset / 300)
        for offset in (0, 300, 600, 900)
    ]


def test_complete_coverage_has_no_missing_candles():
    report, missing = assess_coverage(complete_points(), START, END, 300)

    assert report.expected_candles == 4
    assert report.coverage_pct == 100
    assert report.complete is True
    assert missing == []


def test_missing_and_duplicate_candles_are_reported():
    points = complete_points()
    points.pop(1)
    points.append(points[0])

    report, missing = assess_coverage(points, START, END, 300)

    assert report.missing_candles == 1
    assert report.duplicate_timestamps == 1
    assert report.complete is False
    assert missing == [int(START.timestamp()) + 300]


def test_contiguous_missing_ranges_are_half_open():
    start = int(START.timestamp())

    ranges = contiguous_ranges([start, start + 300, start + 900], 300)

    assert ranges == [(start, start + 600), (start + 900, start + 1200)]


def test_cache_round_trip_verifies_checksum_and_coverage(tmp_path):
    path = tmp_path / "cache.json"
    write_candle_cache(
        path,
        complete_points(),
        START,
        END,
        300,
        {"provider": "test"},
    )

    points, record = read_candle_cache(path)

    assert points == complete_points()
    assert record["coverage"]["complete"] is True
    assert len(record["points_sha256"]) == 64


def test_cache_tampering_is_detected(tmp_path):
    path = tmp_path / "cache.json"
    write_candle_cache(
        path,
        complete_points(),
        START,
        END,
        300,
        {"provider": "test"},
    )
    record = json.loads(path.read_text(encoding="utf-8"))
    record["points"][0][1] = 999.0
    path.write_text(json.dumps(record), encoding="utf-8")

    with pytest.raises(ValueError, match="checksum mismatch"):
        read_candle_cache(path)


def test_incomplete_cache_is_blocked_by_default(tmp_path):
    path = tmp_path / "cache.json"
    write_candle_cache(
        path,
        complete_points()[:-1],
        START,
        END,
        300,
        {"provider": "test"},
    )

    with pytest.raises(ValueError, match="incomplete"):
        read_candle_cache(path)

    points, record = read_candle_cache(path, require_complete=False)
    assert len(points) == 3
    assert record["coverage"]["missing_candles"] == 1
