"""Offline half-life sensitivity comparisons for regime-aware baselines."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable, Sequence

from .regime import MarketRegime
from .regime_baseline import (
    BaselineStatistics,
    DatedVolatility,
    HistoryQuality,
    RegimeBaselineConfig,
    calculate_regime_aware_baseline,
)


@dataclass(frozen=True)
class HalfLifeComparison:
    half_life_days: float
    baseline: BaselineStatistics | None
    calculation_available: bool
    formal_adjustment_applied: bool
    research_only: bool
    fallback_reason: str | None


@dataclass(frozen=True)
class SensitivityResult:
    market_regime: MarketRegime
    raw_baseline: BaselineStatistics
    history_quality: HistoryQuality
    comparisons: tuple[HalfLifeComparison, ...]


def compare_half_lives(
    current_value: float,
    history: Iterable[DatedVolatility],
    as_of: date,
    market_regime: MarketRegime,
    half_lives: Sequence[float] = (14.0, 30.0, 60.0),
    minimum_samples: int = 30,
    minimum_effective_samples: float = 30.0,
    maximum_latest_age_days: int = 7,
    maximum_calendar_gap_days: int = 7,
) -> SensitivityResult:
    """Compare EWMA parameters without changing the supplied market regime.

    For non-flash regimes, EWMA values are calculated offline as research-only
    comparisons.  Only an already-detected flash crash can report a formal
    adjustment.  Each half-life uses the same dated history and quality rules.
    """
    history_points = list(history)
    raw_result = calculate_regime_aware_baseline(
        current_value,
        history_points,
        as_of,
        MarketRegime.NORMAL,
        RegimeBaselineConfig(
            half_life_days=30.0,
            minimum_samples=minimum_samples,
            minimum_effective_samples=minimum_effective_samples,
            maximum_latest_age_days=maximum_latest_age_days,
            maximum_calendar_gap_days=maximum_calendar_gap_days,
        ),
    )
    comparisons: list[HalfLifeComparison] = []
    for half_life in half_lives:
        experimental = calculate_regime_aware_baseline(
            current_value,
            history_points,
            as_of,
            MarketRegime.FLASH_CRASH,
            RegimeBaselineConfig(
                half_life_days=float(half_life),
                minimum_samples=minimum_samples,
                minimum_effective_samples=minimum_effective_samples,
                maximum_latest_age_days=maximum_latest_age_days,
                maximum_calendar_gap_days=maximum_calendar_gap_days,
            ),
        )
        available = (
            experimental.adjusted_baseline is not None
            and experimental.adjusted_baseline.z_score is not None
        )
        comparisons.append(
            HalfLifeComparison(
                half_life_days=float(half_life),
                baseline=experimental.adjusted_baseline,
                calculation_available=available,
                formal_adjustment_applied=(
                    market_regime == MarketRegime.FLASH_CRASH
                    and experimental.adjustment_applied
                ),
                research_only=market_regime != MarketRegime.FLASH_CRASH,
                fallback_reason=experimental.fallback_reason,
            )
        )
    return SensitivityResult(
        market_regime=market_regime,
        raw_baseline=raw_result.raw_baseline,
        history_quality=raw_result.history_quality,
        comparisons=tuple(comparisons),
    )
