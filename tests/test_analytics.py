from datetime import datetime, timezone

import pytest

from btc_risk_agent.analytics import max_drawdown, percentile_rank, realized_volatility, simulate_execution
from btc_risk_agent.models import AssessmentRequest, BookLevel, Candle, OrderBookSnapshot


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
