"""Cross-pair scoring and self-contained comparison reports."""

from decimal import Decimal
from html import escape
from typing import Dict, List, Optional, Sequence, Tuple

from .models import (
    AssessmentResponse, BatchNarrative, GateStatus, PairComparison, RiskFinding,
    QualityResult, RiskLevel, ScoreContribution,
)


_LEVEL_SCORE = {
    RiskLevel.LOW: 25.0,
    RiskLevel.MEDIUM: 60.0,
    RiskLevel.HIGH: 90.0,
    RiskLevel.UNKNOWN: 80.0,
}
_LEVEL_ZH = {
    RiskLevel.LOW: "低",
    RiskLevel.MEDIUM: "中",
    RiskLevel.HIGH: "高",
    RiskLevel.UNKNOWN: "未知",
}
SCORE_COMPONENT_LABELS = {
    "execution": "成交成本",
    "volatility": "市场波动",
    "settlement": "链上结算",
    "evidence": "数据质量",
}
_REASON_ZH = {
    "cost_ratio": "综合成本相对成本上限",
    "insufficient_book_depth": "可见订单簿覆盖不足 1 倍",
    "execution_metrics_unavailable": "综合成本或订单簿覆盖率不可用",
    "historical_percentile": "同交易所、同交易对的历史波动分位",
    "volatility_window_incomplete": "24 小时 K 线窗口不完整",
    "history_insufficient": "有效历史样本不足",
    "percentile_unavailable": "历史波动分位不可用",
    "gate_floor": "采用质量闸门基础分",
    "confidence_penalty": "置信度惩罚高于闸门基础分",
    "evidence_unavailable": "缺少证据评估，按零置信度处理",
    "settlement_level": "按链上结算风险等级计分",
    "settlement_unknown": "链上结算风险等级未知",
}
_FAILED_ROW = "证据不足 · 总体风险未知"
_FAILED_BATCH = "本批次无可靠风险结论"
CONTRIBUTION_ROUNDING_NOTE = "贡献分按未舍入子分计算，显示值加总等于综合比较分。"

CONTRIBUTION_STYLES = """
.contribution-panel{margin-bottom:16px}
.contribution-panel h2{margin-top:0}
.contribution-legend{display:flex;flex-wrap:wrap;gap:8px 16px;padding:0;list-style:none}
.contribution-legend li{display:flex;align-items:center;gap:6px}
.contribution-legend span{width:10px;height:10px;padding:0;border-radius:2px}
.contribution-track{display:flex;height:14px;border-radius:99px;overflow:hidden;background:color-mix(in srgb,var(--muted) 18%,transparent)}
.contribution-track span{height:100%;flex-shrink:0;padding:0;border-radius:0}
.contribution-panel .execution{background:#2563eb}.contribution-panel .volatility{background:#ea580c}
.contribution-panel .settlement{background:#9333ea}.contribution-panel .evidence{background:#0d9488}
.score-row{padding:12px 0;border-top:1px solid var(--line)}
.score-heading,.score-scale{display:flex;justify-content:space-between;gap:8px;font-variant-numeric:tabular-nums}
.score-heading{margin-bottom:6px}
.score-scale{font-size:12px;color:var(--muted)}
.max-contribution{text-align:right}
.quality-status{margin-bottom:8px}.quality-status.fail{color:var(--red);font-weight:600}
.score-row details summary{cursor:pointer;width:fit-content}
.score-row details summary:focus-visible{outline:2px solid #2563eb;outline-offset:3px}
.score-row details ul{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));padding:0;gap:12px;list-style:none}
.score-row details li{padding:12px;border:1px solid var(--line);border-radius:8px;overflow-wrap:anywhere}
.score-row .sr-only{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
@media(max-width:850px){.score-row details ul{grid-template-columns:1fr}}
"""


def findings_by_category(assessment: AssessmentResponse) -> Dict[str, RiskFinding]:
    return {finding.category: finding for finding in assessment.findings}


def comparison_score(assessment: AssessmentResponse) -> float:
    """Return a conservative 0-100 comparison score; higher means riskier."""
    return score_comparison(assessment)[0]


