from datetime import datetime, timedelta, timezone

from btc_risk_agent.analytics import simulate_execution
from btc_risk_agent.models import (
    AssessmentRequest,
    BookLevel,
    Candle,
    CandleSeries,
    GateStatus,
    OrderBookSnapshot,
)
from btc_risk_agent.quality import assess_quality


def fixtures(age_seconds=0, amount=100):
    now = datetime.now(timezone.utc)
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
        candles=[Candle(timestamp=now, open=100, high=101, low=99, close=100, volume=1)],
        fetched_at=now,
    )
    request = AssessmentRequest(side="buy", amount=amount, amount_unit="USD", venue="coinbase")
    return book, candles, simulate_execution(request, book)


def test_fresh_complete_evidence_passes_when_history_exists():
    book, candles, execution = fixtures()
    result = assess_quality(book, candles, execution, 100.01, 90, None, False)
    assert result.status == GateStatus.PASS


def test_insufficient_depth_fails_gate():
    book, candles, execution = fixtures(amount=1_000_000)
    result = assess_quality(book, candles, execution, 100, 90, None, False)
    assert result.status == GateStatus.FAIL


def test_stale_book_fails_gate():
    book, candles, execution = fixtures(age_seconds=20)
    result = assess_quality(book, candles, execution, 100, 90, None, False)
    assert result.status == GateStatus.FAIL
