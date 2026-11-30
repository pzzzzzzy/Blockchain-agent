import math
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from .analytics import (
    ExecutionMetrics,
    VolatilityResult,
    log_relative_anomaly,
    recent_block_interval_minutes,
    relative_anomaly,
)
from .config import settings
from .models import (
    AssessmentRequest,
    ChainSnapshot,
    GateStatus,
    QualityResult,
    RiskFinding,
    RiskLevel,
)


def execution_finding(
    request: AssessmentRequest,
    metrics: ExecutionMetrics,
    data_time: datetime,
    confidence: float,
) -> RiskFinding:
    total = metrics.total_cost_pct
    if metrics.coverage_ratio < 1 or total is None:
        level = RiskLevel.HIGH
        summary = "当前可见订单簿无法覆盖目标金额，不能可靠估算完整成交成本。"
    elif total > request.max_total_cost_pct:
        level = RiskLevel.HIGH
        summary = f"预计综合成本 {total:.4f}% 超过用户上限 {request.max_total_cost_pct:.4f}%。"
    elif total > request.max_total_cost_pct * 0.75:
        level = RiskLevel.MEDIUM
        summary = f"预计综合成本 {total:.4f}% 接近用户上限。"
    else:
        level = RiskLevel.LOW
        summary = f"当前证据下预计综合成本 {total:.4f}%，未超过用户上限。"

    fee_note = "保守估算" if metrics.fee_is_estimated else "用户提供"
    return RiskFinding(
        category="execution",
        level=level,
        title="成交成本风险",
        summary=summary,
        metrics={
            "mid_price": round(metrics.mid_price, 8),
            "best_executable_price": round(metrics.best_price, 8),
            "target_base_quantity": round(metrics.target_btc, 8),
            "filled_base_quantity": round(metrics.filled_btc, 8),
            "vwap": round(metrics.vwap, 8) if metrics.vwap is not None else None,
            "spread_pct": round(metrics.spread_pct, 6),
            "spread_cost_pct": round(metrics.spread_cost_pct, 6),
            "book_impact_pct": round(metrics.book_impact_pct, 6) if metrics.book_impact_pct is not None else None,
            "trading_fee_pct": round(metrics.fee_pct, 6),
            "trading_fee_basis": fee_note,
            "total_cost_pct": round(total, 6) if total is not None else None,
            "coverage_ratio": round(metrics.coverage_ratio, 4),
        },
        threshold=f"综合成本≤{request.max_total_cost_pct:.4f}%，订单簿覆盖≥{settings.book_min_coverage_ratio:.2f}倍",
        source=[request.venue.value],
        data_time=data_time,
        recommendations=["优先使用限价单", "金额过大时拆分订单", "输入账户真实手续费档位以提高精度"],
        resolution_conditions=[
            f"预计综合成本降至 {request.max_total_cost_pct:.4f}% 以下",
            f"订单簿覆盖达到 {settings.book_min_coverage_ratio:.2f} 倍以上",
        ],
        confidence=confidence,
    )