def score_comparison(assessment: AssessmentResponse) -> Tuple[float, List[ScoreContribution]]:
    return score_findings(
        assessment.request.max_total_cost_pct, assessment.gate, assessment.findings
    )


def score_findings(
    limit: float, gate: QualityResult, risk_findings: List[RiskFinding]
) -> Tuple[float, List[ScoreContribution]]:
    findings = {finding.category: finding for finding in risk_findings}
    settlement = findings.get("settlement")
    settlement_applicable = bool(settlement and settlement.metrics.get("applicable"))
    weights = (
        {"execution": 0.35, "volatility": 0.30, "settlement": 0.20, "evidence": 0.15}
        if settlement_applicable
        else {"execution": 0.45, "volatility": 0.40, "evidence": 0.15}
    )
    execution = findings.get("execution")
    total_cost = execution.metrics.get("total_cost_pct") if execution else None
    coverage = execution.metrics.get("coverage_ratio") if execution else None
    if coverage is not None and coverage < 1:
        execution_score = 100.0
        execution_reason = "insufficient_book_depth"
    elif total_cost is None or coverage is None:
        execution_score = 100.0
        execution_reason = "execution_metrics_unavailable"
    else:
        execution_reason = "cost_ratio"
        ratio = float(total_cost) / limit
        execution_score = (
            min(100.0, ratio * 80.0)
            if ratio <= 1
            else min(100.0, 85.0 + (ratio - 1) * 60.0)
        )

    volatility = findings.get("volatility")
    percentile = volatility.metrics.get("historical_percentile") if volatility else None
    volatility_score = float(percentile) if percentile is not None else 80.0
    if percentile is not None:
        volatility_reason = "historical_percentile"
    elif volatility and volatility.metrics.get("rv_24h_pct") is None:
        volatility_reason = "volatility_window_incomplete"
    elif any(
        check.name == "historical_baseline" and check.status != GateStatus.PASS
        for check in gate.checks
    ):
        volatility_reason = "history_insufficient"
    else:
        volatility_reason = "percentile_unavailable"

    evidence = findings.get("evidence")
    gate_floor = {"PASS": 10.0, "DEGRADED": 60.0, "FAIL": 100.0}[
        gate.status.value
    ]
    penalty = (1.0 - (evidence.confidence if evidence else 0.0)) * 100.0
    evidence_score = max(gate_floor, penalty)
    if penalty <= gate_floor:
        evidence_reason = "gate_floor"
    else:
        evidence_reason = "confidence_penalty" if evidence else "evidence_unavailable"

    components = {
        "execution": (execution_score, execution_reason, execution_reason != "cost_ratio"),
        "volatility": (volatility_score, volatility_reason, percentile is None),
        "evidence": (evidence_score, evidence_reason, evidence_reason == "evidence_unavailable"),
    }
    if settlement_applicable and settlement:
        unknown = settlement.level == RiskLevel.UNKNOWN
        reason = "settlement_unknown" if unknown else "settlement_level"
        components["settlement"] = (_LEVEL_SCORE[settlement.level], reason, unknown)

    # Preserve the original floating-point total and use decimal arithmetic
    # for the allocation so equal remainders follow the dimension order.
    total = round(sum(components[key][0] * weight for key, weight in weights.items()), 2)
    raw_cents = {
        key: Decimal(str(components[key][0])) * Decimal(str(weight)) * 100
        for key, weight in weights.items()
    }
    cents = {key: int(value) for key, value in raw_cents.items()}
    remaining = round(total * 100) - sum(cents.values())
    priority = sorted(weights, key=lambda key: raw_cents[key] - cents[key], reverse=True)
    for key in priority[:remaining]:
        cents[key] += 1

    return total, [
        ScoreContribution(
            key=key, component_score=components[key][0], weight=weight,
            contribution_points=cents[key] / 100,
            basis="fallback" if components[key][2] else "calculated",
            reason_code=components[key][1],
        )
        for key, weight in weights.items()
    ]


