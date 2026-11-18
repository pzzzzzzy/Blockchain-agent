from datetime import datetime
from typing import List, Optional

from .analytics import ExecutionMetrics, VolatilityResult
from .config import settings
from .models import (
    ChainSnapshot,
    GateStatus,
    MarketQuote,
    OrderBookSnapshot,
    QualityResult,
    QuoteTimestampType,
    SourceCheck,
)


_ORDER = {GateStatus.PASS: 0, GateStatus.DEGRADED: 1, GateStatus.FAIL: 2}


def cross_source_timing_checks(
    primary: MarketQuote, reference: Optional[MarketQuote], evaluated_at: datetime
) -> List[SourceCheck]:
    checks = []
    for role, label, quote in (("primary", "主", primary), ("reference", "参考", reference)):
        name = f"cross_source_{role}_age"
        if quote is None:
            checks.append(SourceCheck(name=name, status=GateStatus.DEGRADED, detail=f"{label}报价不可用"))
            continue
        age = (evaluated_at - quote.timestamp).total_seconds()
        threshold = settings.cross_quote_max_age_seconds
        time_label = (
            "本地接收时间" if quote.timestamp_type == QuoteTimestampType.LOCAL_RECEIPT else "交易所时间"
        )
        detail = (
            f"{label}报价 {quote.source} {quote.price:g}，{time_label} "
            f"{quote.timestamp.isoformat()}，年龄 {age:.2f} 秒"
        )
        if age < 0:
            detail += "，报价时间晚于评估时点"
        elif age > threshold:
            detail += "，报价过期"
        checks.append(SourceCheck(
            name=name,
            status=GateStatus.PASS if 0 <= age <= threshold else GateStatus.DEGRADED,
            detail=detail,
            observed=age,
            threshold=threshold,
        ))

    if reference is not None and all(check.status == GateStatus.PASS for check in checks):
        skew = abs((primary.timestamp - reference.timestamp).total_seconds())
        threshold = settings.cross_quote_max_skew_seconds
        detail = f"两份报价时间差 {skew:.2f} 秒"
        if skew > threshold:
            detail += "，报价不同步"
        checks.append(SourceCheck(
            name="cross_source_time_skew",
            status=GateStatus.PASS if skew <= threshold else GateStatus.DEGRADED,
            detail=detail,
            observed=skew,
            threshold=threshold,
        ))
    return checks


def assess_quality(
    book: OrderBookSnapshot,
    volatility: VolatilityResult,
    execution: ExecutionMetrics,
    reference_quote: Optional[MarketQuote],
    history_days: int,
    chain: Optional[ChainSnapshot],
    chain_required: bool,
    chain_supported: bool = True,
    *,
    evaluated_at: datetime,
) -> QualityResult:
    now = evaluated_at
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

    primary_quote = book.to_quote()
    timing_checks = cross_source_timing_checks(primary_quote, reference_quote, evaluated_at)
    timing_failures = [check.detail for check in timing_checks if check.status != GateStatus.PASS]
    if timing_failures:
        checks.append(SourceCheck(
            name="cross_source",
            status=GateStatus.DEGRADED,
            detail="未比较跨源价格：" + "；".join(timing_failures),
        ))
    else:
        deviation = abs(primary_quote.price - reference_quote.price) / primary_quote.price * 100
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
    # Timing diagnostics are already reflected in the aggregate cross-source penalty.
    cross_index = next(i for i, check in enumerate(checks) if check.name == "cross_source")
    checks[cross_index:cross_index] = timing_checks
    return QualityResult(status=overall, confidence=confidence, checks=checks)