def volatility_finding(
    request: AssessmentRequest,
    volatility: VolatilityResult,
    history: List[float],
    confidence: float,
    volume_history: Optional[List[float]] = None,
) -> RiskFinding:
    metrics = volatility.metrics
    history_days = len(history)
    min_history_days = settings.min_history_days
    history_sufficient = history_days >= min_history_days
    anomaly = relative_anomaly(
        metrics["rv_24h_pct"], history, min_history_days
    )
    volume_anomaly = log_relative_anomaly(
        metrics.get("volume_24h"), volume_history or [], min_history_days
    )
    percentile = anomaly["historical_percentile"]
    if percentile is None:
        level = RiskLevel.UNKNOWN
        summary = (
            f"历史样本不足，当前有 {history_days} 天有效历史样本，至少需要 {min_history_days} 天。"
            if not history_sufficient else ""
        )
    elif percentile >= settings.volatility_high_percentile:
        level = RiskLevel.HIGH
        summary = f"24小时实现波动率位于历史第 {percentile:.1f} 分位，属于高波动环境。"
    elif percentile >= settings.volatility_elevated_percentile:
        level = RiskLevel.MEDIUM
        summary = f"24小时实现波动率位于历史第 {percentile:.1f} 分位，波动偏高。"
    else:
        level = RiskLevel.LOW
        summary = f"24小时实现波动率位于历史第 {percentile:.1f} 分位，处于正常范围。"

    summary_parts = [summary] if summary else []
    summary_parts.extend(
        f"{window.detail(name)}。" for name, window in volatility.windows.items()
        if window.reason is not None
    )
    payload = {key: round(value, 6) if value is not None else None for key, value in metrics.items()}
    payload.update(
        {
            "historical_percentile": round(float(percentile), 2) if percentile is not None else None,
            "history_days": history_days,
            "historical_mean": round(float(anomaly["historical_mean"]), 6)
            if anomaly["historical_mean"] is not None
            else None,
            "historical_std": round(float(anomaly["historical_std"]), 6)
            if anomaly["historical_std"] is not None
            else None,
            "z_score": round(float(anomaly["z_score"]), 4)
            if anomaly["z_score"] is not None
            else None,
            "anomaly_level": anomaly["anomaly_level"],
            "anomaly_sample_size": anomaly["anomaly_sample_size"],
            "volume_historical_mean": round(float(volume_anomaly["historical_mean"]), 6)
            if volume_anomaly["historical_mean"] is not None
            else None,
            "volume_historical_std": round(float(volume_anomaly["historical_std"]), 6)
            if volume_anomaly["historical_std"] is not None
            else None,
            "volume_historical_percentile": round(float(volume_anomaly["historical_percentile"]), 2)
            if volume_anomaly["historical_percentile"] is not None
            else None,
            "volume_z_score": round(float(volume_anomaly["z_score"]), 4)
            if volume_anomaly["z_score"] is not None
            else None,
            "volume_anomaly_level": volume_anomaly["anomaly_level"],
            "volume_anomaly_sample_size": volume_anomaly["anomaly_sample_size"],
        }
    )
    return RiskFinding(
        category="volatility",
        level=level,
        title="市场波动风险",
        summary="".join(summary_parts),
        metrics=payload,
        threshold="P90以上为高波动，P75-P90为偏高，低于P75为正常",
        source=[request.venue.value, "local historical baseline"],
        data_time=volatility.latest_close_time,
        recommendations=["高波动时降低单笔金额", "避免把当前波动评级解释为价格方向预测"],
        resolution_conditions=["历史分位低于P75", f"同口径历史基线不少于{min_history_days}天"],
        confidence=confidence if percentile is not None else min(confidence, 0.45),
    )