def _metric(item: PairComparison, category: str, key: str) -> Optional[float]:
    return _finding_metric(findings_by_category(item.assessment).get(category), key)


def _finding_metric(finding: Optional[RiskFinding], key: str) -> Optional[float]:
    if not finding:
        return None
    value = finding.metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def is_rankable(assessment: AssessmentResponse) -> bool:
    return is_score_rankable(assessment.gate.status, assessment.overall_level)


def is_score_rankable(gate_status: GateStatus, overall_level: RiskLevel) -> bool:
    return gate_status != GateStatus.FAIL and overall_level != RiskLevel.UNKNOWN


def batch_score_summary(comparisons: List[PairComparison]) -> str:
    return ranked_score_summary([
        (item.pair, item.risk_score) for item in comparisons if is_rankable(item.assessment)
    ])


def ranked_score_summary(scores: Sequence[Tuple[str, float]]) -> str:
    if not scores:
        return f"{_FAILED_BATCH}。"
    low_pair, low_score = scores[0]
    if len(scores) == 1:
        return f"唯一可排名交易对：{low_pair}（{low_score:.2f}/100）。"
    high_pair, high_score = scores[-1]
    return f"最低比较分：{low_pair}（{low_score:.2f}/100）。最高比较分：{high_pair}（{high_score:.2f}/100）。"


def _largest_contribution(breakdown: List[ScoreContribution]) -> str:
    highest = max(part.contribution_points for part in breakdown)
    labels = "、".join(
        SCORE_COMPONENT_LABELS[part.key]
        for part in breakdown
        if part.contribution_points == highest
    )
    return f"最大贡献：{labels}（{highest:.2f} 分）"


def _quality_checks(item: PairComparison) -> List[str]:
    return [
        check.detail for check in item.assessment.gate.checks if check.status != GateStatus.PASS
    ]


def score_contribution_reason(part: ScoreContribution) -> str:
    reason = _REASON_ZH.get(part.reason_code, part.reason_code)
    return f"保守计分 · {reason}" if part.basis == "fallback" else reason


def _contribution_detail(item: PairComparison, part: ScoreContribution) -> str:
    finding = findings_by_category(item.assessment).get(part.key)
    return describe_contribution(
        part, finding, item.assessment.gate, item.assessment.request.max_total_cost_pct
    )


def describe_contribution(
    part: ScoreContribution,
    finding: Optional[RiskFinding],
    gate: QualityResult,
    max_total_cost_pct: float,
) -> str:
    reason = score_contribution_reason(part)

    if part.key == "execution":
        spread = _finding_metric(finding, "spread_cost_pct")
        impact = _finding_metric(finding, "book_impact_pct")
        slippage = spread + impact if spread is not None and impact is not None else None
        fee = _finding_metric(finding, "trading_fee_pct")
        fee_basis = finding.metrics.get("trading_fee_basis") if finding else None
        fee_label = _fmt(fee, "%", "不可用")
        if fee_basis:
            fee_label += f"（{fee_basis}）"
        return (
            f"{reason}。半边买卖价差 {_fmt(spread, '%', '不可用')}，"
            f"订单簿冲击 {_fmt(impact, '%', '不可用')}，估算滑点 {_fmt(slippage, '%', '不可用')}，"
            f"手续费 {fee_label}，预估综合成本 {_fmt(_finding_metric(finding, 'total_cost_pct'), '%', '不可用')}，"
            f"成本上限 {max_total_cost_pct:g}%，"
            f"覆盖率 {_fmt(_finding_metric(finding, 'coverage_ratio'), ' 倍', '不可用')}。"
        )
    if part.key == "volatility":
        rv24 = _finding_metric(finding, "rv_24h_pct")
        percentile = _finding_metric(finding, "historical_percentile")
        days = finding.metrics.get("history_days") if finding else None
        percentile_label = f"P{percentile:g}" if percentile is not None else "不可用"
        days_label = f"{days} 天" if days is not None else "不可用"
        detail = (
            f"{reason}。24 小时波动率 {_fmt(rv24, '%', '不可用')}，"
            f"历史分位 {percentile_label}，有效样本 {days_label}。"
        )
        return f"{detail}{finding.summary}" if finding and part.basis == "fallback" else detail
    if part.key == "settlement":
        level = _LEVEL_ZH[finding.level] if finding else "未知"
        return f"{reason}。结算等级 {level}。{finding.summary if finding else ''}"

    confidence = f"{finding.confidence:.2%}" if finding else "0%（缺失回退值）"
    checks = "；".join(check.detail for check in gate.checks if check.status != GateStatus.PASS)
    detail = f"{reason}。质量闸门 {gate.status.value}，证据置信度 {confidence}。"
    return f"{detail}触发检查：{checks}" if checks else detail


