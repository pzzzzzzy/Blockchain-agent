import math
import statistics
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from .models import AssessmentRequest, Candle, CandleSeries, OrderBookSnapshot, Side


DEFAULT_TAKER_FEE_PCT = {
    "coinbase": 0.60,
    "kraken": 0.80,
}


@dataclass
class ExecutionMetrics:
    mid_price: float
    best_price: float
    target_btc: float
    filled_btc: float
    vwap: Optional[float]
    spread_pct: float
    spread_cost_pct: float
    book_impact_pct: Optional[float]
    fee_pct: float
    total_cost_pct: Optional[float]
    coverage_ratio: float
    fee_is_estimated: bool


@dataclass
class CandleWindow:
    required_closes: int
    actual_closes: int
    actual_coverage_minutes: float
    is_continuous: bool
    reason: Optional[str]

    def detail(self, name: str) -> str:
        label = {"1h": "1 小时", "24h": "24 小时"}[name]
        if self.reason is None:
            return f"{label}波动窗口完整（{self.actual_closes} 个连续收盘价）"
        reason = {
            "no_closed_candles": "没有已收盘的 K 线",
            "unsupported_interval": "需要 5 分钟 K 线",
            "duplicate_timestamp": "存在重复收盘时间",
            "gap": "存在 K 线缺口或收盘时间未对齐",
            "missing_latest_close": "缺少评估时点最近一根应已收盘的 K 线",
            "insufficient_coverage": f"仅覆盖 {self.actual_coverage_minutes:g} 分钟",
            "invalid_close": "存在无效收盘价",
        }[self.reason]
        return (
            f"{label}波动无法评估：{reason}，"
            f"实有 {self.actual_closes} / 所需 {self.required_closes} 个收盘价"
        )


@dataclass
class VolatilityResult:
    metrics: Dict[str, Optional[float]]
    windows: Dict[str, CandleWindow]
    latest_close_time: Optional[datetime]


def simulate_execution(request: AssessmentRequest, book: OrderBookSnapshot) -> ExecutionMetrics:
    mid = book.mid
    base_asset = request.pair.split("-", 1)[0]
    target_btc = request.amount if request.amount_unit == base_asset else request.amount / mid
    levels = book.asks if request.side == Side.BUY else book.bids
    best = levels[0].price
    eligible = []
    for level in levels:
        if request.limit_price is not None:
            if request.side == Side.BUY and level.price > request.limit_price:
                break
            if request.side == Side.SELL and level.price < request.limit_price:
                break
        eligible.append(level)

    visible_btc = sum(x.quantity for x in eligible)
    coverage = visible_btc / target_btc if target_btc else 0.0
    remaining = target_btc
    filled = 0.0
    notional = 0.0
    for level in eligible:
        quantity = min(level.quantity, remaining)
        filled += quantity
        notional += quantity * level.price
        remaining -= quantity
        if remaining <= 1e-12:
            break

    vwap = notional / filled if filled else None
    spread_pct = (book.asks[0].price - book.bids[0].price) / mid * 100
    spread_cost = spread_pct / 2
    impact = None if vwap is None else abs(vwap - best) / mid * 100
    fee_is_estimated = request.trading_fee_pct is None
    fee = (
        request.trading_fee_pct
        if request.trading_fee_pct is not None
        else DEFAULT_TAKER_FEE_PCT[request.venue.value]
    )
    total = None if impact is None else spread_cost + impact + fee
    return ExecutionMetrics(
        mid_price=mid,
        best_price=best,
        target_btc=target_btc,
        filled_btc=filled,
        vwap=vwap,
        spread_pct=spread_pct,
        spread_cost_pct=spread_cost,
        book_impact_pct=impact,
        fee_pct=fee,
        total_cost_pct=total,
        coverage_ratio=coverage,
        fee_is_estimated=fee_is_estimated,
    )


_FIVE_MINUTES = timedelta(minutes=5)
_MIN_OBSERVED_DAILY_BARS = math.ceil(288 * 0.95)


