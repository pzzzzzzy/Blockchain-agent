from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from btc_risk_agent.analytics import simulate_execution, volatility_metrics
from btc_risk_agent.models import (
    AssessmentRequest,
    BookLevel,
    Candle,
    CandleSeries,
    GateStatus,
    OrderBookSnapshot,
    MarketQuote,
    QuoteTimestampType,
)
from btc_risk_agent.quality import assess_quality, settings


NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def set_quote_thresholds(monkeypatch):
    monkeypatch.setattr("btc_risk_agent.quality.settings", replace(
        settings, cross_quote_max_age_seconds=5, cross_quote_max_skew_seconds=1,
        cross_source_deviation_pct=0.5,
    ))


def reference_quote(price=100, age=0):
    return MarketQuote(
        price=price, source="kraken", timestamp=NOW - timedelta(seconds=age),
        timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
    )


def fixtures(age_seconds=0, amount=100, candle_count=289):
    now = NOW
    book = OrderBookSnapshot(
        source="coinbase",
        pair="BTC-USD",
        bids=[BookLevel(price=99.9, quantity=10)],
        asks=[BookLevel(price=100.1, quantity=10)],
        source_time=now - timedelta(seconds=age_seconds),
        fetched_at=now,
    )
    candles = CandleSeries(
        source="coinbase",
        pair="BTC-USD",
        interval_seconds=300,
        candles=[
            Candle(timestamp=now - timedelta(minutes=5 * i), open=100, high=101, low=99, close=100, volume=1)
            for i in range(candle_count, 0, -1)
        ],
        fetched_at=now,
    )
    request = AssessmentRequest(side="buy", amount=amount, amount_unit="USD", venue="coinbase")
    return book, candles, simulate_execution(request, book)


def test_fresh_complete_evidence_passes_when_history_exists():
    book, candles, execution = fixtures()
    result = assess_quality(book, volatility_metrics(candles, NOW), execution, reference_quote(100.01), 90, None, False, evaluated_at=NOW)
    assert result.status == GateStatus.PASS


def test_insufficient_depth_fails_gate():
    book, candles, execution = fixtures(amount=1_000_000)
    result = assess_quality(book, volatility_metrics(candles, NOW), execution, reference_quote(), 90, None, False, evaluated_at=NOW)
    assert result.status == GateStatus.FAIL


def test_stale_book_fails_gate():
    book, candles, execution = fixtures(age_seconds=20)
    result = assess_quality(book, volatility_metrics(candles, NOW), execution, reference_quote(), 90, None, False, evaluated_at=NOW)
    assert result.status == GateStatus.FAIL


def test_incomplete_24h_window_does_not_invalidate_complete_1h_window():
    book, candles, execution = fixtures(candle_count=13)
    result = assess_quality(book, volatility_metrics(candles, NOW), execution, reference_quote(), 90, None, False, evaluated_at=NOW)
    checks = {check.name: check for check in result.checks}
    assert checks["candle_window_1h"].status == GateStatus.PASS
    assert checks["candle_window_24h"].status == GateStatus.DEGRADED
    assert checks["candle_window_24h"].observed == 60
    assert result.status == GateStatus.DEGRADED


@pytest.mark.parametrize(
    "primary_age,reference_age,price,failed_step,status,deviation",
    [
        (0, 0, 100, None, GateStatus.PASS, 0),
        (0, 1800, 100, "reference_age", GateStatus.DEGRADED, None),
        (1800, 0, 100, "primary_age", GateStatus.DEGRADED, None),
        (0, 2, 100, "time_skew", GateStatus.DEGRADED, None),
        (0, 0, 101, None, GateStatus.DEGRADED, 1),
        (0, 0, 103, None, GateStatus.FAIL, 3),
    ],
)
def test_cross_source_checks_follow_time_before_price(
    primary_age, reference_age, price, failed_step, status, deviation
):
    book, candles, execution = fixtures(age_seconds=primary_age)
    result = assess_quality(
        book, volatility_metrics(candles, NOW), execution,
        reference_quote(price, reference_age), 90, None, False, evaluated_at=NOW,
    )
    checks = {check.name: check for check in result.checks if check.name.startswith("cross_source")}
    expected_steps = ["cross_source_primary_age", "cross_source_reference_age"]
    if failed_step not in {"primary_age", "reference_age"}:
        expected_steps.append("cross_source_time_skew")
    assert list(checks) == expected_steps + ["cross_source"]
    assert checks["cross_source"].status == status
    assert checks["cross_source"].observed == deviation
    if failed_step:
        failed = checks[f"cross_source_{failed_step}"]
        assert failed.status == GateStatus.DEGRADED
        assert failed.detail in checks["cross_source"].detail