def _markdown_contributions(item: PairComparison) -> List[str]:
    if not item.score_breakdown:
        return ["- 贡献明细不可用", ""]
    lines = [
        f"- {_largest_contribution(item.score_breakdown)}",
        "",
        "| 维度 | 原始指标与计分依据 | 子分 | 权重 | 贡献分 |",
        "|---|---|---:|---:|---:|",
    ]
    for part in item.score_breakdown:
        detail = escape(_contribution_detail(item, part)).replace("|", r"\|")
        detail = " ".join(detail.splitlines())
        lines.append(
            f"| {SCORE_COMPONENT_LABELS[part.key]} | {detail} | {part.component_score:.2f} | "
            f"{part.weight:.0%} | {part.contribution_points:.2f} |"
        )
    return [*lines, ""]


def render_batch_markdown(
    comparisons: List[PairComparison], narrative: Optional[BatchNarrative]
) -> str:
    sample_request = comparisons[0].assessment.request
    lines = [
        "# 多交易对风险比较报告",
        "",
        f"- 场所：{sample_request.venue.value}",
        f"- 方向：{sample_request.side.value}",
        f"- 每个交易对名义金额：{sample_request.amount:g} {sample_request.amount_unit}",
        f"- 交易手续费输入：{sample_request.trading_fee_pct if sample_request.trading_fee_pct is not None else '平台默认估算'}%",
        f"- 最大可接受综合成本：{sample_request.max_total_cost_pct}%",
        "",
        f"**{batch_score_summary(comparisons)}**",
        "",
        "综合比较分为各维度贡献分之和，用于同批次横向比较。总体风险等级由质量闸门和风险规则判定。",
        "",
    ]
    if narrative and any(is_rankable(item.assessment) for item in comparisons):
        mode = f"本地模型 {narrative.model}" if narrative.used_llm else "确定性模板"
        lines.extend(["## Agent 总结", "", f"- 生成方式：{mode}", f"- {narrative.executive_summary}", ""])
    lines.extend([
        "## 排名总览",
        "",
        CONTRIBUTION_ROUNDING_NOTE,
        "",
        "| 排名 | 交易对 | 综合比较分 | 总体风险等级 | 综合成本 | 24h波动 | 历史分位 | 波动z-score | 成交量log z-score | 24h回撤 | 证据闸门 |",
        "|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---|",
    ])
    for item in comparisons:
        rank, level = _rank_and_level(item)
        lines.append(
            f"| {rank} | {item.pair} | {item.risk_score:.2f} | "
            f"{level} | "
            f"{_fmt(_metric(item, 'execution', 'total_cost_pct'), '%')} | "
            f"{_fmt(_metric(item, 'volatility', 'rv_24h_pct'), '%', '不可用')} | "
            f"{_fmt(_metric(item, 'volatility', 'historical_percentile'), '', '不可用')} | "
            f"{_fmt(_metric(item, 'volatility', 'z_score'), '', '不可用')} | "
            f"{_fmt(_metric(item, 'volatility', 'volume_z_score'), '', '不可用')} | "
            f"{_fmt(_metric(item, 'volatility', 'max_drawdown_24h_pct'), '%', '不可用')} | "
            f"{item.assessment.gate.status.value} |"
        )
    lines.extend(["", "## 各交易对详细指标", ""])
    for item in comparisons:
        findings = findings_by_category(item.assessment)
        execution = findings.get("execution")
        volatility = findings.get("volatility")
        evidence = findings.get("evidence")
        status = item.assessment.gate.status
        rankable = is_rankable(item.assessment)
        heading = _FAILED_ROW if not rankable else f"{_LEVEL_ZH[item.assessment.overall_level]}风险"
        prefix = f"{item.rank}. " if rankable and item.rank is not None else ""
        lines.extend([
            f"### {prefix}{item.pair} · {heading}",
            "",
            f"- 综合比较分：{item.risk_score:.2f}/100",
        ])
        if status != GateStatus.PASS:
            lines.append(f"- 质量闸门 {status.value}：{'；'.join(_quality_checks(item)) or heading}")
        lines.extend(_markdown_contributions(item))
        if not execution or not volatility:
            detail = evidence.summary if evidence else "核心市场数据不可用。"
            lines.extend([
                f"- 原因：{detail}",
                f"- 结论：{item.assessment.recommendation}",
                "",
            ])
            continue
        lines.extend([
            f"- 波动评级（P75/P90规则）：{_LEVEL_ZH[volatility.level]}",
            f"- 中间价：{execution.metrics.get('mid_price')}",
            f"- 综合成本：{execution.metrics.get('total_cost_pct')}%",
            f"- 买卖价差：{execution.metrics.get('spread_pct')}%",
            f"- 订单簿冲击：{execution.metrics.get('book_impact_pct')}%",
            f"- 订单簿覆盖：{execution.metrics.get('coverage_ratio')}倍",
            f"- 1小时/24小时波动率：{_fmt(volatility.metrics.get('rv_1h_pct'), '%', '不可用')} / "
            f"{_fmt(volatility.metrics.get('rv_24h_pct'), '%', '不可用')}",
            f"- 24小时/7天最大回撤：{_fmt(volatility.metrics.get('max_drawdown_24h_pct'), '%', '不可用')} / "
            f"{_fmt(volatility.metrics.get('max_drawdown_7d_pct'), '%', '不可用')}",
            f"- 历史分位：{_fmt(volatility.metrics.get('historical_percentile'), '', '不可用')}"
            f"（{volatility.metrics.get('history_days')}天样本）",
            f"- 波动证据：{volatility.summary}",
            f"- 相对异常：z-score {_fmt(volatility.metrics.get('z_score'), '', '不可用')}"
            f"；等级 {volatility.metrics.get('anomaly_level')}"
            f"（历史均值 {_fmt(volatility.metrics.get('historical_mean'), '%', '不可用')}"
            f"，标准差 {_fmt(volatility.metrics.get('historical_std'), '%', '不可用')}）",
            f"- 成交量异常（log尺度）：z-score {_fmt(volatility.metrics.get('volume_z_score'), '', '不可用')}"
            f"；等级 {volatility.metrics.get('volume_anomaly_level')}"
            f"（对数历史均值 {_fmt(volatility.metrics.get('volume_historical_mean'), '', '不可用')}）",
            f"- 证据：{evidence.summary} 置信度 {evidence.confidence:.0%}" if evidence else "- 证据评估缺失",
            f"- 结论：{item.assessment.recommendation}",
            "",
        ])
    lines.extend([
        "## 结论边界",
        "",
        "排名只比较本次统一金额、方向、场所和时点下的相对风险，不构成投资建议，也不预测价格方向。",
        "非BTC资产的原生链结算数据尚未接入；本报告默认比较交易所内成交风险，不把BTC链数据套用于其他资产。",
    ])
    return "\n".join(lines)


