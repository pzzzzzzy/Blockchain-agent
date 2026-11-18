from datetime import datetime, timezone

import pytest

from btc_risk_agent.analytics import (
    log_relative_anomaly,
    max_drawdown,
    percentile_rank,
    realized_volatility,
    relative_anomaly,
    simulate_execution,
    volatility_metrics,
)
from btc_risk_agent.models import AssessmentRequest, BookLevel, Candle, CandleSeries, OrderBookSnapshot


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


def test_relative_anomaly_reports_z_score_percentile_and_level():
    result = relative_anomaly(5, [1, 2, 3], min_samples=3)

    assert result["historical_mean"] == pytest.approx(2)
    assert result["historical_std"] == pytest.approx(1)
    assert result["historical_percentile"] == pytest.approx(100)
    assert result["z_score"] == pytest.approx(3)
    assert result["anomaly_level"] == "extreme"


def test_relative_anomaly_handles_insufficient_and_flat_history():
    insufficient = relative_anomaly(5, [1, 2], min_samples=3)
    assert insufficient["anomaly_level"] == "unknown"
    assert insufficient["z_score"] is None

    flat = relative_anomaly(2, [1, 1, 1], min_samples=3)
    assert flat["historical_std"] == 0
    assert flat["z_score"] is None
    assert flat["anomaly_level"] == "extreme"


def test_log_relative_anomaly_compresses_large_volume_gaps():
    history = [100, 120, 140, 160]
    raw = relative_anomaly(100_000, history, min_samples=4)
    logged = log_relative_anomaly(100_000, history, min_samples=4)

    assert logged["z_score"] is not None
    assert raw["z_score"] is not None
    assert abs(logged["z_score"]) < abs(raw["z_score"])


def test_volatility_metrics_includes_24h_volume():
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    series = CandleSeries(
        source="kraken",
        pair="BTC-USD",
        interval_seconds=300,
        candles=[
            Candle(timestamp=base, open=100, high=101, low=99, close=100, volume=2),
            Candle(timestamp=base.replace(minute=5), open=100, high=102, low=99, close=101, volume=3),
        ],
        fetched_at=base,
    )
    assert volatility_metrics(series)["volume_24h"] == 5
