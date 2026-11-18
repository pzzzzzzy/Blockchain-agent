from datetime import datetime, timedelta, timezone

import pytest

from btc_risk_agent.analytics import max_drawdown, percentile_rank, realized_volatility, simulate_execution, volatility_metrics
from btc_risk_agent.models import AssessmentRequest, BookLevel, Candle, CandleSeries, OrderBookSnapshot


EVALUATED_AT = datetime(2026, 1, 2, 12, 2, tzinfo=timezone.utc)


def flat_series(count):
    last_open = EVALUATED_AT.replace(minute=0) - timedelta(minutes=5)
    return CandleSeries(
        source="coinbase",
        pair="BTC-USD",
        interval_seconds=300,
        candles=[
            Candle(
                timestamp=last_open - timedelta(minutes=5 * i),
                open=100, high=100, low=100, close=100, volume=1,
            )
            for i in reversed(range(count))
        ],
        fetched_at=EVALUATED_AT,
    )


def book(bids=None, asks=None):
    now = datetime.now(timezone.utc)
    return OrderBookSnapshot(
        source="coinbase",
        pair="BTC-USD",
        bids=bids or [BookLevel(price=99, quantity=5)],
        asks=asks or [BookLevel(price=101, quantity=1), BookLevel(price=102, quantity=2)],
        source_time=now,
        fetched_at=now,
    )


def test_market_buy_vwap_and_cost_decomposition():
    request = AssessmentRequest(
        side="buy", amount=202, amount_unit="USD", venue="coinbase", trading_fee_pct=0.1
    )
    result = simulate_execution(request, book())
    assert result.target_btc == pytest.approx(2.02)
    assert result.filled_btc == pytest.approx(2.02)
    assert result.vwap == pytest.approx((101 + 1.02 * 102) / 2.02)
    assert result.spread_cost_pct == pytest.approx(1.0)
    assert result.total_cost_pct == pytest.approx(
        result.spread_cost_pct + result.book_impact_pct + 0.1
    )


def test_depth_shortfall_is_not_extrapolated():
    request = AssessmentRequest(side="buy", amount=10, amount_unit="BTC", venue="coinbase")
    result = simulate_execution(request, book())
    assert result.filled_btc == 3
    assert result.coverage_ratio == pytest.approx(0.3)


def test_limit_order_only_uses_eligible_levels():
    request = AssessmentRequest(
        side="buy",
        amount=2,
        amount_unit="BTC",
        venue="coinbase",
        order_type="limit",
        limit_price=101,
    )
    result = simulate_execution(request, book())
    assert result.filled_btc == 1
    assert result.coverage_ratio == pytest.approx(0.5)


def test_volatility_drawdown_and_percentile():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    candles = [
        Candle(timestamp=base, open=100, high=100, low=100, close=100, volume=1),
        Candle(timestamp=base, open=100, high=110, low=100, close=110, volume=1),
        Candle(timestamp=base, open=110, high=110, low=88, close=88, volume=1),
    ]
    assert realized_volatility(candles) > 0
    assert max_drawdown(candles) == pytest.approx(20)
    assert percentile_rank(3, [1, 2, 3, 4]) == 75


def test_complete_flat_windows_return_measured_zero():
    result = volatility_metrics(flat_series(289), EVALUATED_AT)
    assert result.metrics["rv_1h_pct"] == 0
    assert result.metrics["rv_24h_pct"] == 0
    assert result.windows["1h"].actual_closes == 13
    assert result.windows["24h"].actual_closes == 289
    assert result.windows["24h"].actual_coverage_minutes == 1440
    assert result.windows["24h"].reason is None


def test_five_minute_span_cannot_support_either_window():
    result = volatility_metrics(flat_series(2), EVALUATED_AT)
    assert result.metrics["rv_1h_pct"] is None
    assert result.metrics["rv_24h_pct"] is None
    assert result.windows["24h"].actual_coverage_minutes == 5
    assert result.windows["24h"].reason == "insufficient_coverage"


@pytest.mark.parametrize("duplicate", [False, True])
def test_older_gap_or_duplicate_only_invalidates_the_long_window(duplicate):
    series = flat_series(289)
    if duplicate:
        series.candles.insert(50, series.candles[50])
    else:
        del series.candles[50]
    result = volatility_metrics(series, EVALUATED_AT)
    assert result.metrics["rv_1h_pct"] == 0
    assert result.metrics["rv_24h_pct"] is None
    assert result.windows["24h"].actual_coverage_minutes == 1440
    assert result.windows["24h"].reason == ("duplicate_timestamp" if duplicate else "gap")


def test_complete_but_older_data_does_not_slide_the_window_back():
    series = flat_series(290)
    series.candles.pop()
    result = volatility_metrics(series, EVALUATED_AT)
    assert result.metrics["rv_1h_pct"] is None
    assert result.metrics["rv_24h_pct"] is None
    assert result.windows["24h"].reason == "missing_latest_close"
