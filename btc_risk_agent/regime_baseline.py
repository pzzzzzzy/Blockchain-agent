"""Independent regime-aware volatility baselines.

This V2 module is deliberately not wired into the risk score, quality gate, or
market-regime detector.  It preserves the original equal-weight baseline and
adds a calendar-time EWMA baseline only as a supplemental diagnostic for an
already-detected flash-crash regime.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Optional, Sequence

from .regime import MarketRegime


@dataclass(frozen=True)
class DatedVolatility:
    """One daily 24-hour realized-volatility observation."""

    day: date
    value: float


@dataclass(frozen=True)
class RegimeBaselineConfig:
    """Experimental V2.2 thresholds, intentionally configurable.

    Seven calendar days is used as the initial freshness/gap tolerance because
    crypto trades every day: a longer absence represents a material hole in a
    daily baseline.  These are operational safeguards, not validated optimums.
    """

    half_life_days: float = 30.0
    minimum_samples: int = 30
    minimum_effective_samples: float = 30.0
    maximum_latest_age_days: int = 7
    maximum_calendar_gap_days: int = 7

    def __post_init__(self) -> None:
        if self.half_life_days <= 0:
            raise ValueError("half_life_days must be positive")
        if self.minimum_samples < 2:
            raise ValueError("minimum_samples must be at least 2")
        if self.minimum_effective_samples <= 1:
            raise ValueError("minimum_effective_samples must be greater than 1")
        if self.maximum_latest_age_days < 0:
            raise ValueError("maximum_latest_age_days cannot be negative")
        if self.maximum_calendar_gap_days < 1:
            raise ValueError("maximum_calendar_gap_days must be at least 1")


@dataclass(frozen=True)
class HistoryQuality:
    input_samples: int
    eligible_samples: int
    invalid_samples: int
    excluded_same_or_future_samples: int
    duplicate_dates: tuple[str, ...]
    latest_history_day: Optional[str]
    latest_age_days: Optional[int]
    maximum_calendar_gap_days: Optional[int]
    sample_count_sufficient: bool
    freshness_passed: bool
    continuity_passed: bool
    duplicates_passed: bool
    raw_baseline_reliable: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class BaselineStatistics:
    method: str
    historical_mean: Optional[float]
    historical_std: Optional[float]
    z_score: Optional[float]
    sample_count: int
    effective_sample_size: Optional[float]
    is_reliable: bool


@dataclass(frozen=True)
class RegimeBaselineResult:
    market_regime: MarketRegime
    raw_baseline: BaselineStatistics
    adjusted_baseline: Optional[BaselineStatistics]
    baseline_method: str
    adjustment_applied: bool
    adjustment_reason: str
    fallback_reason: Optional[str]
    history_quality: HistoryQuality


def _finite_nonnegative(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and math.isfinite(float(value))
        and float(value) >= 0
    )


def _prepare_history(
    history: Iterable[DatedVolatility], as_of: date, config: RegimeBaselineConfig
) -> tuple[list[DatedVolatility], HistoryQuality]:
    points = list(history)
    eligible: list[DatedVolatility] = []
    invalid = 0
    excluded_same_or_future = 0

    for point in points:
        if point.day >= as_of:
            excluded_same_or_future += 1
            continue
        if not _finite_nonnegative(point.value):
            invalid += 1
            continue
        eligible.append(DatedVolatility(day=point.day, value=float(point.value)))

    eligible.sort(key=lambda item: item.day)
    date_counts: dict[date, int] = {}
    for point in eligible:
        date_counts[point.day] = date_counts.get(point.day, 0) + 1
    duplicates = tuple(
        day.isoformat() for day, count in sorted(date_counts.items()) if count > 1
    )
    unique_days = sorted(date_counts)
    intervals = [
        (current - previous).days
        for previous, current in zip(unique_days, unique_days[1:])
    ]
    maximum_gap = max(intervals) if intervals else None
    latest_day = unique_days[-1] if unique_days else None
    latest_age = (as_of - latest_day).days if latest_day is not None else None

    sample_ok = len(eligible) >= config.minimum_samples
    freshness_ok = (
        latest_age is not None and latest_age <= config.maximum_latest_age_days
    )
    continuity_ok = (
        maximum_gap is None or maximum_gap <= config.maximum_calendar_gap_days
    )
    duplicates_ok = not duplicates
    warnings: list[str] = []
    if not sample_ok:
        warnings.append("insufficient_history_samples")
    if not freshness_ok:
        warnings.append("stale_history")
    if not continuity_ok:
        warnings.append("history_gap_exceeds_limit")
    if not duplicates_ok:
        warnings.append("duplicate_history_dates")
    if invalid:
        warnings.append("invalid_history_values_excluded")
    if excluded_same_or_future:
        warnings.append("same_day_or_future_values_excluded")

    reliable = sample_ok and freshness_ok and continuity_ok and duplicates_ok
    return eligible, HistoryQuality(
        input_samples=len(points),
        eligible_samples=len(eligible),
        invalid_samples=invalid,
        excluded_same_or_future_samples=excluded_same_or_future,
        duplicate_dates=duplicates,
        latest_history_day=latest_day.isoformat() if latest_day is not None else None,
        latest_age_days=latest_age,
        maximum_calendar_gap_days=maximum_gap,
        sample_count_sufficient=sample_ok,
        freshness_passed=freshness_ok,
        continuity_passed=continuity_ok,
        duplicates_passed=duplicates_ok,
        raw_baseline_reliable=reliable,
        warnings=tuple(warnings),
    )


def _raw_statistics(
    current_value: float,
    points: Sequence[DatedVolatility],
    quality: HistoryQuality,
    config: RegimeBaselineConfig,
) -> BaselineStatistics:
    if len(points) < config.minimum_samples:
        return BaselineStatistics(
            method="equal_weight",
            historical_mean=None,
            historical_std=None,
            z_score=None,
            sample_count=len(points),
            effective_sample_size=float(len(points)),
            is_reliable=False,
        )

    values = [point.value for point in points]
    mean = statistics.mean(values)
    std = statistics.stdev(values)
    z_score = None if math.isclose(std, 0.0, abs_tol=1e-12) else (current_value - mean) / std
    return BaselineStatistics(
        method="equal_weight",
        historical_mean=mean,
        historical_std=std,
        z_score=z_score,
        sample_count=len(values),
        effective_sample_size=float(len(values)),
        is_reliable=quality.raw_baseline_reliable and z_score is not None,
    )


def ewma_statistics(
    current_value: float,
    points: Sequence[DatedVolatility],
    half_life_days: float,
    minimum_effective_samples: float = 30.0,
) -> BaselineStatistics:
    """Return a calendar-time EWMA baseline with unbiased weighted variance.

    The newest eligible date has weight 1 and an observation ``delta`` calendar
    days older has weight ``2 ** (-delta / half_life_days)``.  The effective
    sample size is ``sum(w)^2 / sum(w^2)``.  Weighted sample variance uses the
    unbiased denominator ``sum(w) - sum(w^2) / sum(w)``.
    """
    if not points:
        return BaselineStatistics(
            method=f"calendar_ewma_half_life_{half_life_days:g}d",
            historical_mean=None,
            historical_std=None,
            z_score=None,
            sample_count=0,
            effective_sample_size=0.0,
            is_reliable=False,
        )

    newest_day = max(point.day for point in points)
    weights = [
        2 ** (-((newest_day - point.day).days) / half_life_days)
        for point in points
    ]
    sum_weights = sum(weights)
    sum_squared_weights = sum(weight * weight for weight in weights)
    effective_n = sum_weights * sum_weights / sum_squared_weights
    mean = sum(weight * point.value for point, weight in zip(points, weights)) / sum_weights
    denominator = sum_weights - sum_squared_weights / sum_weights
    if denominator <= 0:
        std = 0.0
    else:
        variance = sum(
            weight * (point.value - mean) ** 2
            for point, weight in zip(points, weights)
        ) / denominator
        std = math.sqrt(max(0.0, variance))
    z_score = None if math.isclose(std, 0.0, abs_tol=1e-12) else (current_value - mean) / std
    reliable = effective_n >= minimum_effective_samples and z_score is not None
    return BaselineStatistics(
        method=f"calendar_ewma_half_life_{half_life_days:g}d",
        historical_mean=mean,
        historical_std=std,
        z_score=z_score,
        sample_count=len(points),
        effective_sample_size=effective_n,
        is_reliable=reliable,
    )


def calculate_regime_aware_baseline(
    current_value: float,
    history: Iterable[DatedVolatility],
    as_of: date,
    market_regime: MarketRegime,
    config: RegimeBaselineConfig = RegimeBaselineConfig(),
) -> RegimeBaselineResult:
    """Calculate raw and optional adjusted volatility baselines.

    ``market_regime`` is an input produced by the original/raw signal path.
    This function never reclassifies it, ensuring adjusted statistics cannot
    erase a pre-existing flash-crash alert.
    """
    if not _finite_nonnegative(current_value):
        raise ValueError("current_value must be finite and non-negative")

    prepared, quality = _prepare_history(history, as_of, config)
    raw = _raw_statistics(float(current_value), prepared, quality, config)

    if market_regime == MarketRegime.UNKNOWN:
        return RegimeBaselineResult(
            market_regime=market_regime,
            raw_baseline=raw,
            adjusted_baseline=None,
            baseline_method="no_adjustment_unknown_regime",
            adjustment_applied=False,
            adjustment_reason="Unknown market conditions disable dynamic adjustment.",
            fallback_reason="unknown_market_regime",
            history_quality=quality,
        )

    if market_regime == MarketRegime.NORMAL:
        return RegimeBaselineResult(
            market_regime=market_regime,
            raw_baseline=raw,
            adjusted_baseline=None,
            baseline_method="equal_weight",
            adjustment_applied=False,
            adjustment_reason="Normal conditions retain the original equal-weight baseline.",
            fallback_reason=None,
            history_quality=quality,
        )

    if market_regime == MarketRegime.THIN_EXECUTION_LIQUIDITY:
        return RegimeBaselineResult(
            market_regime=market_regime,
            raw_baseline=raw,
            adjusted_baseline=None,
            baseline_method="equal_weight",
            adjustment_applied=False,
            adjustment_reason="Volatility baseline is unchanged for execution-liquidity risk.",
            fallback_reason="historical_liquidity_baseline_unavailable",
            history_quality=quality,
        )

    blocking_reasons: list[str] = []
    if not quality.sample_count_sufficient:
        blocking_reasons.append("insufficient_history_samples")
    if not quality.freshness_passed:
        blocking_reasons.append("stale_history")
    if not quality.continuity_passed:
        blocking_reasons.append("history_gap_exceeds_limit")
    if not quality.duplicates_passed:
        blocking_reasons.append("duplicate_history_dates")
    if raw.z_score is None:
        blocking_reasons.append("raw_baseline_zero_std_or_unavailable")
    if blocking_reasons:
        return RegimeBaselineResult(
            market_regime=market_regime,
            raw_baseline=raw,
            adjusted_baseline=None,
            baseline_method="equal_weight_fallback",
            adjustment_applied=False,
            adjustment_reason="Flash-crash adjustment was requested but history quality failed.",
            fallback_reason=",".join(dict.fromkeys(blocking_reasons)),
            history_quality=quality,
        )

    adjusted = ewma_statistics(
        float(current_value),
        prepared,
        config.half_life_days,
        config.minimum_effective_samples,
    )
    if not adjusted.is_reliable:
        reason = (
            "ewma_zero_std"
            if adjusted.z_score is None
            else "insufficient_ewma_effective_samples"
        )
        return RegimeBaselineResult(
            market_regime=market_regime,
            raw_baseline=raw,
            adjusted_baseline=adjusted,
            baseline_method="equal_weight_fallback",
            adjustment_applied=False,
            adjustment_reason="EWMA was calculated but did not pass reliability checks.",
            fallback_reason=reason,
            history_quality=quality,
        )

    return RegimeBaselineResult(
        market_regime=market_regime,
        raw_baseline=raw,
        adjusted_baseline=adjusted,
        baseline_method=adjusted.method,
        adjustment_applied=True,
        adjustment_reason="Flash-crash context applies a recent-history-weighted volatility baseline.",
        fallback_reason=None,
        history_quality=quality,
    )
