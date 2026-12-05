"""Self-contained V2 market-regime and dynamic-baseline dashboard."""

from __future__ import annotations

import json
from html import escape
from string import Template
from typing import Any

from .models import ScoreContribution
from .portfolio import (
    CONTRIBUTION_ROUNDING_NOTE,
    CONTRIBUTION_STYLES,
    ranked_score_summary,
    render_contribution_scale,
    render_contribution_score,
)
from .regime_live import ordered_live_comparisons


_REGIME_ZH = {
    "normal": "正常",
    "flash_crash": "闪崩",
    "thin_execution_liquidity": "执行流动性不足",
    "unknown": "未知",
}


def _fmt(value: Any, digits: int = 3, suffix: str = "") -> str:
    if not isinstance(value, (int, float)):
        return "—"
    return f"{value:,.{digits}f}{suffix}"


def _signal_text(signals: list[str]) -> str:
    return "、".join(signals) if signals else "未触发"


def _market_risk_summary(
    comparisons: list[dict[str, Any]], narrative: dict[str, Any] | None
) -> str:
    scored = [row for row in comparisons if row["comparison"]["risk_score"] is not None]
    scores = [(row["pair"], row["comparison"]["risk_score"]) for row in scored]
    source = "规则摘要"
    model_name = ""
    if scores:
        degraded = sum(row["data_quality"] == "DEGRADED" for row in scored)
        excluded = len(comparisons) - len(scored)
        message = f"本批次有 {len(scored)} 个交易对可比较。"
        if degraded:
            message += f"其中 {degraded} 个交易对的数据质量降级。"
        if excluded:
            message += f"另有 {excluded} 个交易对因证据不足未参与排名。"
        if narrative and narrative.get("used_llm"):
            model_summary = narrative["executive_summary"].removeprefix(
                ranked_score_summary(scores)
            ).strip()
            if model_summary:
                message = model_summary
                model = narrative["model"]
                source = "DeepSeek 生成" if "deepseek" in model.lower() else "模型生成"
                model_name = f'<span class="summary-model">{escape(model)}</span>'
    elif comparisons:
        message = "本批次无可靠风险结论。所有交易对均因证据不足未参与排名。"
    else:
        message = "此快照尚未记录风险评分。重新生成看板后可查看本批次摘要。"

    if len(scores) == 1:
        highlights = [("唯一可排名交易对", *scores[0])]
    elif scores:
        highlights = [("最低比较分", *scores[0]), ("最高比较分", *scores[-1])]
    else:
        highlights = []
    metrics = "".join(
        f'<div><dt>{label}</dt><dd><strong>{escape(pair)}</strong>'
        f'<span>{score:.2f}<small> / 100</small></span></dd></div>'
        for label, pair, score in highlights
    )
    metrics_html = f'<dl class="summary-metrics">{metrics}</dl>' if metrics else ""
    link = '<a href="#risk-contributions">查看风险贡献度 <span aria-hidden="true">↓</span></a>' if comparisons else ""
    return (
        '<section class="market-summary" aria-labelledby="market-summary-title">'
        '<div class="summary-main"><div class="summary-heading">'
        '<h2 id="market-summary-title">市场风险摘要</h2>'
        f'<span class="summary-source">{source}</span>{model_name}</div>'
        f'<p>{escape(message)}</p>{link}</div>{metrics_html}</section>'
    )


def _risk_contribution_panel(comparisons: list[dict[str, Any]]) -> str:
    if not comparisons:
        return '<div class="panel empty">此快照没有风险贡献度。重新生成实时看板后可查看评分拆解。</div>'

    score_rows = []
    keys = set()
    for row in comparisons:
        comparison = row["comparison"]
        score = comparison["risk_score"]
        breakdown = [ScoreContribution.model_validate(part) for part in comparison["score_breakdown"]]
        keys.update(part.key for part in breakdown)
        notice = ""
        if score is None:
            notice = '<p class="quality-status fail">证据不足，未参与排名</p>'
        elif row["data_quality"] == "DEGRADED":
            notice = '<p class="quality-status degraded">DEGRADED</p>'
        score_html = render_contribution_score(
            row["pair"], score, breakdown, comparison.get("score_details", {}), notice
        )
        score_rows.append(
            f'<div class="score-row" data-regime="{escape(row["market_regime"])}">{score_html}</div>'
        )

    return (
        f'<div class="panel contribution-panel"><p>{CONTRIBUTION_ROUNDING_NOTE}</p>'
        f'{render_contribution_scale(keys) if keys else ""}{"".join(score_rows)}</div>'
    )


