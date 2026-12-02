import math
from datetime import date, timedelta

import pytest

from btc_risk_agent.regime import MarketRegime
from btc_risk_agent.regime_baseline import (
    DatedVolatility,
    RegimeBaselineConfig,
    calculate_regime_aware_baseline,
    ewma_statistics,
)


AS_OF = date(2026, 7, 1)


def history(count=40, *, end=AS_OF - timedelta(days=1), value_fn=None):
    value_fn = value_fn or (lambda index: 2.0 + index * 0.05)
    start = end - timedelta(days=count - 1)
    return [
        DatedVolatility(start + timedelta(days=index), value_fn(index))
        for index in range(count)
    ]


def test_normal_retains_original_baseline():
    result = calculate_regime_aware_baseline(5.0, history(), AS_OF, MarketRegime.NORMAL)

    assert result.adjustment_applied is False
    assert result.adjusted_baseline is None
    assert result.baseline_method == "equal_weight"
    assert result.raw_baseline.z_score is not None


def test_flash_crash_applies_calendar_ewma():
    result = calculate_regime_aware_baseline(6.8, history(), AS_OF, MarketRegime.FLASH_CRASH)

    assert result.adjustment_applied is True
    assert result.adjusted_baseline is not None
    assert result.baseline_method == "calendar_ewma_half_life_30d"
    assert result.adjusted_baseline.effective_sample_size >= 30
    assert result.market_regime == MarketRegime.FLASH_CRASH


def test_thin_liquidity_keeps_volatility_baseline_and_explains_limit():
    result = calculate_regime_aware_baseline(
        5.0, history(), AS_OF, MarketRegime.THIN_EXECUTION_LIQUIDITY
    )

    assert result.adjustment_applied is False
    assert result.adjusted_baseline is None
    assert result.fallback_reason == "historical_liquidity_baseline_unavailable"


def test_unknown_never_calculates_adjusted_baseline():
    result = calculate_regime_aware_baseline(5.0, history(), AS_OF, MarketRegime.UNKNOWN)

    assert result.adjustment_applied is False
    assert result.adjusted_baseline is None
    assert result.baseline_method == "no_adjustment_unknown_regime"


def test_ewma_uses_true_calendar_day_distance():
    points = [
        DatedVolatility(date(2026, 1, 1), 1.0),
        DatedVolatility(date(2026, 1, 31), 3.0),
    ]

    stats = ewma_statistics(4.0, points, half_life_days=30, minimum_effective_samples=1.1)

    # The older observation has half the newest observation's weight.
    assert stats.historical_mean == pytest.approx((1.0 * 0.5 + 3.0) / 1.5)
    assert stats.effective_sample_size == pytest.approx(1.8)


def test_history_gap_blocks_flash_adjustment():
    points = history(31, end=date(2026, 5, 31)) + history(9)

    result = calculate_regime_aware_baseline(6.8, points, AS_OF, MarketRegime.FLASH_CRASH)

    assert result.adjustment_applied is False
    assert result.history_quality.continuity_passed is False
    assert "history_gap_exceeds_limit" in result.fallback_reason


def test_insufficient_samples_falls_back_without_reliable_raw_result():
    result = calculate_regime_aware_baseline(
        6.8, history(29), AS_OF, MarketRegime.FLASH_CRASH
    )

    assert result.adjustment_applied is False
    assert result.raw_baseline.z_score is None
    assert result.raw_baseline.is_reliable is False
    assert "insufficient_history_samples" in result.fallback_reason


def test_stale_history_preserves_raw_number_but_marks_it_unreliable():
    stale = history(40, end=AS_OF - timedelta(days=13))

    result = calculate_regime_aware_baseline(6.8, stale, AS_OF, MarketRegime.FLASH_CRASH)

    assert result.raw_baseline.z_score is not None
    assert result.raw_baseline.is_reliable is False
    assert result.adjustment_applied is False
    assert "stale_history" in result.fallback_reason


def test_duplicate_dates_are_reported_and_block_adjustment():
    points = history()
    points.append(DatedVolatility(points[-1].day, 9.0))

    result = calculate_regime_aware_baseline(6.8, points, AS_OF, MarketRegime.FLASH_CRASH)

    assert result.history_quality.duplicate_dates == (points[-1].day.isoformat(),)
    assert result.adjustment_applied is False
    assert "duplicate_history_dates" in result.fallback_reason


def test_invalid_values_are_excluded_and_reported():
    points = history()
    points.append(DatedVolatility(AS_OF - timedelta(days=41), math.nan))

    result = calculate_regime_aware_baseline(6.8, points, AS_OF, MarketRegime.FLASH_CRASH)

    assert result.history_quality.invalid_samples == 1
    assert "invalid_history_values_excluded" in result.history_quality.warnings
    assert result.adjustment_applied is True


def test_zero_standard_deviation_prevents_z_score_and_adjustment():
    flat = history(value_fn=lambda _index: 2.0)

    result = calculate_regime_aware_baseline(6.8, flat, AS_OF, MarketRegime.FLASH_CRASH)

    assert result.raw_baseline.historical_std == 0
    assert result.raw_baseline.z_score is None
    assert result.adjustment_applied is False
    assert "raw_baseline_zero_std_or_unavailable" in result.fallback_reason


def test_same_day_and_future_values_are_excluded_to_prevent_lookahead():
    points = history()
    points.extend(
        [
            DatedVolatility(AS_OF, 100.0),
            DatedVolatility(AS_OF + timedelta(days=1), 200.0),
        ]
    )

    result = calculate_regime_aware_baseline(6.8, points, AS_OF, MarketRegime.FLASH_CRASH)
    reference = calculate_regime_aware_baseline(6.8, history(), AS_OF, MarketRegime.FLASH_CRASH)

    assert result.history_quality.excluded_same_or_future_samples == 2
    assert result.raw_baseline.historical_mean == reference.raw_baseline.historical_mean
    assert result.adjusted_baseline.historical_mean == reference.adjusted_baseline.historical_mean


def test_low_effective_sample_size_falls_back_even_with_enough_raw_samples():
    config = RegimeBaselineConfig(half_life_days=1.0)

    result = calculate_regime_aware_baseline(
        6.8, history(40), AS_OF, MarketRegime.FLASH_CRASH, config
    )

    assert result.adjusted_baseline is not None
    assert result.adjusted_baseline.effective_sample_size < 30
    assert result.adjustment_applied is False
    assert result.fallback_reason == "insufficient_ewma_effective_samples"


def test_configurable_freshness_threshold_can_accept_older_history():
    config = RegimeBaselineConfig(maximum_latest_age_days=14)
    stale_under_default = history(40, end=AS_OF - timedelta(days=13))

    result = calculate_regime_aware_baseline(
        6.8, stale_under_default, AS_OF, MarketRegime.FLASH_CRASH, config
    )

    assert result.history_quality.freshness_passed is True
    assert result.adjustment_applied is True
