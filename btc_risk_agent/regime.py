"""Independent, rule-based market-regime detection.

This V1 module deliberately doesn't calculate or modify the portfolio risk
score. It labels the current conditions for a *specified trade amount* so the
scoreing layer can consume the structured result later.
"""

import math
from datetime import datetime, timedelta
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional

from .models import CandleSeries, GateStatus


class MarketRegime(str, Enum):
    NORMAL = "normal"
    FLASH_CRASH = "flash_crash"
    THIN_EXECUTION_LIQUIDITY = "thin_execution_liquidity"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class RegimeThresholds:
    """Explicit V1 experimental thresholds, to be calibrated by backtesting."""

    flash_crash_return_5min_pct: float = -3.0
    flash_crash_volatility_z_score: float = 2.0
    minimum_coverage_ratio: float = 1.2
    maximum_spread_pct: float = 0.20
    maximum_book_impact_pct: float = 0.20


@dataclass(frozen=True)
class RegimeInputs:
    """Minimal inputs required for an explainable V1 market-state decision.

    ``coverage_ratio`` and ``book_impact_pct`` depend on the requested order
    amount. Therefore, thin_execution_liquidity means execution conditions are
    thin for this request; it doesn't claim that the entire market is illiquid.
    """

    return_5min_pct: Optional[float]
    volatility_z_score: Optional[float]
    coverage_ratio: Optional[float]
    spread_pct: Optional[float]
    book_impact_pct: Optional[float]
    data_quality: GateStatus = GateStatus.PASS
    critical_data_available: bool = True


@dataclass(frozen=True)
class RegimeResult:
    market_regime: MarketRegime
    triggered_signals: List[str]
    reason: str
    key_metrics: dict[str, Optional[float]]


def _is_finite(value: Optional[float]) -> bool:
    return value is not None and math.isfinite(value)


def five_minute_return_pct(series: CandleSeries, evaluated_at: datetime) -> Optional[float]:
    """Return the latest completed five-minute close-to-close price change.

    Only completed, consecutive 5-minute candles are used.  This prevents an
    in-progress candle from creating a false rapid-decline signal.
    """
    if series.interval_seconds != 300:
        return None
    interval = timedelta(seconds=series.interval_seconds)
    closed = sorted(
        (candle for candle in series.candles if candle.timestamp + interval <= evaluated_at),
        key=lambda candle: candle.timestamp,
    )
    if len(closed) < 2:
        return None
    previous, current = closed[-2:]
    if current.timestamp - previous.timestamp != interval or previous.close <= 0:
        return None
    return (current.close - previous.close) / previous.close * 100


def detect_market_regime(
    inputs: RegimeInputs, thresholds: RegimeThresholds = RegimeThresholds()
) -> RegimeResult:
    """Classify current conditions without changing the overall risk score.

    Priority is ``unknown > flash_crash > thin_execution_liquidity > normal``.
    All applicable signals are retained even when a higher-priority primary
    regime is selected. Volume is intentionally excluded in V1: it is an
    auxiliary signal in the current project and isn't required to detect a
    rapid price decline.
    """
    metrics = {
        "return_5min_pct": inputs.return_5min_pct,
        "volatility_z_score": inputs.volatility_z_score,
        "coverage_ratio": inputs.coverage_ratio,
        "spread_pct": inputs.spread_pct,
        "book_impact_pct": inputs.book_impact_pct,
    }
    missing_price_signal = not (
        _is_finite(inputs.return_5min_pct) and _is_finite(inputs.volatility_z_score)
    )
    missing_book_signal = not (
        _is_finite(inputs.coverage_ratio) and _is_finite(inputs.spread_pct)
    )
    if not inputs.critical_data_available or missing_price_signal or missing_book_signal:
        signals = []
        if not inputs.critical_data_available:
            signals.append("critical_market_data_unavailable")
        if missing_price_signal:
            signals.append("missing_price_or_volatility_signal")
        if missing_book_signal:
            signals.append("missing_order_book_signal")
        return RegimeResult(
            market_regime=MarketRegime.UNKNOWN,
            triggered_signals=signals,
            reason="Critical market inputs are unavailable or untrustworthy.",
            key_metrics=metrics,
        )

    signals = []
    rapid_decline = inputs.return_5min_pct <= thresholds.flash_crash_return_5min_pct
    abnormal_volatility = inputs.volatility_z_score >= thresholds.flash_crash_volatility_z_score
    if rapid_decline:
        signals.append("rapid_price_decline")
    if abnormal_volatility:
        signals.append("abnormal_volatility")

    insufficient_coverage = inputs.coverage_ratio < thresholds.minimum_coverage_ratio
    wide_spread = inputs.spread_pct >= thresholds.maximum_spread_pct
    high_impact = (
        _is_finite(inputs.book_impact_pct)
        and inputs.book_impact_pct >= thresholds.maximum_book_impact_pct
    )
    if insufficient_coverage:
        signals.append("insufficient_orderbook_coverage")
    if wide_spread:
        signals.append("wide_spread")
    if high_impact:
        signals.append("high_orderbook_impact")
    if inputs.data_quality == GateStatus.DEGRADED:
        signals.append("degraded_data_quality")
    elif inputs.data_quality == GateStatus.FAIL:
        # A FAIL can be caused by insufficient order-book coverage, which is
        # itself a valid execution-liquidity signal rather than missing data.
        signals.append("failed_noncritical_quality_check")

    if rapid_decline and abnormal_volatility:
        return RegimeResult(
            market_regime=MarketRegime.FLASH_CRASH,
            triggered_signals=signals,
            reason="Rule-based flash-crash signal: rapid decline with abnormal volatility.",
            key_metrics=metrics,
        )
    if insufficient_coverage or wide_spread or high_impact:
        return RegimeResult(
            market_regime=MarketRegime.THIN_EXECUTION_LIQUIDITY,
            triggered_signals=signals,
            reason="Execution liquidity is thin for the specified trade amount.",
            key_metrics=metrics,
        )
    return RegimeResult(
        market_regime=MarketRegime.NORMAL,
        triggered_signals=signals,
        reason="No V1 market-regime rule was triggered.",
        key_metrics=metrics,
    )
