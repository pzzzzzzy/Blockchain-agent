import json
from typing import List, Optional

from .models import AssessmentRequest, GateStatus, LLMNarrative, RiskFinding, RiskLevel


_LEVEL = {
    RiskLevel.LOW: "低",
    RiskLevel.MEDIUM: "中",
    RiskLevel.HIGH: "高",
    RiskLevel.UNKNOWN: "无法判断",
}

_METRIC_LABELS = {
    "mid_price": "中间价",
    "best_executable_price": "最优可成交价",
    "target_base_quantity": "目标基础资产数量",
    "filled_base_quantity": "可模拟成交基础资产数量",
    "vwap": "模拟成交均价 VWAP",
    "spread_pct": "买卖价差 (%)",
    "spread_cost_pct": "价差成本 (%)",
    "book_impact_pct": "订单簿冲击 (%)",
    "trading_fee_pct": "交易手续费 (%)",
    "trading_fee_basis": "手续费依据",
    "total_cost_pct": "预计综合成本 (%)",
    "coverage_ratio": "订单簿覆盖倍数",
    "rv_1h_pct": "1小时实现波动率 (%)",
    "rv_24h_pct": "24小时实现波动率 (%)",
    "volume_24h": "24小时成交量",
    "max_drawdown_24h_pct": "24小时最大回撤 (%)",
    "max_drawdown_7d_pct": "7天最大回撤 (%)",
    "historical_percentile": "历史分位",
    "history_days": "历史样本天数",
    "historical_mean": "历史平均波动率 (%)",
    "historical_std": "历史波动率标准差 (%)",
    "z_score": "相对异常 z-score",
    "anomaly_level": "波动异常等级",
    "anomaly_sample_size": "异常分析样本数",
    "volume_historical_mean": "历史24小时对数成交量均值",
    "volume_historical_std": "历史24小时对数成交量标准差",
    "volume_historical_percentile": "24小时成交量历史分位",
    "volume_z_score": "成交量相对异常 z-score",
    "volume_anomaly_level": "成交量异常等级",
    "volume_anomaly_sample_size": "成交量异常分析样本数",
    "mempool_count": "Mempool交易数",
    "mempool_vbytes": "Mempool总vBytes",
    "estimated_backlog_blocks": "预计积压区块数",
    "fastest_fee_sat_vb": "最快建议费率 (sat/vB)",
    "half_hour_fee_sat_vb": "半小时建议费率 (sat/vB)",
    "hour_fee_sat_vb": "一小时建议费率 (sat/vB)",
    "suggested_fee_sat_vb": "目标确认建议费率 (sat/vB)",
    "target_blocks": "目标区块数",
    "recent_average_block_interval_minutes": "近期平均出块间隔 (分钟)",
    "gate_status": "证据闸门状态",
}


def _display(value):
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None:
        return "不可用"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def render_report(
    request: AssessmentRequest,
    gate_status: GateStatus,
    overall: RiskLevel,
    recommendation: str,
    findings: List[RiskFinding],
    narrative: Optional[LLMNarrative] = None,
) -> str:
    lines = [
        f"# 数字资产交易风险报告",
        "",
        f"**总体判断：{_LEVEL[overall]}风险。{recommendation}**",
        "",
        f"- 场所：{request.venue.value}",
        f"- 交易对：{request.pair}",
        f"- 方向：{request.side.value}",
        f"- 金额：{request.amount:g} {request.amount_unit}",
        f"- 订单类型：{request.order_type.value}",
        f"- 数据闸门：{gate_status.value}",
        "",
    ]
    for index, finding in enumerate(findings, 1):
        data_time = finding.data_time.isoformat() if finding.data_time is not None else "不可用"
        lines.extend([
            f"## {index}. {finding.title}：{_LEVEL[finding.level]}",
            "",
            finding.summary,
            "",
            f"- 数据时间：{data_time}",
            f"- 判断阈值：{finding.threshold}",
            f"- 置信度：{finding.confidence:.0%}",
        ])
        if finding.source:
            lines.append(f"- 数据来源：{', '.join(finding.source)}")
        simple_metrics = [(key, value) for key, value in finding.metrics.items() if key != "checks"]
        if simple_metrics:
            lines.append("- 核心指标：")
            for key, value in simple_metrics:
                lines.append(f"  - {_METRIC_LABELS.get(key, key)}：{_display(value)}")
        checks = finding.metrics.get("checks")
        if checks:
            lines.append("- 证据检查：")
            for check in checks:
                lines.append(f"  - {check['name']}：{check['status']}；{check['detail']}")
        if finding.recommendations:
            lines.append(f"- 建议：{'；'.join(finding.recommendations)}")
        if finding.resolution_conditions:
            lines.append(f"- 风险解除条件：{'；'.join(finding.resolution_conditions)}")
        lines.append("")
    if narrative:
        mode = f"本地开源模型 {narrative.model}" if narrative.used_llm else "确定性模板兜底"
        lines.extend([
            "## Agent 智能解释",
            "",
            f"- 生成方式：{mode}",
            f"- 执行摘要：{narrative.executive_summary}",
            "- 四类风险解释：",
        ])
        for category in ("execution", "volatility", "settlement", "evidence"):
            if category in narrative.risk_explanations:
                lines.append(f"  - {category}：{narrative.risk_explanations[category]}")
        if narrative.action_plan:
            lines.append("- 建议行动顺序：")
            for index, action in enumerate(narrative.action_plan, 1):
                lines.append(f"  {index}. {action}")
        if narrative.caveats:
            lines.append(f"- 解释边界：{'；'.join(narrative.caveats)}")
        if narrative.fallback_reason:
            lines.append(f"- 降级原因：{narrative.fallback_reason}")
        lines.append("")
    lines.extend([
        "## 结论边界",
        "",
        f"本报告仅适用于报告生成时点的 {request.venue.value} {request.pair} 和给定金额。",
        "不代表整个数字资产市场的流动性，不预测资产后续上涨或下跌，也不保证链上交易在固定分钟数内确认。",
    ])
    return "\n".join(lines)
