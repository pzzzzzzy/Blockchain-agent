"""Cross-pair scoring and self-contained comparison reports."""

from html import escape
from typing import Dict, Iterable, List, Optional, Tuple

from .models import AssessmentResponse, BatchNarrative, PairComparison, RiskFinding, RiskLevel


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


def findings_by_category(assessment: AssessmentResponse) -> Dict[str, RiskFinding]:
    return {finding.category: finding for finding in assessment.findings}


def comparison_score(assessment: AssessmentResponse) -> float:
    """Return a conservative 0-100 comparison score; higher means riskier."""
    findings = findings_by_category(assessment)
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
    limit = assessment.request.max_total_cost_pct
    if total_cost is None or coverage is None or coverage < 1:
        execution_score = 100.0
    else:
        ratio = float(total_cost) / limit
        execution_score = (
            min(100.0, ratio * 80.0)
            if ratio <= 1
            else min(100.0, 85.0 + (ratio - 1) * 60.0)
        )

    volatility = findings.get("volatility")
    percentile = volatility.metrics.get("historical_percentile") if volatility else None
    volatility_score = float(percentile) if percentile is not None else 80.0

    evidence = findings.get("evidence")
    gate_floor = {"PASS": 10.0, "DEGRADED": 60.0, "FAIL": 100.0}[
        assessment.gate.status.value
    ]
    evidence_score = max(
        gate_floor, (1.0 - (evidence.confidence if evidence else 0.0)) * 100.0
    )
    component_scores = {
        "execution": execution_score,
        "volatility": volatility_score,
        "evidence": evidence_score,
        "settlement": _LEVEL_SCORE[settlement.level] if settlement else 80.0,
    }
    score = sum(component_scores[key] * weight for key, weight in weights.items())
    return round(score, 2)


def _metric(item: PairComparison, category: str, key: str) -> Optional[float]:
    finding = findings_by_category(item.assessment).get(category)
    if not finding:
        return None
    value = finding.metrics.get(key)
    return float(value) if isinstance(value, (int, float)) else None