def _safe_json(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def _find_sample(
    sensitivity: dict[str, Any], pair: str, date_fragment: str,
    sample_type: str | None = None,
) -> dict[str, Any] | None:
    for asset in sensitivity.get("assets", []):
        if asset.get("pair") != pair:
            continue
        for sample in asset.get("samples", []):
            if date_fragment not in sample.get("event_time_utc", ""):
                continue
            if sample_type is not None and sample.get("sample_type") != sample_type:
                continue
            return sample
    return None


def _half_life(sample: dict[str, Any] | None, days: int) -> dict[str, Any] | None:
    if sample is None:
        return None
    return next(
        (
            item for item in sample.get("half_lives", [])
            if int(item.get("half_life_days", -1)) == days
        ),
        None,
    )


def _live_baseline_rows(rows: list[dict[str, Any]]) -> str:
    rendered = []
    for row in rows:
        result = row.get("regime_aware_baseline", {})
        pair = escape(row.get("pair", "—"))
        if result.get("status") != "available":
            rendered.append(
                f'<tr><th>{pair}</th><td colspan="11" class="left muted">'
                f'{escape(result.get("reason", "动态基线不可用"))}</td></tr>'
            )
            continue
        raw = result.get("raw_baseline", {})
        adjusted = result.get("adjusted_baseline") or {}
        quality = result.get("history_quality", {})
        warnings = quality.get("warnings") or []
        reason_parts = [result.get("adjustment_reason")]
        if result.get("fallback_reason"):
            reason_parts.append(f'回退：{result["fallback_reason"]}')
        if warnings:
            reason_parts.append("质量警告：" + "、".join(warnings))
        reason = "；".join(str(item) for item in reason_parts if item)
        regime = row.get("market_regime", "unknown")
        applied = bool(result.get("adjustment_applied"))
        rendered.append(
            f'<tr data-live-baseline="{escape(regime)}">'
            f'<th>{pair}</th>'
            f'<td><span class="status {escape(regime)}">{escape(_REGIME_ZH.get(regime, regime))}</span></td>'
            f'<td>{_fmt(raw.get("historical_mean"))}</td>'
            f'<td>{_fmt(raw.get("historical_std"))}</td>'
            f'<td>{_fmt(raw.get("z_score"))}</td>'
            f'<td>{_fmt(adjusted.get("historical_mean"))}</td>'
            f'<td>{_fmt(adjusted.get("historical_std"))}</td>'
            f'<td>{_fmt(adjusted.get("z_score"))}</td>'
            f'<td>{escape(str(result.get("baseline_method", "—")))}</td>'
            f'<td>{raw.get("sample_count", "—")} / {_fmt(adjusted.get("effective_sample_size"), 1)}</td>'
            f'<td><span class="pill {"yes" if applied else "no"}">{"是" if applied else "否"}</span></td>'
            f'<td class="left reason">{escape(reason or "—")}<small>最新数据年龄 {_fmt(quality.get("latest_age_days"), 0, "天")} · 最大间隔 {_fmt(quality.get("maximum_calendar_gap_days"), 0, "天")}</small></td>'
            '</tr>'
        )
    return "".join(rendered)


def _sensitivity_summary(sensitivity: dict[str, Any]) -> tuple[str, dict[int, dict[str, float]]]:
    rows: dict[int, list[tuple[float, float]]] = {14: [], 30: [], 60: []}
    for asset in sensitivity.get("assets", []):
        for sample in asset.get("samples", []):
            if sample.get("sample_type") != "flash_crash":
                continue
            raw_z = sample.get("raw_baseline", {}).get("z_score")
            if not isinstance(raw_z, (int, float)):
                continue
            for item in sample.get("half_lives", []):
                days = int(item.get("half_life_days", -1))
                baseline = item.get("baseline") or {}
                z_score = baseline.get("z_score")
                effective = baseline.get("effective_sample_size")
                if days in rows and isinstance(z_score, (int, float)) and isinstance(effective, (int, float)):
                    rows[days].append((abs(z_score - raw_z), effective))
    summary = {}
    for days, values in rows.items():
        if not values:
            continue
        summary[days] = {
            "mean_delta": sum(item[0] for item in values) / len(values),
            "min_effective": min(item[1] for item in values),
            "max_effective": max(item[1] for item in values),
            "samples": len(values),
        }
    maximum = max((item["mean_delta"] for item in summary.values()), default=1.0)
    cards = []
    for days in (14, 30, 60):
        item = summary.get(days)
        if item is None:
            continue
        width = item["mean_delta"] / maximum * 100 if maximum else 0
        default = '<span class="default-badge">当前默认</span>' if days == 30 else ""
        cards.append(
            f'<div class="sensitivity-row"><div><strong>{days} 天</strong>{default}'
            f'<small>有效样本 {item["min_effective"]:.2f}–{item["max_effective"]:.2f}</small></div>'
            f'<div class="track"><span style="width:{width:.2f}%"></span></div>'
            f'<b>{item["mean_delta"]:.2f}</b></div>'
        )
    return "".join(cards), summary


def render_market_regime_dashboard(snapshot: dict[str, Any]) -> str:
    """Render live regime and score evidence alongside historical baseline experiments."""
    live = snapshot["live_snapshot"]
    rows = live["results"]
    history = snapshot["historical_replay"]
    short_experiment = snapshot.get("historical_baseline_experiment", {})
    sensitivity = snapshot.get("multi_asset_sensitivity", {"assets": []})
    amount = live["request"]["amount_usd"]
    counts = {key: 0 for key in _REGIME_ZH}
    for row in rows:
        counts[row["market_regime"]] = counts.get(row["market_regime"], 0) + 1

    live_rows = []
    for row in rows:
        metrics = row.get("key_metrics", {})
        regime = row["market_regime"]
        live_rows.append(
            f'<tr data-regime="{escape(regime)}"><th>{escape(row["pair"])}</th>'
            f'<td><span class="status {escape(regime)}">{escape(_REGIME_ZH.get(regime, regime))}</span></td>'
            f'<td><span class="quality {escape(row["data_quality"].lower())}">{escape(row["data_quality"])}</span></td>'
            f'<td>{row["confidence"]:.0%}</td><td>${amount:,.0f}</td>'
            f'<td>{_fmt(metrics.get("coverage_ratio"), suffix="x")}</td>'
            f'<td>{_fmt(metrics.get("book_impact_pct"), suffix="%")}</td>'
            f'<td>{_fmt(metrics.get("volatility_z_score"))}</td>'
            f'<td>{_fmt(metrics.get("return_5min_pct"), suffix="%")}</td>'
            f'<td class="signals left">{escape(_signal_text(row.get("triggered_signals", [])))}</td></tr>'
        )

    replay_match = (history.get("matches") or [None])[0]
    replay_html = '<div class="empty">没有满足完整 V1 规则的历史事件。</div>'
    if replay_match:
        replay_html = (
            f'<div class="compact-event"><div><span class="evidence historical">真实历史价格信号</span>'
            f'<h3>BTC-USD · {escape(replay_match["event_time_utc"])}</h3>'
            f'<p>{replay_match["previous_close_usd"]:,.1f} → {replay_match["current_close_usd"]:,.1f} USD</p></div>'
            f'<div><span>5分钟收益率</span><strong>{replay_match["return_5min_pct"]:.3f}%</strong></div>'
            f'<div><span>Raw波动 z-score</span><strong>{replay_match["volatility_z_score"]:.3f}</strong></div>'
            f'<div><span>事件前样本</span><strong>{replay_match["prior_baseline_samples"]}</strong></div></div>'
        )

    coverage_rows = []
    available_assets = []
    flash_samples = rapid_samples = normal_samples = 0
    for asset in sensitivity.get("assets", []):
        coverage = asset.get("cache", {}).get("coverage", {})
        if asset.get("status", "").startswith("available"):
            available_assets.append(asset)
        flash_samples += sum(item.get("sample_type") == "flash_crash" for item in asset.get("samples", []))
        rapid_samples += sum(item.get("sample_type") == "rapid_decline_only" for item in asset.get("samples", []))
        normal_samples += sum(item.get("sample_type") == "normal_control" for item in asset.get("samples", []))
        pct = coverage.get("coverage_pct")
        coverage_rows.append(
            f'<div class="coverage-row"><strong>{escape(asset.get("pair", "—"))}</strong>'
            f'<div class="coverage-track"><span style="width:{float(pct or 0):.5f}%"></span></div>'
            f'<b>{_fmt(pct, 3, "%")}</b><small>缺失 {coverage.get("missing_candles", "—")} 根</small></div>'
        )

    sensitivity_html, _ = _sensitivity_summary(sensitivity)
    btc_long = _find_sample(sensitivity, "BTC-USD", "2021-12-04", "flash_crash")
    btc_long_30 = _half_life(btc_long, 30)
    short_event = short_experiment.get("event", {})
    short_result = short_experiment.get("baseline_result", {})
    short_raw = short_result.get("raw_baseline", {})
    short_adjusted = short_result.get("adjusted_baseline") or {}
    long_window = None
    for asset in sensitivity.get("assets", []):
        if asset.get("pair") == "BTC-USD":
            long_window = asset.get("cache", {}).get("window", {})
            break
    long_baseline = (btc_long_30 or {}).get("baseline") or {}
    window_comparison = f'''
      <div class="window-card"><span>V2.3 · 短窗口</span><strong>Raw {_fmt(short_raw.get("z_score"),4)} → EWMA30 {_fmt(short_adjusted.get("z_score"),4)}</strong><p>{escape(str(short_experiment.get("cache",{}).get("window",{}).get("start_utc","—")))} 至 {escape(str(short_experiment.get("cache",{}).get("window",{}).get("end_utc","—")))} · {short_event.get("prior_baseline_samples","—")} 个事件前样本</p></div>
      <div class="window-card"><span>V2.4 · 统一长窗口</span><strong>Raw {_fmt((btc_long or {}).get("raw_baseline",{}).get("z_score"),4)} → EWMA30 {_fmt(long_baseline.get("z_score"),4)}</strong><p>{escape(str((long_window or {}).get("start_utc","—")))} 至 {escape(str((long_window or {}).get("end_utc","—")))} · {(btc_long or {}).get("prior_baseline_samples","—")} 个事件前样本</p></div>
    '''

    sol = _find_sample(sensitivity, "SOL-USD", "2021-12-04", "rapid_decline_only")
    sol14 = _half_life(sol, 14)
    sol30 = _half_life(sol, 30)
    sol_html = '<div class="empty">SOL 反例数据不可用。</div>'
    if sol:
        sol_html = f'''
        <div class="counterexample"><div><span class="evidence research">Research-only 反例</span><h3>SOL-USD · {escape(sol["event_time_utc"])}</h3><p>真实急跌，但原始规则只判断为 rapid_decline_only。</p></div>
        <div><span>Raw z-score</span><strong>{_fmt(sol.get("raw_baseline",{}).get("z_score"),4)}</strong></div>
        <div><span>EWMA 14d</span><strong>{_fmt((sol14 or {}).get("baseline",{}).get("z_score"),4)}</strong></div>
        <div><span>EWMA 30d</span><strong>{_fmt((sol30 or {}).get("baseline",{}).get("z_score"),4)}</strong></div>
        <div><span>正式调整</span><strong>否</strong></div></div>
        <p class="guardrail">即使研究对照中的 EWMA z-score 超过阈值，也不会反向修改 Raw 市场状态。</p>'''

    tests_passed = snapshot.get("test_summary", {}).get("passed", "—")
    asset_options = "".join(
        f'<option value="{escape(asset["pair"])}">{escape(asset["pair"])}</option>'
        for asset in available_assets
    )
    total = len(rows)
    widths = {
        key: (counts.get(key, 0) / total * 100 if total else 0)
        for key in _REGIME_ZH
    }
    embedded = _safe_json(snapshot)
    comparisons = ordered_live_comparisons(rows)
    risk_contribution_section = (
        '<section class="section" id="risk-contributions"><div class="section-head"><div>'
        '<h2>风险贡献度</h2></div></div>'
        f'{_risk_contribution_panel(comparisons)}</section>'
    )

    template = Template(r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Market Regime Monitor V2</title>
<style>
:root{--bg:#f3f6fb;--panel:#fff;--text:#132039;--muted:#637089;--line:#dfe6ef;--navy:#173b67;--blue:#2563eb;--green:#16855b;--green-bg:#e8f7f0;--orange:#b45309;--orange-bg:#fff4df;--red:#c43131;--red-bg:#fdecec;--purple:#6d4cc7;--purple-bg:#f0ebff;--gray:#667085;--gray-bg:#eef1f5;--shadow:0 10px 28px rgba(21,42,75,.07)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 Inter,Segoe UI,system-ui,sans-serif}main{max-width:1480px;margin:auto;padding:30px}h1,h2,h3,p{margin-top:0}h1{font-size:32px;margin-bottom:5px}h2{font-size:21px;margin-bottom:5px}h3{font-size:17px;margin-bottom:5px}.sub,.muted{color:var(--muted)}.section{margin:27px 0}.section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;margin-bottom:12px}.section-head p{color:var(--muted);margin:0}.section-number{font-size:12px;color:var(--blue);font-weight:800;letter-spacing:.09em;text-transform:uppercase}.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px}.metric-card,.panel,.window-card,.source{background:var(--panel);border:1px solid var(--line);border-radius:14px;box-shadow:var(--shadow)}.metric-card{padding:17px}.metric-card span,.metric-card small,.window-card span{display:block;color:var(--muted)}.metric-card strong{display:block;font-size:28px;line-height:1.2;margin:6px 0}.distribution{display:flex;height:10px;border-radius:99px;overflow:hidden;background:var(--gray-bg);margin-top:13px}.distribution span{display:block}.distribution .normal{background:var(--green)}.distribution .flash_crash{background:var(--red)}.distribution .thin_execution_liquidity{background:var(--orange)}.distribution .unknown{background:var(--gray)}.panel{overflow:hidden}.filters,.controls{display:flex;gap:8px;flex-wrap:wrap;align-items:center}button,select{border:1px solid var(--line);background:var(--panel);color:var(--text);padding:8px 12px;border-radius:9px;cursor:pointer;font:inherit}button.round{border-radius:999px}button.active{background:var(--navy);color:#fff;border-color:var(--navy)}button:focus-visible,select:focus-visible{outline:3px solid #93c5fd;outline-offset:2px}.table-wrap{overflow:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{padding:11px 12px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}th:first-child,.left{text-align:left}thead th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);background:#f8fafc}tbody tr:hover{background:#f8fbff}.status,.quality,.pill,.evidence,.default-badge{display:inline-flex;align-items:center;padding:4px 9px;border-radius:999px;font-weight:700;font-size:12px}.status.normal,.quality.pass,.pill.yes{color:var(--green);background:var(--green-bg)}.status.thin_execution_liquidity,.quality.degraded{color:var(--orange);background:var(--orange-bg)}.status.flash_crash,.evidence.historical{color:var(--red);background:var(--red-bg)}.status.unknown,.quality.fail,.pill.no{color:var(--gray);background:var(--gray-bg)}.evidence.research,.default-badge{color:var(--purple);background:var(--purple-bg)}.reason{white-space:normal;min-width:320px;max-width:480px}.reason small{display:block;color:var(--muted);margin-top:4px}.baseline-shell{display:grid;grid-template-columns:1.05fr 1.45fr;gap:14px}.selector-panel{padding:18px}.selector-panel .controls{margin-bottom:18px}.historical-summary{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}.historical-summary .metric-card{box-shadow:none}.historical-summary strong{font-size:25px}.comparison-chart{padding:18px}.bar-row{display:grid;grid-template-columns:90px 1fr 72px;align-items:center;gap:10px;margin:13px 0}.bar-track,.track,.coverage-track{height:10px;background:var(--gray-bg);border-radius:99px;overflow:hidden}.bar-track span,.track span,.coverage-track span{display:block;height:100%;border-radius:inherit;background:var(--blue)}.bar-row.adjusted .bar-track span{background:var(--purple)}.detail-grid{display:grid;grid-template-columns:repeat(6,1fr);gap:9px;margin-top:13px}.detail{padding:11px;border:1px solid var(--line);border-radius:10px;background:#fafcff}.detail span,.detail small{display:block;color:var(--muted);font-size:12px}.detail strong{font-size:17px}.decision{margin-top:13px;padding:12px;border-left:4px solid var(--purple);background:var(--purple-bg);border-radius:8px}.sensitivity-layout{display:grid;grid-template-columns:1fr 1fr;gap:14px}.sensitivity-panel,.coverage-panel{padding:18px}.sensitivity-row{display:grid;grid-template-columns:160px 1fr 55px;gap:12px;align-items:center;margin:16px 0}.sensitivity-row small{display:block;color:var(--muted)}.sensitivity-row .track span{background:var(--purple)}.default-badge{margin-left:7px;padding:2px 6px}.coverage-row{display:grid;grid-template-columns:80px 1fr 80px 76px;gap:10px;align-items:center;margin:14px 0}.coverage-track span{background:var(--green)}.coverage-row small{color:var(--muted);text-align:right}.validation-kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-bottom:14px}.validation-kpis .metric-card{box-shadow:none}.validation-kpis strong{font-size:25px}.compact-event,.counterexample{display:grid;grid-template-columns:2fr repeat(3,1fr);gap:12px;align-items:center;padding:17px}.compact-event>div:not(:first-child),.counterexample>div:not(:first-child){border-left:1px solid var(--line);padding-left:15px}.compact-event span:not(.evidence),.counterexample span:not(.evidence){display:block;color:var(--muted)}.compact-event strong,.counterexample strong{font-size:21px}.window-grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.window-card{padding:16px}.window-card strong{display:block;font-size:18px;margin:5px 0}.window-card p{color:var(--muted);margin:0}.guardrail{margin:0;padding:12px 15px;border-left:4px solid var(--orange);background:var(--orange-bg);color:#704509}.sources{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.source{padding:15px}.source p{color:var(--muted);margin-bottom:5px}.footer-note{color:var(--muted);font-size:12px;margin:18px 0}.empty{padding:24px;color:var(--muted)}a{color:var(--blue)}
@media(max-width:1150px){.kpis{grid-template-columns:repeat(3,1fr)}.baseline-shell,.sensitivity-layout{grid-template-columns:1fr}.detail-grid{grid-template-columns:repeat(3,1fr)}.validation-kpis{grid-template-columns:repeat(3,1fr)}}
@media(max-width:700px){main{padding:16px}.kpis,.historical-summary,.detail-grid,.validation-kpis,.window-grid,.sources{grid-template-columns:1fr}.section-head{align-items:flex-start;flex-direction:column}.compact-event,.counterexample{grid-template-columns:1fr}.compact-event>div:not(:first-child),.counterexample>div:not(:first-child){border-left:0;border-top:1px solid var(--line);padding:10px 0 0}.coverage-row{grid-template-columns:70px 1fr 70px}.coverage-row small{grid-column:2/4;text-align:left}h1{font-size:26px}}
$contribution_styles
.market-summary{display:flex;align-items:center;gap:30px;margin:22px 0 28px;padding:25px 28px;border-radius:16px;background:linear-gradient(112deg,#102747,#183f70);color:#fff;box-shadow:var(--shadow)}
.summary-main{flex:1;min-width:0}
.summary-heading{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin-bottom:10px}
.summary-heading h2{margin:0}
.summary-source{padding:3px 9px;border:1px solid #8cbcf266;border-radius:20px;background:#dcefff1a;color:#d8ebff;font-size:12px;font-weight:700}
.summary-model{color:#b8cfea;font-size:12px;overflow-wrap:anywhere}
.summary-main p{margin:0 0 12px;color:#edf5ff;line-height:1.7;overflow-wrap:anywhere;white-space:pre-line}
.summary-main a{display:inline-block;color:#d3e7ff;text-underline-offset:3px}
.summary-main a:focus-visible{outline:2px solid #93c5fd;outline-offset:3px}
.summary-metrics{display:grid;grid-auto-flow:column;gap:10px;flex:0 0 auto;margin:0}
.summary-metrics>div{min-width:132px;padding:12px 15px;border:1px solid #8cbcf24d;border-radius:10px;background:#e1eeff12}
.summary-metrics dt{color:#bfdbf8;font-size:12px}
.summary-metrics dd{display:grid;gap:1px;margin:3px 0 0}
.summary-metrics strong{font-size:14px}
.summary-metrics dd span{font-size:24px;font-weight:700;font-variant-numeric:tabular-nums}
.summary-metrics small{color:#bfdbf8;font-size:12px;font-weight:400}
@media(max-width:760px){.market-summary{flex-direction:column;align-items:stretch;gap:16px;padding:19px}.summary-metrics{grid-auto-columns:minmax(0,1fr)}.summary-metrics>div{min-width:0}}
#risk-contributions .contribution-panel{padding:16px}
#risk-contributions p{margin:4px 0;color:var(--muted)}
#risk-contributions .quality-status.fail{color:var(--red)}
</style></head><body><main>
<header><div class="section-number">Independent experiment dashboard</div><h1>Market Regime Monitor V2</h1><p class="sub">实时状态识别与真实历史动态基线分层展示 · 生成时间 $generated_at</p></header>
$market_summary
<section class="section"><div class="section-head"><div><div class="section-number">01 / Live market regime</div><h2>实时市场快照</h2><p>$venue · 买入 · 每个交易对 $$$amount · $evaluated_at</p></div></div><div class="kpis"><div class="metric-card"><span>已评估交易对</span><strong>$total</strong><small>同金额、同方向、同场所</small></div><div class="metric-card"><span>正常</span><strong>$normal_count</strong><small>未触发异常规则</small></div><div class="metric-card"><span>闪崩</span><strong>$flash_count</strong><small>实时联合信号</small></div><div class="metric-card"><span>执行流动性不足</span><strong>$thin_count</strong><small>针对指定交易金额</small></div><div class="metric-card"><span>未知</span><strong>$unknown_count</strong><small>关键数据不可用</small></div></div><div class="distribution" aria-label="实时状态分布"><span class="normal" style="width:$normal_width%"></span><span class="flash_crash" style="width:$flash_width%"></span><span class="thin_execution_liquidity" style="width:$thin_width%"></span><span class="unknown" style="width:$unknown_width%"></span></div></section>
<section class="section"><div class="section-head"><div><h2>多资产实时结果</h2><p>执行流动性依赖本次模拟金额；不实际下单。</p></div><div class="filters" aria-label="状态筛选"><button class="round active" data-filter="all">全部</button><button class="round" data-filter="normal">正常</button><button class="round" data-filter="flash_crash">闪崩</button><button class="round" data-filter="thin_execution_liquidity">流动性不足</button><button class="round" data-filter="unknown">未知</button></div></div><div class="panel table-wrap"><table><thead><tr><th>交易对</th><th>状态</th><th>数据质量</th><th>置信度</th><th>金额</th><th>覆盖率</th><th>价格冲击</th><th>波动 z-score</th><th>5m收益率</th><th>触发原因</th></tr></thead><tbody>$live_rows</tbody></table></div></section>
$risk_contribution_section
<section class="section"><div class="section-head"><div><h2>实时 Regime-Aware Baseline</h2><p>实时状态全部正常时不会正式应用 EWMA；过期或断档历史会显示质量警告。</p></div></div><div class="panel table-wrap"><table><thead><tr><th>交易对</th><th>状态</th><th>Raw均值</th><th>Raw标准差</th><th>Raw z</th><th>Adjusted均值</th><th>Adjusted标准差</th><th>Adjusted z</th><th>方法</th><th>样本/有效样本</th><th>应用</th><th>原因与质量</th></tr></thead><tbody>$live_baseline_rows</tbody></table></div></section>
<section class="section"><div class="section-head"><div><div class="section-number">02 / Historical regime-aware baseline</div><h2>真实历史动态基线</h2><p>资产、事件与半衰期均来自 V2.4 JSON；参数切换不会改变正式默认30天。</p></div><div class="controls"><label>资产 <select id="asset-select">$asset_options</select></label><label>事件 <select id="event-select"></select></label><div aria-label="半衰期"><button class="half-life" data-half-life="14">14天</button><button class="half-life active" data-half-life="30">30天</button><button class="half-life" data-half-life="60">60天</button></div></div></div><div class="baseline-shell"><div class="panel selector-panel"><span id="historical-evidence" class="evidence historical">真实历史闪崩信号</span><h3 id="historical-title">—</h3><p id="historical-subtitle" class="muted">—</p><div class="historical-summary"><div class="metric-card"><span>Market regime</span><strong id="historical-regime">—</strong><small id="historical-sample-type">—</small></div><div class="metric-card"><span>Raw z-score</span><strong id="raw-z">—</strong><small>原始等权基线</small></div><div class="metric-card"><span>Adjusted z-score</span><strong id="adjusted-z">—</strong><small id="adjusted-method">—</small></div></div><div id="historical-decision" class="decision">—</div></div><div class="panel comparison-chart"><h3>Raw 与 Adjusted 对比</h3><p class="muted">同一资产、事件和历史数据窗口。</p><div class="bar-row"><span>Raw</span><div class="bar-track"><span id="raw-bar"></span></div><b id="raw-bar-value">—</b></div><div class="bar-row adjusted"><span>Adjusted</span><div class="bar-track"><span id="adjusted-bar"></span></div><b id="adjusted-bar-value">—</b></div><div class="detail-grid"><div class="detail"><span>Raw均值</span><strong id="raw-mean">—</strong></div><div class="detail"><span>Raw标准差</span><strong id="raw-std">—</strong></div><div class="detail"><span>历史样本</span><strong id="raw-samples">—</strong></div><div class="detail"><span>Adjusted均值</span><strong id="adjusted-mean">—</strong></div><div class="detail"><span>Adjusted标准差</span><strong id="adjusted-std">—</strong></div><div class="detail"><span>有效样本</span><strong id="effective-samples">—</strong></div></div></div></div></section>
<section class="section"><div class="section-head"><div><h2>同一 BTC 事件的不同历史窗口</h2><p>V2.3 与 V2.4 使用不同窗口，因此 z-score 不应直接视为重复计算错误。</p></div></div><div class="window-grid">$window_comparison</div></section>
<section class="section"><div class="section-head"><div><h2>V1 Historical Flash-Crash Replay</h2><p>真实历史价格与波动率信号；无历史订单簿，不代表完整市场状态分类。</p></div></div><div class="panel">$replay_html</div></section>
<section class="section"><div class="section-head"><div><div class="section-number">03 / Validation summary</div><h2>多资产验证与参数敏感性</h2><p>数值来自 V2.4 报告，不以 z-score 高低判断预测准确率。</p></div></div><div class="validation-kpis"><div class="metric-card"><span>历史验证资产</span><strong>$asset_count</strong></div><div class="metric-card"><span>闪崩样本</span><strong>$flash_samples</strong></div><div class="metric-card"><span>急跌反例</span><strong>$rapid_samples</strong></div><div class="metric-card"><span>正常对照</span><strong>$normal_samples</strong></div><div class="metric-card"><span>半衰期方案</span><strong>3</strong></div><div class="metric-card"><span>通过测试</span><strong>$tests_passed</strong></div></div><div class="sensitivity-layout"><div class="panel sensitivity-panel"><h3>与 Raw z-score 的平均绝对差</h3><p class="muted">9个选中历史闪崩样本；越大表示对近期历史越敏感。</p>$sensitivity_rows</div><div class="panel coverage-panel"><h3>历史数据覆盖率</h3><p class="muted">缺失 K 线不插值，受影响的24小时窗口不参与计算。</p>$coverage_rows</div></div></section>
<section class="section"><div class="section-head"><div><h2>SOL 急跌反例</h2><p>展示防止 adjusted z-score 反向改变 Raw 市场状态的规则。</p></div></div><div class="panel">$sol_counterexample</div></section>
<section class="section"><div class="section-head"><div><div class="section-number">04 / Sources and limitations</div><h2>数据来源与范围</h2><p>实时、历史、研究对照和模拟执行严格区分。</p></div></div><div class="sources"><div class="source"><span class="evidence">实时市场状态</span><h3>Kraken 公共行情</h3><p>实时订单簿、5分钟 K 线与本地日度波动率历史。执行指标针对指定模拟交易金额。</p></div><div class="source"><span class="evidence historical">真实历史价格信号</span><h3>Coinbase Exchange REST</h3><p>V2.3 与 V2.4 的5分钟 K线缓存均含覆盖率和 SHA-256；事件日及未来数据不进入基线。</p></div><div class="source"><span class="evidence research">Research-only</span><h3>14 / 30 / 60 天参数</h3><p>正常和急跌反例中的 EWMA 仅供离线研究；正式系统默认仍为30天且只在 Raw 闪崩状态下应用。</p></div></div></section>
<p class="footer-note">限制：缺少历史订单簿，因此动态调整仅覆盖波动率；历史闪崩样本尚无独立事件标签；当前实验没有证明动态基线能够改善实际交易损失或滑点。</p>
<script type="application/json" id="reviewed-data">$embedded</script>
<script>
const reviewed=JSON.parse(document.getElementById('reviewed-data').textContent);document.querySelectorAll('[data-filter]').forEach(function(button){button.addEventListener('click',function(){document.querySelectorAll('[data-filter]').forEach(function(x){x.classList.remove('active')});button.classList.add('active');const value=button.dataset.filter;document.querySelectorAll('tbody tr[data-regime], .score-row[data-regime]').forEach(function(row){row.hidden=value!=='all'&&row.dataset.regime!==value})})});const sensitivity=reviewed.multi_asset_sensitivity||{assets:[]};const assetSelect=document.getElementById('asset-select');const eventSelect=document.getElementById('event-select');let selectedHalfLife=30;function n(value,digits){return typeof value==='number'&&Number.isFinite(value)?value.toFixed(digits===undefined?4:digits):'—'}function activeAsset(){return sensitivity.assets.find(function(item){return item.pair===assetSelect.value})}function refreshEvents(){const asset=activeAsset();eventSelect.innerHTML='';(asset&&asset.samples||[]).forEach(function(sample,index){const option=document.createElement('option');option.value=String(index);option.textContent=sample.event_time_utc.slice(0,16).replace('T',' ')+' · '+sample.sample_type;eventSelect.appendChild(option)});if(assetSelect.value==='BTC-USD'){const samples=asset&&asset.samples||[];const preferred=samples.findIndex(function(item){return item.event_time_utc.indexOf('2021-12-04')>=0&&item.sample_type==='flash_crash'});if(preferred>=0)eventSelect.value=String(preferred)}updateHistorical()}function updateHistorical(){const asset=activeAsset();if(!asset||!asset.samples.length)return;const sample=asset.samples[Number(eventSelect.value)||0];const method=sample.half_lives.find(function(item){return Number(item.half_life_days)===selectedHalfLife});const raw=sample.raw_baseline||{};const adjusted=method&&method.baseline||{};const rawZ=raw.z_score;const adjustedZ=adjusted.z_score;document.getElementById('historical-title').textContent=sample.pair+' · '+sample.event_time_utc;document.getElementById('historical-subtitle').textContent='5m收益率 '+n(sample.return_5min_pct,3)+'% · 24h波动率 '+n(sample.rv_24h_pct,3)+'%';document.getElementById('historical-regime').textContent=sample.market_regime;document.getElementById('historical-sample-type').textContent=sample.sample_type;document.getElementById('raw-z').textContent=n(rawZ);document.getElementById('adjusted-z').textContent=n(adjustedZ);document.getElementById('adjusted-method').textContent=selectedHalfLife+'天 EWMA';document.getElementById('raw-mean').textContent=n(raw.historical_mean);document.getElementById('raw-std').textContent=n(raw.historical_std);document.getElementById('raw-samples').textContent=String(raw.sample_count===undefined?'—':raw.sample_count);document.getElementById('adjusted-mean').textContent=n(adjusted.historical_mean);document.getElementById('adjusted-std').textContent=n(adjusted.historical_std);document.getElementById('effective-samples').textContent=n(adjusted.effective_sample_size,2);const max=Math.max(Math.abs(rawZ||0),Math.abs(adjustedZ||0),0.001);document.getElementById('raw-bar').style.width=(Math.abs(rawZ||0)/max*100)+'%';document.getElementById('adjusted-bar').style.width=(Math.abs(adjustedZ||0)/max*100)+'%';document.getElementById('raw-bar-value').textContent=n(rawZ,3);document.getElementById('adjusted-bar-value').textContent=n(adjustedZ,3);const evidence=document.getElementById('historical-evidence');evidence.className='evidence '+(sample.sample_type==='flash_crash'?'historical':'research');evidence.textContent=sample.sample_type==='flash_crash'?'真实历史闪崩价格信号':'Research-only '+sample.sample_type;let message='';if(method&&method.formal_adjustment_applied){message='正式动态基线已应用；Raw 闪崩警报保持不变。'}else if(method&&method.research_only){message='Research-only 参数对照；不会反向修改原始市场状态。'}else{message='动态基线未应用。'}if(method&&method.fallback_reason)message+=' 回退原因：'+method.fallback_reason;document.getElementById('historical-decision').textContent=message}assetSelect.addEventListener('change',refreshEvents);eventSelect.addEventListener('change',updateHistorical);document.querySelectorAll('.half-life').forEach(function(button){button.addEventListener('click',function(){selectedHalfLife=Number(button.dataset.halfLife);document.querySelectorAll('.half-life').forEach(function(x){x.classList.remove('active')});button.classList.add('active');updateHistorical()})});if(Array.from(assetSelect.options).some(function(x){return x.value==='BTC-USD'}))assetSelect.value='BTC-USD';refreshEvents();
</script></main></body></html>''')
    return template.substitute(
        generated_at=escape(snapshot["generated_at_utc"]), venue=escape(live["venue"]),
        amount=f"{amount:,.0f}", evaluated_at=escape(live["evaluated_at_utc"]), total=total,
        normal_count=counts.get("normal", 0), flash_count=counts.get("flash_crash", 0),
        thin_count=counts.get("thin_execution_liquidity", 0), unknown_count=counts.get("unknown", 0),
        normal_width=f'{widths["normal"]:.2f}', flash_width=f'{widths["flash_crash"]:.2f}',
        thin_width=f'{widths["thin_execution_liquidity"]:.2f}', unknown_width=f'{widths["unknown"]:.2f}',
        live_rows="".join(live_rows), live_baseline_rows=_live_baseline_rows(rows),
        contribution_styles=CONTRIBUTION_STYLES,
        market_summary=_market_risk_summary(comparisons, live.get("narrative")),
        risk_contribution_section=risk_contribution_section,
        asset_options=asset_options, window_comparison=window_comparison, replay_html=replay_html,
        asset_count=len(available_assets), flash_samples=flash_samples, rapid_samples=rapid_samples,
        normal_samples=normal_samples, tests_passed=tests_passed, sensitivity_rows=sensitivity_html,
        coverage_rows="".join(coverage_rows), sol_counterexample=sol_html, embedded=embedded,
    )