def _rank_and_level(item: PairComparison) -> Tuple[str, str]:
    if not is_rankable(item.assessment):
        return "—", f"{_FAILED_ROW} · 不参与排名"
    rank = str(item.rank) if item.rank is not None else "—"
    return rank, _LEVEL_ZH[item.assessment.overall_level]


def _fmt(value: Optional[float], suffix: str, missing: str = "—") -> str:
    return missing if value is None else f"{value:.3f}{suffix}"


def _bar(
    value: float, maximum: float, color_min: float, color_max: float, palette: str
) -> str:
    width = 0 if maximum <= 0 else max(0.0, min(100.0, value / maximum * 100))
    if color_max <= color_min:
        shade = 60.0
    else:
        shade = 20.0 + max(0.0, min(1.0, (value - color_min) / (color_max - color_min))) * 80.0
    return (
        f'<div class="track"><span class="bar {palette}" '
        f'style="width:{width:.2f}%;--shade:{shade:.2f}%"></span></div>'
    )


def _html_contributions(item: PairComparison) -> str:
    gate = item.assessment.gate.status
    rankable = is_rankable(item.assessment)
    status = f"{_FAILED_ROW} · 不参与排名" if not rankable else gate.value
    checks = "；".join(_quality_checks(item))
    notice = ""
    if gate != GateStatus.PASS or not rankable:
        notice = f'<p class="quality-status {gate.value.lower()}">{status}'
        notice += f" · {escape(checks)}</p>" if checks else "</p>"

    descriptions = {
        part.key: _contribution_detail(item, part) for part in item.score_breakdown
    }
    return render_contribution_score(
        item.pair, item.risk_score, item.score_breakdown, descriptions, notice
    )


