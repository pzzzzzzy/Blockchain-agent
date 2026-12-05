"""Local open-source LLM narration. It never calculates or changes risk levels."""

import json
from typing import List, Optional

import httpx
from pydantic import BaseModel, Field, ValidationError

from .config import settings
from .models import (
    AssessmentRequest,
    BatchNarrative,
    GateStatus,
    LLMNarrative,
    PairComparison,
    RankedRisk,
    RiskFinding,
    RiskLevel,
)
from .portfolio import is_rankable, ranked_score_summary


class _NarrativeDraft(BaseModel):
    executive_summary: str
    action_plan: List[str] = Field(default_factory=list)


class _PortfolioDraft(BaseModel):
    executive_summary: str


class LocalDeepSeekNarrator:
    def __init__(
        self,
        client: httpx.AsyncClient,
        provider: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
    ):
        self.client = client
        self.provider = provider or settings.llm_provider
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.model = model or settings.llm_model
        self.timeout = timeout or settings.llm_timeout_seconds

    async def explain(
        self,
        request: AssessmentRequest,
        gate_status: GateStatus,
        overall: RiskLevel,
        recommendation: str,
        findings: List[RiskFinding],
    ) -> LLMNarrative:
        if self.provider in {"off", "disabled", "template"}:
            return self._fallback(findings, recommendation, "LLM_PROVIDER未启用本地模型")

        facts = {
            "request": request.model_dump(mode="json"),
            "gate_status": gate_status.value,
            "overall_level": overall.value,
            "locked_recommendation": recommendation,
            "locked_findings": [
                {
                    "category": finding.category,
                    "level": finding.level.value,
                    "summary": finding.summary,
                    "metrics": finding.metrics,
                    "threshold": finding.threshold,
                    "recommendations": finding.recommendations,
                    "resolution_conditions": finding.resolution_conditions,
                }
                for finding in findings
            ],
        }
        system = (
            "你是BTC风险报告解释Agent。所有风险等级、数值、阈值和结论已经由确定性程序锁定。"
            "你只能解释这些事实和整理行动步骤，不得修改等级，不得发明数字，不得预测价格方向，"
            "不得承诺链上确认时间。使用简洁中文，输出严格JSON。"
        )
        user = (
            "根据以下锁定事实生成一句简洁的executive_summary，并将已有建议原文按优先级"
            "放入action_plan。不要新增建议，不要复述全部指标。\n"
            + json.dumps(facts, ensure_ascii=False, separators=(",", ":"))
        )
        payload = {
            "model": self.model,
            "stream": False,
            # DeepSeek-R1 otherwise spends much of a small local model's token
            # budget on hidden reasoning. Risk facts are already calculated and
            # locked, so this layer only needs to produce the final explanation.
            "think": False,
            "format": _NarrativeDraft.model_json_schema(),
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "options": {"temperature": 0.1, "num_predict": 900},
        }
        try:
            response = await self.client.post(
                f"{self.base_url}/api/chat", json=payload, timeout=self.timeout
            )
            response.raise_for_status()
            content = response.json()["message"]["content"]
            draft = _NarrativeDraft.model_validate_json(content)
            locked_explanations = {
                finding.category: finding.summary for finding in findings
            }
            allowed_actions = []
            for finding in findings:
                for action in finding.recommendations:
                    if action and action not in allowed_actions:
                        allowed_actions.append(action)
            ordered_actions = [
                action for action in draft.action_plan if action in allowed_actions
            ]
            ordered_actions.extend(
                action for action in allowed_actions if action not in ordered_actions
            )
            executive_summary = draft.executive_summary.strip()
            if recommendation not in executive_summary:
                executive_summary = f"{recommendation} {executive_summary}".strip()
            return LLMNarrative(
                provider="ollama",
                model=self.model,
                used_llm=True,
                executive_summary=executive_summary,
                # A small local model may paraphrase a PASS into a contradiction.
                # Keep the four calculated findings verbatim; the model's role is
                # narrative synthesis and prioritising only approved actions.
                risk_explanations=locked_explanations,
                action_plan=ordered_actions[:6],
                caveats=[
                    "风险等级由确定性规则计算，LLM不会修改结果。",
                    "报告不预测BTC价格方向。",
                    "链上确认时间只能表达为概率区间。",
                ],
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, ValidationError, json.JSONDecodeError) as exc:
            return self._fallback(findings, recommendation, str(exc))

    def _fallback(
        self, findings: List[RiskFinding], recommendation: str, reason: str
    ) -> LLMNarrative:
        explanations = {finding.category: finding.summary for finding in findings}
        actions = []
        caveats = []
        for finding in findings:
            for action in finding.recommendations:
                if action and action not in actions:
                    actions.append(action)
        for item in (
            "风险等级由确定性规则计算，模板不会修改结果。",
            "报告不预测BTC价格方向。",
            "链上确认时间只能表达为概率区间。",
        ):
            caveats.append(item)
        return LLMNarrative(
            provider="deterministic-template",
            model=self.model,
            used_llm=False,
            executive_summary=recommendation,
            risk_explanations=explanations,
            action_plan=actions[:6],
            caveats=caveats,
            fallback_reason=reason[:300],
        )

    async def health(self) -> dict:
        try:
            response = await self.client.get(f"{self.base_url}/api/tags", timeout=2)
            response.raise_for_status()
            models = [item.get("name") for item in response.json().get("models", [])]
            available = self.model in models or any(
                name and name.split(":", 1)[0] == self.model.split(":", 1)[0] for name in models
            )
            return {
                "ok": available,
                "provider": "ollama",
                "configured_model": self.model,
                "installed_models": models,
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": "ollama",
                "configured_model": self.model,
                "error": str(exc),
            }

    async def explain_portfolio(self, comparisons: List[PairComparison]) -> BatchNarrative:
        ranked = [
            RankedRisk(
                rank=item.rank, pair=item.pair, risk_score=item.risk_score,
                overall_level=item.assessment.overall_level, recommendation=item.assessment.recommendation,
            )
            for item in comparisons if is_rankable(item.assessment)
        ]
        return await self.explain_ranked_portfolio(ranked)

    async def explain_ranked_portfolio(self, ranked: List[RankedRisk]) -> BatchNarrative:
        locked_prefix = ranked_score_summary([(item.pair, item.risk_score) for item in ranked])
        if not ranked:
            return BatchNarrative(
                provider="deterministic-template",
                model=self.model,
                used_llm=False,
                executive_summary=locked_prefix,
                fallback_reason="所有交易对均未通过证据闸门",
            )
        if self.provider in {"off", "disabled", "template"}:
            return BatchNarrative(
                provider="deterministic-template",
                model=self.model,
                used_llm=False,
                executive_summary=locked_prefix,
                fallback_reason="LLM_PROVIDER未启用本地模型",
            )
        facts = [item.model_dump(mode="json", exclude_none=True) for item in ranked]
        payload = {
            "model": self.model,
            "stream": False,
            "think": False,
            "format": _PortfolioDraft.model_json_schema(),
            "messages": [
                {
                    "role": "system",
                    "content": "你是多交易对风险报告解释Agent。排名和分数已锁定，不得修改，不预测价格方向。输出严格JSON。",
                },
                {
                    "role": "user",
                    "content": "只针对所列交易对，用两句话概括风险分布和执行注意事项，不得新增数字。\n"
                    + json.dumps(facts, ensure_ascii=False, separators=(",", ":")),
                },
            ],
            "options": {"temperature": 0.1, "num_predict": 700},
        }
        try:
            response = await self.client.post(
                f"{self.base_url}/api/chat", json=payload, timeout=self.timeout
            )
            response.raise_for_status()
            draft = _PortfolioDraft.model_validate_json(response.json()["message"]["content"])
            summary = draft.executive_summary.strip()
            if not summary:
                raise ValueError("模型未返回摘要")
            if not summary.startswith(locked_prefix):
                summary = f"{locked_prefix} {summary}".strip()
            return BatchNarrative(
                provider="ollama",
                model=self.model,
                used_llm=True,
                executive_summary=summary,
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError, ValidationError, json.JSONDecodeError) as exc:
            return BatchNarrative(
                provider="deterministic-template",
                model=self.model,
                used_llm=False,
                executive_summary=locked_prefix,
                fallback_reason=str(exc)[:300],
            )
