from datetime import date, timedelta

from btc_risk_agent.baseline_sensitivity import compare_half_lives
from btc_risk_agent.regime import MarketRegime
from btc_risk_agent.regime_baseline import DatedVolatility


AS_OF = date(2026, 7, 1)


def history(count=80):
    start = AS_OF - timedelta(days=count)
    return [
        DatedVolatility(start + timedelta(days=index), 2.0 + index * 0.02 + (index % 4) * 0.05)
        for index in range(count)
    ]


def test_flash_crash_marks_available_half_lives_as_formal_adjustments():
    result = compare_half_lives(6.0, history(), AS_OF, MarketRegime.FLASH_CRASH)

    assert [item.half_life_days for item in result.comparisons] == [14, 30, 60]
    assert all(item.formal_adjustment_applied for item in result.comparisons)
    assert all(item.research_only is False for item in result.comparisons)


def test_normal_half_lives_are_research_only():
    result = compare_half_lives(3.0, history(), AS_OF, MarketRegime.NORMAL)

    assert all(item.formal_adjustment_applied is False for item in result.comparisons)
    assert all(item.research_only is True for item in result.comparisons)
    assert all(item.calculation_available for item in result.comparisons)


def test_short_half_life_can_fail_effective_sample_requirement():
    result = compare_half_lives(
        6.0,
        history(40),
        AS_OF,
        MarketRegime.FLASH_CRASH,
        half_lives=(1.0, 30.0),
    )

    one_day, thirty_day = result.comparisons
    assert one_day.formal_adjustment_applied is False
    assert one_day.fallback_reason == "insufficient_ewma_effective_samples"
    assert thirty_day.formal_adjustment_applied is True


def test_future_observations_do_not_change_any_baseline():
    base_history = history()
    with_future = base_history + [
        DatedVolatility(AS_OF, 100.0),
        DatedVolatility(AS_OF + timedelta(days=1), 200.0),
    ]

    expected = compare_half_lives(6.0, base_history, AS_OF, MarketRegime.FLASH_CRASH)
    actual = compare_half_lives(6.0, with_future, AS_OF, MarketRegime.FLASH_CRASH)

    assert actual.raw_baseline.historical_mean == expected.raw_baseline.historical_mean
    assert [item.baseline.z_score for item in actual.comparisons] == [
        item.baseline.z_score for item in expected.comparisons
    ]