def settlement_finding(
    request: AssessmentRequest,
    chain: Optional[ChainSnapshot],
    confidence: float,
) -> RiskFinding:
    now = datetime.now(timezone.utc)
    if not request.involves_onchain_transfer:
        return RiskFinding(
            category="settlement",
            level=RiskLevel.LOW,
            title="链上结算风险",
            summary="本次计划不涉及链上充值、提现或转账，链上手续费不计入交易成本。",
            metrics={"applicable": False},
            threshold="仅在涉及链上转账时评级",
            source=[],
            data_time=now,
            recommendations=[],
            resolution_conditions=[],
            confidence=1.0,
        )
    if request.pair.split("-", 1)[0] != "BTC":
        return RiskFinding(
            category="settlement",
            level=RiskLevel.UNKNOWN,
            title="链上结算风险",
            summary=f"{request.pair.split('-', 1)[0]} 链上结算数据适配器尚未接入，不能使用 BTC mempool 代替评级。",
            metrics={"applicable": True, "supported": False},
            threshold="必须使用该资产原生链的数据源",
            source=[],
            data_time=now,
            recommendations=["接入该资产原生链数据后再评估充值、提现或转账"],
            resolution_conditions=["原生链费用、积压和确认时间数据通过质量检查"],
            confidence=0.0,
        )
    if chain is None:
        return RiskFinding(
            category="settlement",
            level=RiskLevel.UNKNOWN,
            title="链上结算风险",
            summary="链上数据源不可用，无法判断当前确认成本与时间压力。",
            metrics={"applicable": True},
            threshold="链上数据年龄≤60秒",
            source=[],
            data_time=now,
            recommendations=["恢复链上数据后再评估"],
            resolution_conditions=["mempool.space或Blockstream恢复可用"],
            confidence=0.0,
        )

    backlog_blocks = chain.vsize / 1_000_000
    if backlog_blocks > 5:
        level = RiskLevel.HIGH
    elif backlog_blocks > 2:
        level = RiskLevel.MEDIUM
    else:
        level = RiskLevel.LOW
    target_blocks = None
    if request.expected_confirmation_minutes:
        target_blocks = max(1, math.ceil(request.expected_confirmation_minutes / 10))
        if target_blocks <= 1:
            suggested_fee = chain.fastest_fee
        elif target_blocks <= 3:
            suggested_fee = chain.half_hour_fee
        elif target_blocks <= 6:
            suggested_fee = chain.hour_fee
        else:
            suggested_fee = chain.economy_fee
    else:
        suggested_fee = chain.half_hour_fee
    interval = recent_block_interval_minutes(chain.recent_blocks)
    summary = (
        f"当前mempool约相当于 {backlog_blocks:.1f} 个区块；按建议费率，确认时间只能表达为概率区间。"
    )
    return RiskFinding(
        category="settlement",
        level=level,
        title="链上结算风险",
        summary=summary,
        metrics={
            "applicable": True,
            "mempool_count": chain.count,
            "mempool_vbytes": chain.vsize,
            "estimated_backlog_blocks": round(backlog_blocks, 2),
            "fastest_fee_sat_vb": chain.fastest_fee,
            "half_hour_fee_sat_vb": chain.half_hour_fee,
            "hour_fee_sat_vb": chain.hour_fee,
            "suggested_fee_sat_vb": suggested_fee,
            "target_blocks": target_blocks,
            "recent_average_block_interval_minutes": round(interval, 2) if interval is not None else None,
        },
        threshold="积压>5个区块为高，2-5个区块为中，≤2个区块为低",
        source=[chain.source],
        data_time=chain.fetched_at,
        recommendations=["根据目标区块数设置费率", "不要承诺固定分钟数内一定确认", "拥堵时延迟非紧急转账"],
        resolution_conditions=["预计积压降至2个区块以内"],
        confidence=confidence,
    )


def evidence_finding(gate: QualityResult, data_time: datetime) -> RiskFinding:
    if gate.status == GateStatus.PASS:
        level = RiskLevel.LOW
        summary = "核心证据通过质量闸门。"
    elif gate.status == GateStatus.DEGRADED:
        level = RiskLevel.MEDIUM
        summary = "可以进行有限判断，但部分证据不足，报告置信度已降低。"
    else:
        level = RiskLevel.HIGH
        summary = "核心证据未通过质量闸门，停止给出低风险结论。"
    return RiskFinding(
        category="evidence",
        level=level,
        title="数据与证据可靠性",
        summary=summary,
        metrics={"gate_status": gate.status.value, "checks": [c.model_dump(mode="json") for c in gate.checks]},
        threshold="核心数据PASS后方可输出完整评级",
        source=[],
        data_time=data_time,
        recommendations=["优先恢复失败的数据源", "不要将数据缺失解释为市场风险较低"],
        resolution_conditions=["所有核心质量检查恢复PASS"],
        confidence=gate.confidence,
    )


def overall_decision(gate: QualityResult, findings: List[RiskFinding]) -> Tuple[RiskLevel, str]:
    if gate.status == GateStatus.FAIL:
        return RiskLevel.UNKNOWN, "证据不足，暂时无法给出可靠风险评级。"
    actionable = [x for x in findings if x.category != "evidence"]
    if any(x.level == RiskLevel.HIGH for x in actionable):
        return RiskLevel.HIGH, "暂不建议按当前条件直接执行。"
    if any(x.level in {RiskLevel.MEDIUM, RiskLevel.UNKNOWN} for x in actionable) or gate.status == GateStatus.DEGRADED:
        return RiskLevel.MEDIUM, "建议调整交易条件或补齐证据后再执行。"
    return RiskLevel.LOW, "当前证据范围内风险可接受，但结论仅适用于本次请求的场所和时点。"
