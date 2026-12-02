from decimal import Decimal
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from btc_risk_agent.main import app
from btc_risk_agent.models import AssessmentResponse, PairComparison, utcnow
from btc_risk_agent.portfolio import (
    comparison_score, render_batch_html, render_batch_markdown, score_comparison,
)


def assessment(
    *, pair="BTC-USD", cost=0.50, limit=0.80, coverage=1, percentile=90, rv24=2,
    confidence=0.98, status="PASS", checks=(), settlement=None,
):
    def finding(category, metrics, level="low", summary=""):
        return dict(
            category=category, level=level, title=category, summary=summary, metrics=metrics,
            threshold="", source=[], data_time=None, recommendations=[],
            resolution_conditions=[], confidence=confidence or 0,
        )

    findings = [] if status == "FAIL" else [
        finding("execution", {
            "total_cost_pct": cost, "coverage_ratio": coverage, "spread_cost_pct": 0.04,
            "book_impact_pct": 0.06, "trading_fee_pct": 0.40, "trading_fee_basis": "用户提供",
        }),
        finding("volatility", {
            "historical_percentile": percentile, "rv_24h_pct": rv24, "history_days": 45,
        }),
    ]
    if confidence is not None:
        findings.append(finding("evidence", {}))
    if settlement:
        findings.append(finding("settlement", {"applicable": True}, level=settlement))
    return AssessmentResponse(
        assessment_id=pair, created_at=utcnow(),
        request=dict(pair=pair, side="buy", amount=100, venue="coinbase", max_total_cost_pct=limit),
        gate=dict(status=status, confidence=confidence or 0, checks=checks),
        overall_level="unknown" if status == "FAIL" else "low",
        recommendation="", findings=findings, evidence={}, report_markdown="", limitations=[],
    )


@pytest.mark.parametrize(("inputs", "expected_total", "points"), [
    ({}, 60, (22.50, 36, 1.50)),
    ({"percentile": 50}, 44, (22.50, 20, 1.50)),
    ({"cost": 0.70}, 69, (31.50, 36, 1.50)),
    ({"status": "DEGRADED", "confidence": 0.86}, 67.50, (22.50, 36, 9)),
    ({"cost": 0.80}, 73.50, (36, 36, 1.50)),
    ({"cost": 0.88}, 78.45, (40.95, 36, 1.50)),
    ({"percentile": 0}, 24, (22.50, 0, 1.50)),
    ({"percentile": None}, 56, (22.50, 32, 1.50)),
    ({"coverage": 0.50}, 82.50, (45, 36, 1.50)),
    ({"status": "FAIL", "confidence": 0}, 92, (45, 32, 15)),
    ({"settlement": "low"}, 51, (17.50, 27, 5, 1.50)),
    ({"settlement": "unknown"}, 62, (17.50, 27, 16, 1.50)),
    ({"limit": 1, "cost": 0.0015, "percentile": 50.01}, 21.56, (0.06, 20, 1.50)),
])
def test_score_keeps_baseline_total_and_reconciles_contributions(inputs, expected_total, points):
    result = assessment(**inputs)
    total, parts = score_comparison(result)
    assert total == comparison_score(result) == expected_total
    assert tuple(part.contribution_points for part in parts) == points
    assert sum(Decimal(str(part.contribution_points)) for part in parts) == Decimal(str(total))


@pytest.mark.parametrize(("inputs", "key", "basis", "reason"), [
    ({"cost": 0.80}, "execution", "calculated", "cost_ratio"),
    ({"coverage": 0, "cost": None}, "execution", "fallback", "insufficient_book_depth"),
    ({"cost": None}, "execution", "fallback", "execution_metrics_unavailable"),
    ({"percentile": 0}, "volatility", "calculated", "historical_percentile"),
    ({"percentile": None}, "volatility", "fallback", "percentile_unavailable"),
    ({"status": "FAIL", "confidence": None}, "evidence", "calculated", "gate_floor"),
    ({"confidence": None}, "evidence", "fallback", "evidence_unavailable"),
    ({"confidence": 0.75}, "evidence", "calculated", "confidence_penalty"),
    ({"settlement": "unknown"}, "settlement", "fallback", "settlement_unknown"),
])
def test_component_reason(inputs, key, basis, reason):
    _, parts = score_comparison(assessment(**inputs))
    component = next(part for part in parts if part.key == key)
    assert (component.basis, component.reason_code) == (basis, reason)


@pytest.mark.parametrize(("rv24", "reason"), [
    (None, "volatility_window_incomplete"),
    (2, "history_insufficient"),
])
def test_volatility_reason_prioritizes_window(rv24, reason):
    check = dict(name="historical_baseline", status="DEGRADED", detail="有效历史样本不足")
    _, parts = score_comparison(assessment(percentile=None, rv24=rv24, checks=[check]))
    assert parts[1].reason_code == reason


