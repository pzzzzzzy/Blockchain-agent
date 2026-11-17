import math
import statistics
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, List, Optional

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


def _window(candles: List[Candle], minutes: int) -> List[Candle]:
    if not candles:
        return []
    cutoff = candles[-1].timestamp.timestamp() - minutes * 60
    return [c for c in candles if c.timestamp.timestamp() >= cutoff]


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


def volatility_metrics(series: CandleSeries) -> Dict[str, Optional[float]]:
    candles = series.candles
    return {
        "rv_1h_pct": realized_volatility(_window(candles, 60)),
        "rv_24h_pct": realized_volatility(_window(candles, 24 * 60)),
        "max_drawdown_24h_pct": max_drawdown(_window(candles, 24 * 60)),
        "max_drawdown_7d_pct": max_drawdown(_window(candles, 7 * 24 * 60)),
    }


def percentile_rank(value: Optional[float], history: List[float]) -> Optional[float]:
    if value is None or not history:
        return None
    below_or_equal = sum(1 for item in history if item <= value)
    return below_or_equal / len(history) * 100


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