def render_contribution_scale(keys: set[str]) -> str:
    legend = "".join(
        f'<li><span class="{key}" aria-hidden="true"></span>{label}</li>'
        for key, label in SCORE_COMPONENT_LABELS.items() if key in keys
    )
    return (
        f'<ul class="contribution-legend">{legend}</ul>'
        '<div class="score-scale"><span>0 分</span><span>100 分</span></div>'
    )


def render_contribution_score(
    pair: str,
    score: Optional[float],
    breakdown: List[ScoreContribution],
    descriptions: Dict[str, str],
    notice: str = "",
) -> str:
    label = f"{score:.2f}/100" if score is not None else "—"
    heading = (
        f'<div class="score-heading"><strong>{escape(pair)}</strong>'
        f'<span>{label}</span></div>'
    )
    if score is None:
        return f"{heading}{notice}"
    if not breakdown:
        return f'{heading}{notice}<p>贡献明细不可用</p>'

    segments = []
    details = []
    for part in breakdown:
        label = SCORE_COMPONENT_LABELS[part.key]
        points = f"{part.contribution_points:.2f}"
        if part.contribution_points:
            segments.append(
                f'<span class="{part.key}" style="width:{points}%" title="{label} {points} 分"></span>'
            )
        description = descriptions.get(part.key) or score_contribution_reason(part)
        details.append(
            f'<li><strong>{label}</strong><p>{escape(description)}</p>'
            f'<span>子分 {part.component_score:.2f} × 权重 {part.weight:.0%} → 贡献 {points} 分</span></li>'
        )
    return (
        f'{heading}{notice}'
        f'<div class="track contribution-track" aria-hidden="true">{"".join(segments)}</div>'
        f'<p class="max-contribution">{_largest_contribution(breakdown)}</p>'
        f'<details><summary>查看计算明细<span class="sr-only"> · {escape(pair)}</span></summary>'
        f'<ul>{"".join(details)}</ul></details>'
    )


