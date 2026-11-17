from datetime import datetime, timezone
from typing import Optional

from .analytics import ExecutionMetrics
from .config import settings
from .models import (
    CandleSeries,
    ChainSnapshot,
    GateStatus,
    OrderBookSnapshot,
    QualityResult,
    SourceCheck,
)


_ORDER = {GateStatus.PASS: 0, GateStatus.DEGRADED: 1, GateStatus.FAIL: 2}


def assess_quality(
    book: OrderBookSnapshot,
    candles: CandleSeries,
    execution: ExecutionMetrics,
    cross_mid: Optional[float],
    history_days: int,
    chain: Optional[ChainSnapshot],
    chain_required: bool,
    chain_supported: bool = True,
) -> QualityResult:
    now = datetime.now(timezone.utc)
    checks = []

    book_age = max(0.0, (now - book.source_time).total_seconds())
    if book_age <= settings.book_max_age_seconds:
        status = GateStatus.PASS
    elif book_age <= 10:
        status = GateStatus.DEGRADED
    else:
        status = GateStatus.FAIL
    checks.append(SourceCheck(
        name="order_book_age",
        status=status,
        detail=f"订单簿年龄 {book_age:.2f} 秒",
        observed=book_age,
        threshold=settings.book_max_age_seconds,
    ))

    if execution.coverage_ratio >= settings.book_min_coverage_ratio:
        status = GateStatus.PASS
    elif execution.coverage_ratio >= 1:
        status = GateStatus.DEGRADED
    else:
        status = GateStatus.FAIL
    checks.append(SourceCheck(
        name="order_book_coverage",
        status=status,
        detail=f"订单簿覆盖目标金额的 {execution.coverage_ratio:.2f} 倍",
        observed=execution.coverage_ratio,
        threshold=settings.book_min_coverage_ratio,
    ))

    if not candles.candles:
        candle_age = float("inf")
        status = GateStatus.FAIL
    else:
        candle_age = max(0.0, (now - candles.candles[-1].timestamp).total_seconds())
        status = GateStatus.PASS if candle_age <= candles.interval_seconds else (
            GateStatus.DEGRADED if candle_age <= 2 * candles.interval_seconds else GateStatus.FAIL
        )
    checks.append(SourceCheck(
        name="candle_age",
        status=status,
        detail=f"最新K线年龄 {candle_age:.0f} 秒",
        observed=candle_age,
        threshold=2 * candles.interval_seconds,
    ))

    if cross_mid is None:
        checks.append(SourceCheck(
            name="cross_source",
            status=GateStatus.DEGRADED,
            detail="跨源中间价不可用",
        ))
    else:
        deviation = abs(book.mid - cross_mid) / book.mid * 100
        status = GateStatus.PASS if deviation <= settings.cross_source_deviation_pct else (
            GateStatus.DEGRADED if deviation <= 3 * settings.cross_source_deviation_pct else GateStatus.FAIL
        )
        checks.append(SourceCheck(
            name="cross_source",
            status=status,
            detail=f"跨源中间价偏差 {deviation:.4f}%",
            observed=deviation,
            threshold=settings.cross_source_deviation_pct,
        ))

    history_status = GateStatus.PASS if history_days >= settings.min_history_days else GateStatus.DEGRADED
    checks.append(SourceCheck(
        name="historical_baseline",
        status=history_status,
        detail=f"本地历史基线包含 {history_days} 天",
        observed=float(history_days),
        threshold=float(settings.min_history_days),
    ))

    if chain_required:
        if not chain_supported:
            chain_status = GateStatus.FAIL
            detail = "该资产原生链数据适配器尚未接入"
            age = None
        elif chain is None:
            chain_status = GateStatus.FAIL
            detail = "链上数据源不可用"
            age = None
        else:
            age = max(0.0, (now - chain.fetched_at).total_seconds())
            chain_status = GateStatus.PASS if age <= settings.chain_max_age_seconds else GateStatus.FAIL
            detail = f"链上数据年龄 {age:.2f} 秒"
        checks.append(SourceCheck(
            name="chain_data",
            status=chain_status,
            detail=detail,
            observed=age,
            threshold=settings.chain_max_age_seconds,
        ))

    overall = max((check.status for check in checks), key=lambda x: _ORDER[x])
    penalty = sum(0.12 if c.status == GateStatus.DEGRADED else 0.35 if c.status == GateStatus.FAIL else 0 for c in checks)
    confidence = max(0.0, min(1.0, 0.98 - penalty))
    return QualityResult(status=overall, confidence=confidence, checks=checks)