def render_batch_markdown(
    comparisons: List[PairComparison], narrative: Optional[BatchNarrative]
) -> str:
    lowest = comparisons[0]
    highest = comparisons[-1]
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
        f"**相对风险最低：{lowest.pair}（{lowest.risk_score:.1f}/100）**  ",
        f"**相对风险最高：{highest.pair}（{highest.risk_score:.1f}/100）**",
        "",
        "风险分数用于同批次横向比较：成交成本相对用户上限、24小时波动历史分位和证据质量"
        "分别占45%/40%/15%；未知波动按80分保守处理。",
        "",
    ]
    if narrative:
        mode = f"本地模型 {narrative.model}" if narrative.used_llm else "确定性模板"
        lines.extend(["## Agent 总结", "", f"- 生成方式：{mode}", f"- {narrative.executive_summary}", ""])
    lines.extend([
        "## 排名总览",
        "",
        "| 排名 | 交易对 | 风险分数 | 总体 | 综合成本 | 24h波动 | 历史分位 | 波动z-score | 成交量log z-score | 24h回撤 | 证据闸门 |",
        "|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---|",
    ])
    for item in comparisons:
        findings = findings_by_category(item.assessment)
        lines.append(
            f"| {item.rank} | {item.pair} | {item.risk_score:.1f} | "
            f"{_LEVEL_ZH[item.assessment.overall_level]} | "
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
        if not execution or not volatility:
            detail = evidence.summary if evidence else "核心市场数据不可用。"
            lines.extend([
                f"### {item.rank}. {item.pair} — 数据不可用",
                "",
                f"- 风险分数：{item.risk_score:.2f}/100（保守处理）",
                f"- 原因：{detail}",
                f"- 结论：{item.assessment.recommendation}",
                "",
            ])
            continue
        lines.extend([
            f"### {item.rank}. {item.pair} — {_LEVEL_ZH[item.assessment.overall_level]}风险",
            "",
            f"- 风险分数：{item.risk_score:.2f}/100",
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
            f"- 证据：{evidence.summary} 置信度 {evidence.confidence:.0%}",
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


def render_batch_html(
    comparisons: List[PairComparison], narrative: Optional[BatchNarrative], created_at: str
) -> str:
    lowest, highest = comparisons[0], comparisons[-1]
    sample_request = comparisons[0].assessment.request
    risk_values = [item.risk_score for item in comparisons]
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
        score_bars.append(
            f'<div class="chart-row"><span>{escape(item.pair)}</span>'
            f'{_bar(item.risk_score, 100, min(risk_values), max(risk_values), "blue")}'
            f'<strong>{item.risk_score:.1f}</strong></div>'
        )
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
        rows.append(
            f'<tr><td>{item.rank}</td><th>{escape(item.pair)}</th><td>{item.risk_score:.1f}</td>'
            f'<td>{_LEVEL_ZH[item.assessment.overall_level]}</td><td>{_fmt(cost, "%")}</td>'
            f'<td>{_fmt(impact, "%")}</td><td>{_fmt(rv24, "%", "不可用")}</td>'
            f'<td>{_fmt(percentile, "", "不可用")}</td>'
            f'<td>{volatility.metrics.get("history_days", "不可用") if volatility else "不可用"}</td>'
            f'<td>{_fmt(drawdown, "%", "不可用")}</td>'
            f'<td>{_fmt(z_score, "", "不可用")}</td>'
            f'<td>{_fmt(volume_z_score, "", "不可用")}</td>'
            f'<td>{item.assessment.gate.status.value}</td>'
            f'<td>{item.assessment.gate.confidence:.0%}</td></tr>'
        )
    summary = narrative.executive_summary if narrative else (
        f"{lowest.pair}相对风险最低，{highest.pair}相对风险最高。"
    )
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>多交易对风险比较报告</title><style>
:root{{--bg:#f7f8fa;--panel:#fff;--text:#18202a;--muted:#647184;--line:#dfe4ea;--blue-light:#bfdbfe;--blue-deep:#1d4ed8;--green-light:#bbf7d0;--green-deep:#15803d;--orange-light:#fed7aa;--orange-deep:#c2410c;--green:#16a34a;--red:#dc2626;--orange:#f59e0b}}
@media(prefers-color-scheme:dark){{:root{{--bg:#101318;--panel:#181d24;--text:#edf2f7;--muted:#9aa7b7;--line:#303844;--blue-light:#93c5fd;--blue-deep:#1e40af;--green-light:#86efac;--green-deep:#166534;--orange-light:#fdba74;--orange-deep:#9a3412;--green:#4ade80;--red:#f87171;--orange:#fbbf24}}}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,sans-serif}}main{{max-width:1180px;margin:auto;padding:28px}}h1,h2{{margin:0 0 10px;font-weight:600}}h2{{font-size:18px;margin-top:28px}}p{{margin:4px 0;color:var(--muted)}}.cards{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin:20px 0}}.card{{background:var(--panel);padding:16px;border-radius:12px}}.label{{color:var(--muted)}}.value{{font-size:24px;font-weight:600}}.charts{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}}.panel{{background:var(--panel);padding:16px;border-radius:12px}}.chart-row{{display:grid;grid-template-columns:76px 1fr 62px;gap:8px;align-items:center;margin:9px 0;font-variant-numeric:tabular-nums}}.chart-row strong{{text-align:right;font-weight:500}}.track{{height:10px;background:color-mix(in srgb,var(--muted) 18%,transparent);border-radius:99px;overflow:hidden}}.bar{{display:block;height:100%;border-radius:99px}}.bar.blue{{background:color-mix(in srgb,var(--blue-deep) var(--shade),var(--blue-light))}}.bar.green{{background:color-mix(in srgb,var(--green-deep) var(--shade),var(--green-light))}}.bar.orange{{background:color-mix(in srgb,var(--orange-deep) var(--shade),var(--orange-light))}}.scale{{display:flex;align-items:center;justify-content:flex-end;gap:7px;color:var(--muted);font-size:12px;margin:-4px 0 10px}}.scale-key{{width:72px;height:8px;border-radius:99px}}.scale-key.blue{{background:linear-gradient(90deg,var(--blue-light),var(--blue-deep))}}.scale-key.green{{background:linear-gradient(90deg,var(--green-light),var(--green-deep))}}.scale-key.orange{{background:linear-gradient(90deg,var(--orange-light),var(--orange-deep))}}.table-wrap{{overflow:auto;background:var(--panel);border-radius:12px}}table{{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}}th,td{{padding:10px 12px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}}th:nth-child(2),td:nth-child(2),th:first-child{{text-align:left}}thead th{{color:var(--muted);font-weight:500}}.matrix th,.matrix td{{text-align:center}}.matrix th:first-child{{text-align:left}}.level{{display:inline-block;min-width:42px;padding:3px 8px;border-radius:999px}}.low{{color:var(--green);background:color-mix(in srgb,var(--green) 13%,transparent)}}.medium{{color:var(--orange);background:color-mix(in srgb,var(--orange) 13%,transparent)}}.high{{color:var(--red);background:color-mix(in srgb,var(--red) 13%,transparent)}}.unknown{{color:var(--muted);background:color-mix(in srgb,var(--muted) 13%,transparent)}}.note{{padding:14px 0;color:var(--muted)}}
@media(max-width:850px){{.charts,.cards{{grid-template-columns:1fr}}main{{padding:16px}}}}
</style></head><body><main>
<h1>多交易对风险比较报告</h1><p>生成时间 {escape(created_at)} · {escape(sample_request.venue.value)} · {sample_request.side.value} · 每个交易对 {sample_request.amount:g} {escape(sample_request.amount_unit)} · 手续费 {sample_request.trading_fee_pct if sample_request.trading_fee_pct is not None else '平台估算'}%</p>
<div class="cards"><div class="card"><div class="label">相对风险最低</div><div class="value">{escape(lowest.pair)}</div><p>{lowest.risk_score:.1f}/100</p></div><div class="card"><div class="label">相对风险最高</div><div class="value">{escape(highest.pair)}</div><p>{highest.risk_score:.1f}/100</p></div><div class="card"><div class="label">Agent总结</div><p>{escape(summary)}</p></div></div>
<div class="charts"><section class="panel"><h2>综合风险分数</h2><div class="scale"><span>较低</span><span class="scale-key blue"></span><span>较高</span></div>{''.join(score_bars)}</section><section class="panel"><h2>预计综合成本</h2><div class="scale"><span>较低</span><span class="scale-key green"></span><span>较高</span></div>{''.join(cost_bars)}</section><section class="panel"><h2>24h波动历史分位</h2><div class="scale"><span>较低</span><span class="scale-key orange"></span><span>较高</span></div>{''.join(vol_bars)}{''.join(volatility_notes)}</section></div>
<h2>四类风险矩阵</h2><div class="table-wrap"><table class="matrix"><thead><tr><th>交易对</th><th>成交</th><th>波动</th><th>结算</th><th>证据</th></tr></thead><tbody>{''.join(matrix_rows)}</tbody></table></div>
<h2>完整数值</h2><div class="table-wrap"><table><thead><tr><th>排名</th><th>交易对</th><th>分数</th><th>总体</th><th>成本</th><th>冲击</th><th>24h波动</th><th>历史分位</th><th>历史样本天数</th><th>24h回撤</th><th>波动 z-score</th><th>成交量 log z-score</th><th>闸门</th><th>置信度</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p class="note">分数仅用于同一批次、同金额、同方向和同场所的横向比较。非BTC资产未使用BTC mempool替代其原生链结算数据；默认不涉及链上转账。</p>
</main></body></html>"""