def test_batch_endpoint_reports_same_weights_and_points(monkeypatch):
    stale = dict(name="reference_freshness", status="DEGRADED", detail="参考报价过期")
    results = {
        "BTC-USD": assessment(settlement="high", status="DEGRADED", confidence=0.86, checks=[stale]),
        "ETH-USD": assessment(pair="ETH-USD", cost=0.80),
    }
    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service, "assess", AsyncMock(side_effect=lambda request, **_: results[request.pair]))
        monkeypatch.setattr(service.narrator, "provider", "off")
        response = client.post("/batch-risk-assessments", json={"pairs": ["ETH-USD", "BTC-USD"]})

    assert response.status_code == 200
    batch = response.json()
    first, second = batch["comparisons"]
    assert (first["pair"], first["rank"], first["risk_score"]) == ("BTC-USD", 1, 71.5)
    assert (second["pair"], second["rank"], second["risk_score"]) == ("ETH-USD", 2, 73.5)
    assert first["assessment"]["overall_level"] == second["assessment"]["overall_level"] == "low"
    expected = [
        ("execution", 0.35, 17.50), ("volatility", 0.30, 27.00),
        ("settlement", 0.20, 18.00), ("evidence", 0.15, 9.00),
    ]
    assert [(p["key"], p["weight"], p["contribution_points"]) for p in first["score_breakdown"]] == expected
    html = batch["report_html"]
    markdown = batch["report_markdown"]
    for key, weight, points in expected:
        assert f'class="{key}" style="width:{points:.2f}%"' in html
        assert f"| {weight:.0%} | {points:.2f} |" in markdown
        assert f"权重 {weight:.0%} → 贡献 {points:.2f} 分" in html
    for report in (markdown, html):
        assert "参考报价过期" in report
        assert "最大贡献：成交成本、市场波动（36.00 分）" in report
        assert "估算滑点 0.100%" in report
    assert "<details><summary>查看计算明细" in html


@pytest.mark.parametrize("case", ["missing_book", "all_failed", "stale_low_score"])
def test_batch_failure_excludes_unknown_pairs_from_ranking(monkeypatch, case):
    all_failed = case == "all_failed"
    offline = dict(name="order_book", status="FAIL", detail="订单簿不可用")
    results = {
        "BTC-USD": assessment(status="FAIL", confidence=0, checks=[offline]),
        "ETH-USD": (
            assessment(pair="ETH-USD", status="FAIL", confidence=0, checks=[offline])
            if all_failed else assessment(pair="ETH-USD")
        ),
    }
    if case == "stale_low_score":
        # A stale book can still produce a score lower than a usable snapshot.
        findings = assessment(cost=0.1, percentile=0).findings
        results["BTC-USD"] = results["BTC-USD"].model_copy(update={"findings": findings})
    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service, "assess", AsyncMock(side_effect=lambda request, **_: results[request.pair]))
        monkeypatch.setattr(service.narrator, "provider", "ollama" if all_failed else "off")
        post = AsyncMock(side_effect=AssertionError("unexpected LLM request"))
        monkeypatch.setattr(service.narrator.client, "post", post)
        response = client.post("/batch-risk-assessments", json={"pairs": ["ETH-USD", "BTC-USD"]})

    assert response.status_code == 200
    batch = response.json()
    expected_order = ["BTC-USD", "ETH-USD"] if all_failed else ["ETH-USD", "BTC-USD"]
    assert [item["pair"] for item in batch["comparisons"]] == expected_order
    failed = next(item for item in batch["comparisons"] if item["pair"] == "BTC-USD")
    assert failed["rank"] is None
    assert failed["assessment"]["overall_level"] == "unknown"
    if case == "stale_low_score":
        assert failed["risk_score"] < batch["comparisons"][0]["risk_score"]
    else:
        assert failed["risk_score"] == 92
    expected_pair = None if all_failed else "ETH-USD"
    assert batch["lowest_risk_pair"] == batch["highest_risk_pair"] == expected_pair
    assert [item["rank"] for item in batch["comparisons"]] == (
        [None, None] if all_failed else [1, None]
    )
    assert all("相对风险最高" not in batch[field] for field in ("report_html", "report_markdown"))
    assert batch["llm_narrative"]["used_llm"] is False
    post.assert_not_awaited()
    for field in ("report_html", "report_markdown"):
        assert "证据不足 · 总体风险未知" in batch[field]
        assert "订单簿不可用" in batch[field]
        assert "不参与排名" in batch[field]
        if all_failed:
            assert "本批次无可靠风险结论" in batch[field]
        else:
            assert "唯一可排名交易对：ETH-USD（60.00/100）" in batch[field]
    assert "| — | BTC-USD |" in batch["report_markdown"]
    assert "<td>—</td><th>BTC-USD</th>" in batch["report_html"]


def test_legacy_record_renders_historical_total_without_breakdown():
    item = PairComparison(rank=1, pair="BTC-USD", risk_score=60, assessment=assessment())
    for report in (render_batch_markdown([item], None), render_batch_html([item], None, "")):
        assert "60.00/100" in report
        assert "贡献明细不可用" in report
