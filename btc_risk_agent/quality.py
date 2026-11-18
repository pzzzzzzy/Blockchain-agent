from typing import Optional

from .analytics import ExecutionMetrics, VolatilityResult
from .config import settings
from .models import (
    ChainSnapshot,
    GateStatus,
    OrderBookSnapshot,
    QualityResult,
    SourceCheck,
    utcnow,
)


_ORDER = {GateStatus.PASS: 0, GateStatus.DEGRADED: 1, GateStatus.FAIL: 2}


def assess_quality(
    book: OrderBookSnapshot,
    volatility: VolatilityResult,
    execution: ExecutionMetrics,
    cross_mid: Optional[float],
    history_days: int,
    chain: Optional[ChainSnapshot],
    chain_required: bool,
    chain_supported: bool = True,
) -> QualityResult:
    now = utcnow()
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

    for name, window in volatility.windows.items():
        checks.append(SourceCheck(
            name=f"candle_window_{name}",
            status=GateStatus.PASS if window.reason is None else GateStatus.DEGRADED,
            detail=window.detail(name),
            observed=window.actual_coverage_minutes,
            threshold=(window.required_closes - 1) * 5,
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