def render_batch_html(
    comparisons: List[PairComparison], narrative: Optional[BatchNarrative], created_at: str
) -> str:
    sample_request = comparisons[0].assessment.request
    cost_values = [_metric(item, "execution", "total_cost_pct") or 0 for item in comparisons]
    percentile_values = [
        percentile for item in comparisons
        if (percentile := _metric(item, "volatility", "historical_percentile")) is not None
    ]
    cost_max = max(cost_values, default=1)
    rows = []
    score_bars = []
    cost_bars = []
    vol_bars = []
    volatility_notes = []
    matrix_rows = []
    legend_keys = {part.key for item in comparisons for part in item.score_breakdown}
    for item in comparisons:
        findings = findings_by_category(item.assessment)
        volatility = findings.get("volatility")
        cost = _metric(item, "execution", "total_cost_pct")
        percentile = _metric(item, "volatility", "historical_percentile")
        rv24 = _metric(item, "volatility", "rv_24h_pct")
        drawdown = _metric(item, "volatility", "max_drawdown_24h_pct")
        impact = _metric(item, "execution", "book_impact_pct")
        z_score = _metric(item, "volatility", "z_score")
        volume_z_score = _metric(item, "volatility", "volume_z_score")
        score_bars.append(f'<div class="score-row">{_html_contributions(item)}</div>')
        cost_bars.append(
            f'<div class="chart-row"><span>{escape(item.pair)}</span>'
            f'{_bar(cost or 0, cost_max or 1, min(cost_values), max(cost_values), "green")}'
            f'<strong>{_fmt(cost, "%")}</strong></div>'
        )
        vol_bar = (
            _bar(percentile, 100, min(percentile_values), max(percentile_values), "orange")
            if percentile is not None else "<span></span>"
        )
        vol_bars.append(
            f'<div class="chart-row"><span>{escape(item.pair)}</span>'
            f'{vol_bar}<strong>{_fmt(percentile, "", "不可用")}</strong></div>'
        )
        if volatility and (percentile is None or volatility.metrics.get("rv_1h_pct") is None):
            volatility_notes.append(
                f'<p>{escape(item.pair)}：{escape(volatility.summary)}</p>'
            )
        cells = []
        for category in ("execution", "volatility", "settlement", "evidence"):
            finding = findings.get(category)
            level = finding.level if finding else RiskLevel.UNKNOWN
            cells.append(f'<td><span class="level {level.value}">{_LEVEL_ZH[level]}</span></td>')
        matrix_rows.append(f'<tr><th>{escape(item.pair)}</th>{"".join(cells)}</tr>')
        rank, level = _rank_and_level(item)
        rows.append(
            f'<tr><td>{rank}</td><th>{escape(item.pair)}</th><td>{item.risk_score:.2f}</td>'
            f'<td>{level}</td><td>{_fmt(cost, "%")}</td>'
            f'<td>{_fmt(impact, "%")}</td><td>{_fmt(rv24, "%", "不可用")}</td>'
            f'<td>{_fmt(percentile, "", "不可用")}</td>'
            f'<td>{volatility.metrics.get("history_days", "不可用") if volatility else "不可用"}</td>'
            f'<td>{_fmt(drawdown, "%", "不可用")}</td>'
            f'<td>{_fmt(z_score, "", "不可用")}</td>'
            f'<td>{_fmt(volume_z_score, "", "不可用")}</td>'
            f'<td>{item.assessment.gate.status.value}</td>'
            f'<td>{item.assessment.gate.confidence:.0%}</td></tr>'
        )
    overview = batch_score_summary(comparisons)
    summary = overview
    if narrative and narrative.used_llm and any(
        is_rankable(item.assessment) for item in comparisons
    ):
        summary = narrative.executive_summary
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>多交易对风险比较报告</title><style>
:root{{--bg:#f7f8fa;--panel:#fff;--text:#18202a;--muted:#647184;--line:#dfe4ea;--blue-deep:#1d4ed8;--green-light:#bbf7d0;--green-deep:#15803d;--orange-light:#fed7aa;--orange-deep:#c2410c;--green:#16a34a;--red:#dc2626;--orange:#f59e0b}}
@media(prefers-color-scheme:dark){{:root{{--bg:#101318;--panel:#181d24;--text:#edf2f7;--muted:#9aa7b7;--line:#303844;--blue-deep:#1e40af;--green-light:#86efac;--green-deep:#166534;--orange-light:#fdba74;--orange-deep:#9a3412;--green:#4ade80;--red:#f87171;--orange:#fbbf24}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,sans-serif}}main{{max-width:1180px;margin:auto;padding:28px}}h1,h2{{margin:0 0 10px;font-weight:600}}h2{{font-size:18px;margin-top:28px}}p{{margin:4px 0;color:var(--muted)}}.charts{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}}.panel{{background:var(--panel);padding:16px;border-radius:12px}}.chart-row{{display:grid;grid-template-columns:76px 1fr 62px;gap:8px;align-items:center;margin:9px 0;font-variant-numeric:tabular-nums}}.chart-row strong{{text-align:right;font-weight:500}}.track{{height:10px;background:color-mix(in srgb,var(--muted) 18%,transparent);border-radius:99px;overflow:hidden}}.bar{{display:block;height:100%;border-radius:99px}}.bar.green{{background:color-mix(in srgb,var(--green-deep) var(--shade),var(--green-light))}}.bar.orange{{background:color-mix(in srgb,var(--orange-deep) var(--shade),var(--orange-light))}}.scale{{display:flex;align-items:center;justify-content:flex-end;gap:7px;color:var(--muted);font-size:12px;margin:-4px 0 10px}}.scale-key{{width:72px;height:8px;border-radius:99px}}.scale-key.green{{background:linear-gradient(90deg,var(--green-light),var(--green-deep))}}.scale-key.orange{{background:linear-gradient(90deg,var(--orange-light),var(--orange-deep))}}.table-wrap{{overflow:auto;background:var(--panel);border-radius:12px}}table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}th,td{{padding:10px 12px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}}th:nth-child(2),td:nth-child(2),th:first-child{{text-align:left}}thead th{{color:var(--muted);font-weight:500}}.matrix th,.matrix td{{text-align:center}}.matrix th:first-child{{text-align:left}}.level{{display:inline-block;min-width:42px;padding:3px 8px;border-radius:999px}}.low{{color:var(--green);background:color-mix(in srgb,var(--green) 13%,transparent)}}.medium{{color:var(--orange);background:color-mix(in srgb,var(--orange) 13%,transparent)}}.high{{color:var(--red);background:color-mix(in srgb,var(--red) 13%,transparent)}}.unknown{{color:var(--muted);background:color-mix(in srgb,var(--muted) 13%,transparent)}}.note{{padding:14px 0;color:var(--muted)}}
.batch-summary{{margin:12px 0 20px;color:var(--text)}}
{CONTRIBUTION_STYLES}
@media(max-width:850px){{.charts{{grid-template-columns:1fr}}main{{padding:16px}}}}
</style></head><body><main>
<h1>多交易对风险比较报告</h1><p>生成时间 {escape(created_at)} · {escape(sample_request.venue.value)} · {sample_request.side.value} · 每个交易对 {sample_request.amount:g} {escape(sample_request.amount_unit)} · 手续费 {sample_request.trading_fee_pct if sample_request.trading_fee_pct is not None else '平台估算'}%</p>
<p class="batch-summary">{escape(summary)}</p>
<section class="panel contribution-panel"><h2>综合风险分与贡献</h2>
<p>{CONTRIBUTION_ROUNDING_NOTE}</p>
{render_contribution_scale(legend_keys)}
{''.join(score_bars)}</section>
<div class="charts"><section class="panel"><h2>预计综合成本</h2><div class="scale"><span>较低</span><span class="scale-key green"></span><span>较高</span></div>{''.join(cost_bars)}</section><section class="panel"><h2>24h波动历史分位</h2><div class="scale"><span>较低</span><span class="scale-key orange"></span><span>较高</span></div>{''.join(vol_bars)}{''.join(volatility_notes)}</section></div>
<h2>四类风险矩阵</h2><div class="table-wrap"><table class="matrix"><thead><tr><th>交易对</th><th>成交</th><th>波动</th><th>结算</th><th>证据</th></tr></thead><tbody>{''.join(matrix_rows)}</tbody></table></div>
<h2>完整数值</h2><div class="table-wrap"><table><thead><tr><th>排名</th><th>交易对</th><th>综合比较分</th><th>总体风险等级</th><th>成本</th><th>冲击</th><th>24h波动</th><th>历史分位</th><th>历史样本天数</th><th>24h回撤</th><th>波动 z-score</th><th>成交量 log z-score</th><th>闸门</th><th>置信度</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="note">分数仅用于同一批次、同金额、同方向和同场所的横向比较。非BTC资产未使用BTC mempool替代其原生链结算数据；默认不涉及链上转账。</p>
</main></body></html>"""
