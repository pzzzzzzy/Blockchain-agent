from datetime import datetime, timedelta, timezone

from btc_risk_agent.models import Candle, CandleSeries, GateStatus
from btc_risk_agent.regime import (
    MarketRegime,
    RegimeInputs,
    detect_market_regime,
    five_minute_return_pct,
)


def inputs(**overrides):
    values = {
        "return_5min_pct": -0.4,
        "volatility_z_score": 0.8,
        "coverage_ratio": 3.0,
        "spread_pct": 0.03,
        "book_impact_pct": 0.02,
        "data_quality": GateStatus.PASS,
    }
    values.update(overrides)
    return RegimeInputs(**values)


def test_normal_market_has_no_abnormal_signals():
    result = detect_market_regime(inputs())

    assert result.market_regime == MarketRegime.NORMAL
    assert result.triggered_signals == []


def test_flash_crash_requires_rapid_decline_and_abnormal_volatility():
    result = detect_market_regime(
        inputs(return_5min_pct=-3.1, volatility_z_score=2.1)
    )

    assert result.market_regime == MarketRegime.FLASH_CRASH
    assert result.triggered_signals == ["rapid_price_decline", "abnormal_volatility"]


def test_rapid_decline_without_abnormal_volatility_is_not_flash_crash():
    result = detect_market_regime(inputs(return_5min_pct=-4.0, volatility_z_score=1.9))

    assert result.market_regime == MarketRegime.NORMAL
    assert result.triggered_signals == ["rapid_price_decline"]


def test_thin_execution_liquidity_for_insufficient_coverage():
    result = detect_market_regime(inputs(coverage_ratio=1.1))

    assert result.market_regime == MarketRegime.THIN_EXECUTION_LIQUIDITY
    assert result.triggered_signals == ["insufficient_orderbook_coverage"]


def test_flash_crash_keeps_lower_priority_liquidity_signals():
    result = detect_market_regime(
        inputs(return_5min_pct=-3.5, volatility_z_score=2.4, coverage_ratio=0.8, spread_pct=0.3)
    )

    assert result.market_regime == MarketRegime.FLASH_CRASH
    assert result.triggered_signals == [
        "rapid_price_decline",
        "abnormal_volatility",
        "insufficient_orderbook_coverage",
        "wide_spread",
    ]


def test_degraded_data_can_still_be_classified_when_core_metrics_exist():
    result = detect_market_regime(inputs(data_quality=GateStatus.DEGRADED))

    assert result.market_regime == MarketRegime.NORMAL
    assert result.triggered_signals == ["degraded_data_quality"]


def test_missing_critical_data_is_unknown():
    failed = detect_market_regime(inputs(critical_data_available=False))
    missing_price = detect_market_regime(inputs(return_5min_pct=None))
    missing_book = detect_market_regime(inputs(coverage_ratio=None))

    assert failed.market_regime == MarketRegime.UNKNOWN
    assert missing_price.market_regime == MarketRegime.UNKNOWN
    assert missing_book.market_regime == MarketRegime.UNKNOWN


def test_failed_noncritical_quality_check_can_still_show_thin_liquidity():
    result = detect_market_regime(
        inputs(data_quality=GateStatus.FAIL, coverage_ratio=0.8)
    )

    assert result.market_regime == MarketRegime.THIN_EXECUTION_LIQUIDITY
    assert result.triggered_signals == [
        "insufficient_orderbook_coverage",
        "failed_noncritical_quality_check",
    ]


def test_five_minute_return_uses_only_consecutive_completed_candles():
    start = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    series = CandleSeries(
        source="test",
        pair="BTC-USD",
        interval_seconds=300,
        fetched_at=start + timedelta(minutes=11),
        candles=[
            Candle(timestamp=start, open=100, high=101, low=99, close=100, volume=1),
            Candle(timestamp=start + timedelta(minutes=5), open=100, high=102, low=99, close=102, volume=1),
            # This candle is still open at evaluated_at and must not be used.
            Candle(timestamp=start + timedelta(minutes=10), open=102, high=103, low=90, close=91, volume=1),
        ],
    )

    result = five_minute_return_pct(series, start + timedelta(minutes=11))

    assert result == 2.0
