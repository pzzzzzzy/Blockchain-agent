from datetime import datetime, timezone
import json

import httpx
import pytest

from btc_risk_agent.llm import LocalDeepSeekNarrator
from btc_risk_agent.models import (
    AssessmentRequest,
    GateStatus,
    RiskFinding,
    RiskLevel,
)


def findings():
    now = datetime.now(timezone.utc)
    return [
        RiskFinding(
            category=category,
            level=RiskLevel.MEDIUM,
            title=category,
            summary=f"{category} summary",
            metrics={"value": 1},
            threshold="locked threshold",
            source=["test"],
            data_time=now,
            recommendations=[f"{category} action"],
            resolution_conditions=["condition"],
            confidence=0.9,
        )
        for category in ("execution", "volatility", "settlement", "evidence")
    ]


@pytest.mark.asyncio
async def test_local_deepseek_structured_narrative():
    draft = {
        "executive_summary": "按锁定结论谨慎执行。",
        "risk_explanations": {
            "execution": "成交成本解释",
            "volatility": "波动解释",
            "settlement": "结算解释",
            "evidence": "证据解释",
        },
        "action_plan": ["先检查成本"],
        "caveats": ["不预测价格"],
    }

    def handler(request: httpx.Request):
        body = json.loads(request.content)
        assert body["model"] == "deepseek-r1:1.5b-local"
        assert body["think"] is False
        assert body["format"]["type"] == "object"
        return httpx.Response(200, json={"message": {"content": json.dumps(draft, ensure_ascii=False)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        narrator = LocalDeepSeekNarrator(client, base_url="http://ollama.test")
        result = await narrator.explain(
            AssessmentRequest(side="buy", amount=100, amount_unit="USD", venue="kraken"),
            GateStatus.PASS,
            RiskLevel.MEDIUM,
            "locked recommendation",
            findings(),
        )
    assert result.used_llm is True
    assert result.provider == "ollama"
    assert set(result.risk_explanations) >= {"execution", "volatility", "settlement", "evidence"}
    assert result.risk_explanations["evidence"] == "evidence summary"
    assert result.executive_summary.startswith("locked recommendation")
    assert set(result.action_plan) <= {f"{category} action" for category in ("execution", "volatility", "settlement", "evidence")}


@pytest.mark.asyncio
async def test_llm_failure_falls_back_without_changing_findings():
    def handler(request: httpx.Request):
        return httpx.Response(503, text="offline")

    original = findings()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        narrator = LocalDeepSeekNarrator(client, base_url="http://ollama.test")
        result = await narrator.explain(
            AssessmentRequest(side="buy", amount=100, amount_unit="USD", venue="kraken"),
            GateStatus.PASS,
            RiskLevel.HIGH,
            "locked recommendation",
            original,
        )
    assert result.used_llm is False
    assert result.provider == "deterministic-template"
    assert result.risk_explanations["execution"] == "execution summary"
    assert [finding.level for finding in original] == [RiskLevel.MEDIUM] * 4