def _check_window(
    closed: List[Tuple[datetime, Candle]], end: datetime, minutes: int, interval_seconds: int,
) -> Tuple[List[Candle], CandleWindow]:
    start = end - timedelta(minutes=minutes)
    window = [(time, candle) for time, candle in closed if start <= time <= end]
    times = [time for time, _ in window]
    candles = [candle for _, candle in window]
    required = minutes // 5 + 1
    coverage = (times[-1] - times[0]).total_seconds() / 60 if times else 0.0
    aligned = all((time - start) % _FIVE_MINUTES == timedelta(0) for time in times)
    continuous = bool(times) and aligned and all(
        b - a == _FIVE_MINUTES for a, b in zip(times, times[1:])
    )

    reason = None
    if interval_seconds != 300:
        reason = "unsupported_interval"
    elif not closed:
        reason = "no_closed_candles"
    elif len(set(times)) != len(times):
        reason = "duplicate_timestamp"
    elif not times or times[-1] != end:
        reason = "missing_latest_close"
    elif not continuous:
        reason = "gap"
    elif len(times) != required:
        reason = "insufficient_coverage"
    elif any(not math.isfinite(candle.close) or candle.close <= 0 for candle in candles):
        reason = "invalid_close"

    return candles, CandleWindow(required, len(times), coverage, continuous, reason)


def realized_volatility(candles: List[Candle]) -> Optional[float]:
    if len(candles) < 2:
        return None
    returns = [math.log(b.close / a.close) for a, b in zip(candles, candles[1:]) if a.close > 0 and b.close > 0]
    if not returns:
        return None
    return math.sqrt(sum(value * value for value in returns)) * 100


def max_drawdown(candles: List[Candle]) -> Optional[float]:
    if not candles:
        return None
    peak = candles[0].close
    worst = 0.0
    for candle in candles:
        peak = max(peak, candle.close)
        drawdown = (candle.close - peak) / peak * 100
        worst = min(worst, drawdown)
    return abs(worst)


def sum_24h_volume(volumes: List[float]) -> Optional[float]:
    if len(volumes) != 288 or any(not math.isfinite(value) or value < 0 for value in volumes):
        return None
    return sum(volumes)


def volatility_metrics(series: CandleSeries, evaluated_at: datetime) -> VolatilityResult:
    interval = timedelta(seconds=series.interval_seconds)
    closed = [
        (candle.timestamp + interval, candle)
        for candle in sorted(series.candles, key=lambda candle: candle.timestamp)
        if candle.timestamp + interval <= evaluated_at
    ]
    epoch_seconds = int(evaluated_at.timestamp())
    end = datetime.fromtimestamp(epoch_seconds - epoch_seconds % 300, tz=timezone.utc)
    candles_1h, window_1h = _check_window(closed, end, 60, series.interval_seconds)
    candles_24h, window_24h = _check_window(closed, end, 1440, series.interval_seconds)
    # The first close anchors the first return. Only the following 288 bars contribute volume.
    volume_24h = (
        sum_24h_volume([candle.volume for candle in candles_24h[1:]])
        if window_24h.reason is None else None
    )
    latest_close = closed[-1][0] if closed else None
    drawdown_7d = None
    if latest_close is not None:
        recent = [candle for time, candle in closed if time >= latest_close - timedelta(days=7)]
        if all(math.isfinite(candle.close) and candle.close > 0 for candle in recent):
            drawdown_7d = max_drawdown(recent)
    return VolatilityResult(
        metrics={
            "rv_1h_pct": realized_volatility(candles_1h) if window_1h.reason is None else None,
            "rv_24h_pct": realized_volatility(candles_24h) if window_24h.reason is None else None,
            "volume_24h": volume_24h,
            "max_drawdown_24h_pct": max_drawdown(candles_24h) if window_24h.reason is None else None,
            "max_drawdown_7d_pct": drawdown_7d,
        },
        windows={"1h": window_1h, "24h": window_24h},
        latest_close_time=latest_close,
    )


def daily_24h_metrics(
    series: CandleSeries, *, fill_no_trade_intervals: bool = False
) -> Iterable[Tuple[date, float, Optional[float]]]:
    """Calculate the live 24h metrics for each complete UTC calendar day."""
    if series.interval_seconds != 300:
        raise ValueError("Daily baselines require 5-minute candles")

    by_time: Dict[datetime, Candle] = {}
    for candle in series.candles:
        timestamp = candle.timestamp
        if timestamp.microsecond or timestamp.timestamp() % 300:
            raise ValueError(f"Candle is off the 5-minute grid at {timestamp.isoformat()}")
        if timestamp in by_time and by_time[timestamp] != candle:
            raise ValueError(f"Conflicting candles at {timestamp.isoformat()}")
        by_time[timestamp] = candle

    for day in sorted({timestamp.astimezone(timezone.utc).date() for timestamp in by_time}):
        start = datetime.combine(day, time.min, tzinfo=timezone.utc)
        end = start + timedelta(days=1)
        anchor = start - _FIVE_MINUTES
        if end > series.fetched_at or anchor not in by_time or end - _FIVE_MINUTES not in by_time:
            continue
        daily_bars = [by_time.get(start + index * _FIVE_MINUTES) for index in range(288)]
        missing = daily_bars.count(None)
        if missing and (
            not fill_no_trade_intervals or len(daily_bars) - missing < _MIN_OBSERVED_DAILY_BARS
        ):
            continue
        candles = [by_time[anchor]]
        for index, candle in enumerate(daily_bars):
            if candle is None:
                timestamp = start + index * _FIVE_MINUTES
                close = candles[-1].close
                candle = Candle(timestamp=timestamp, open=close, high=close, low=close, close=close, volume=0)
            candles.append(candle)
        metrics = volatility_metrics(series.model_copy(update={"candles": candles}), end).metrics
        volatility = metrics["rv_24h_pct"]
        if volatility is not None:
            yield day, volatility, metrics["volume_24h"]


def percentile_rank(value: Optional[float], history: List[float]) -> Optional[float]:
    if value is None or not history:
        return None
    below_or_equal = sum(1 for item in history if item <= value)
    return below_or_equal / len(history) * 100


def relative_anomaly(
    value: Optional[float], history: List[float], min_samples: int = 30
) -> Dict[str, object]:
    """Describe how unusually high a current value is versus its own history.

    This is deliberately one-sided for risk metrics such as volatility: values
    below the historical mean are not treated as risk anomalies.  The caller
    can keep its existing decision thresholds while exposing the additional
    diagnostic fields in reports.
    """
    clean_history = [
        float(item)
        for item in history
        if isinstance(item, (int, float)) and math.isfinite(float(item))
    ]
    sample_size = len(clean_history)
    base = {
        "anomaly_sample_size": sample_size,
        "historical_mean": None,
        "historical_std": None,
        "z_score": None,
        "anomaly_level": "unknown",
        "historical_percentile": None,
    }
    if value is None or not math.isfinite(float(value)) or sample_size < min_samples:
        return base

    current = float(value)
    mean = statistics.mean(clean_history)
    std = statistics.stdev(clean_history) if sample_size > 1 else 0.0
    percentile = percentile_rank(current, clean_history)
    base.update(
        {
            "historical_mean": mean,
            "historical_std": std,
            "historical_percentile": percentile,
        }
    )

    # A flat historical series has no meaningful finite z-score.  Still report
    # an elevated value as anomalous instead of dividing by zero.
    if math.isclose(std, 0.0, abs_tol=1e-12):
        base["anomaly_level"] = "extreme" if current > mean else "normal"
        return base

    z_score = (current - mean) / std
    base["z_score"] = z_score
    if z_score >= 3:
        base["anomaly_level"] = "extreme"
    elif z_score >= 2:
        base["anomaly_level"] = "elevated"
    else:
        base["anomaly_level"] = "normal"
    return base


def log_relative_anomaly(
    value: Optional[float], history: List[float], min_samples: int = 30
) -> Dict[str, object]:
    """Calculate a relative anomaly after applying log(1 + value).

    Raw trading volume is strongly right-skewed: a few unusually active days
    can be orders of magnitude larger than ordinary days. The log transform
    makes its z-score suitable for a human-readable risk report while keeping
    the comparison within the same pair and venue.
    """
    logged_history = [
        math.log1p(float(item))
        for item in history
        if isinstance(item, (int, float))
        and math.isfinite(float(item))
        and float(item) >= 0
    ]
    logged_value = math.log1p(value) if value is not None and math.isfinite(value) and value >= 0 else None
    return relative_anomaly(logged_value, logged_history, min_samples)


def recent_block_interval_minutes(blocks: List[Dict]) -> Optional[float]:
    timestamps = []
    for block in blocks:
        value = block.get("timestamp")
        if value is not None:
            timestamps.append(float(value))
    timestamps.sort(reverse=True)
    if len(timestamps) < 2:
        return None
    intervals = [(a - b) / 60 for a, b in zip(timestamps, timestamps[1:]) if a >= b]
    return statistics.mean(intervals) if intervals else None
