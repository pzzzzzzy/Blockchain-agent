import asyncio
import math
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Dict, Optional

import httpx

from .analytics import simulate_execution, volatility_metrics
from .clients import ChainDataClient, DataSourceError, MarketDataClient
from .config import settings
from .engine import (
    evidence_finding,
    execution_finding,
    overall_decision,
    settlement_finding,
    volatility_finding,
)
from .history import HistoryStore
from .llm import LocalDeepSeekNarrator
from .models import (
    AssessmentRequest,
    AssessmentResponse,
    BatchAssessmentRequest,
    BatchAssessmentResponse,
    GateStatus,
    QualityResult,
    PairComparison,
    RiskLevel,
    SourceCheck,
    utcnow,
)
from .portfolio import is_rankable, render_batch_html, render_batch_markdown, score_comparison
from .quality import assess_quality, cross_source_timing_checks
from .report import render_report


class RiskAssessmentService:
    def __init__(self, http_client: httpx.AsyncClient, history: Optional[HistoryStore] = None):
        self.http_client = http_client
        self.market = MarketDataClient(http_client)
        self.chain = ChainDataClient(http_client)
        self.narrator = LocalDeepSeekNarrator(http_client)
        self.history = history or HistoryStore()
        self.assessments: Dict[str, AssessmentResponse] = {}
        self.batch_assessments: Dict[str, BatchAssessmentResponse] = {}

    async def assess(self, request: AssessmentRequest, use_llm: bool = True) -> AssessmentResponse:
        assessment_id = str(uuid.uuid4())
        created_at = utcnow()
        chain_supported = request.pair.split("-", 1)[0] == "BTC"
        chain_task = (
            asyncio.create_task(self.chain.fetch())
            if request.involves_onchain_transfer and chain_supported
            else None
        )
        cross_task = None
        try:
            market_task = asyncio.create_task(self.market.fetch_market_bundle(request.venue, request.pair))
            cross_task = asyncio.create_task(self.market.cross_source_quote(request.venue, request.pair))
            book, candles = await market_task
            try:
                reference_quote = await cross_task
            except DataSourceError:
                reference_quote = None
            if chain_task:
                try:
                    chain = await chain_task
                except Exception:
                    chain = None
            else:
                chain = None
        except Exception as exc:
            if chain_task and not chain_task.done():
                chain_task.cancel()
            if cross_task and not cross_task.done():
                cross_task.cancel()
            response = self._failed_response(assessment_id, created_at, request, exc)
            self.assessments[assessment_id] = response
            return response

        # Pin the candle cutoff before fetching so a request crossing a close boundary
        # cannot include a candle that was still open when the assessment started.
        current_volatility = volatility_metrics(candles, created_at)
        history_values = self.history.values(
            request.venue.value,
            request.pair,
            "rv_24h_pct",
            180,
            before_day=created_at.date(),
        )
        history_values = [value for value in history_values if math.isfinite(value) and value >= 0]
        volume_history_values = self.history.values(
            request.venue.value,
            request.pair,
            "volume_24h",
            180,
            before_day=created_at.date(),
        )

        # Refresh executable liquidity last so report assembly and slower chain calls
        # cannot make an otherwise-valid two-second snapshot stale before the gate.
        book_age = max(0.0, (utcnow() - book.source_time).total_seconds())
        if book_age > settings.book_max_age_seconds * 0.75:
            try:
                book = await self.market.fetch_order_book(request.venue, request.pair)
            except DataSourceError:
                # Keep the previous snapshot; the quality gate will explicitly degrade it.
                pass
        quote_evaluated_at = utcnow()
        if reference_quote is not None:
            timing = cross_source_timing_checks(book.to_quote(), reference_quote, quote_evaluated_at)
            if any(
                check.status == GateStatus.DEGRADED
                and check.name in {"cross_source_reference_age", "cross_source_time_skew"}
                for check in timing
            ):
                refreshed_book, refreshed_reference = await asyncio.gather(
                    self.market.fetch_order_book(request.venue, request.pair),
                    self.market.cross_source_quote(request.venue, request.pair),
                    return_exceptions=True,
                )
                # A failed request leaves the previous snapshot available for revalidation.
                if not isinstance(refreshed_book, DataSourceError):
                    if isinstance(refreshed_book, BaseException):
                        raise refreshed_book
                    book = refreshed_book
                if not isinstance(refreshed_reference, DataSourceError):
                    if isinstance(refreshed_reference, BaseException):
                        raise refreshed_reference
                    reference_quote = refreshed_reference
                quote_evaluated_at = utcnow()

        primary_quote = book.to_quote()
        execution = simulate_execution(request, book)
        gate = assess_quality(
            book=book,
            volatility=current_volatility,
            execution=execution,
            reference_quote=reference_quote,
            history_days=len(history_values),
            chain=chain,
            chain_required=request.involves_onchain_transfer,
            chain_supported=chain_supported,
            evaluated_at=quote_evaluated_at,
        )

        findings = [
            execution_finding(request, execution, book.source_time, gate.confidence),
            volatility_finding(
                request,
                current_volatility,
                history_values,
                gate.confidence,
                volume_history_values,
            ),
            settlement_finding(request, chain, gate.confidence),
            evidence_finding(gate, created_at),
        ]
        overall, recommendation = overall_decision(gate, findings)
        narrative = (
            await self.narrator.explain(request, gate.status, overall, recommendation, findings)
            if use_llm
            else None
        )
        report = render_report(
            request, gate.status, overall, recommendation, findings, narrative
        )
        evidence = {
            "primary_market_source": book.source,
            "book_source_time": book.source_time.isoformat(),
            "book_levels": {"bids": len(book.bids), "asks": len(book.asks)},
            "candle_count": len(candles.candles),
            "candle_interval_seconds": candles.interval_seconds,
            "evaluated_at": created_at.isoformat(),
            "window_coverage": {
                name: asdict(window) for name, window in current_volatility.windows.items()
            },
            "quote_evaluated_at": quote_evaluated_at.isoformat(),
            "primary_quote": primary_quote.model_dump(mode="json"),
            "reference_quote": reference_quote.model_dump(mode="json") if reference_quote else None,
            "cross_source": reference_quote.source if reference_quote else None,
            "cross_source_mid": reference_quote.price if reference_quote else None,
            "cross_source_time": reference_quote.timestamp.isoformat() if reference_quote else None,
            "chain_source": chain.source if chain else None,
        }
        limitations = [
            "报告不预测价格方向。",
            "交易手续费未提供时使用保守公开档位估算。",
            "链上确认时间是概率区间，不是承诺。",
            "结论仅适用于指定交易场所、交易对、金额和数据时点。",
        ]
        response = AssessmentResponse(
            assessment_id=assessment_id,
            created_at=created_at,
            request=request,
            gate=gate,
            overall_level=overall,
            recommendation=recommendation,
            findings=findings,
            llm_narrative=narrative,
            evidence=evidence,
            report_markdown=report,
            limitations=limitations,
        )
        self.assessments[assessment_id] = response

        rv_24h = current_volatility.metrics["rv_24h_pct"]
        if rv_24h is not None:
            self.history.upsert(
                request.venue.value,
                request.pair,
                created_at.date(),
                "rv_24h_pct",
                rv_24h,
                candles.source,
            )
        volume_24h = current_volatility.metrics["volume_24h"]
        if volume_24h is not None:
            self.history.upsert(
                request.venue.value,
                request.pair,
                created_at.date(),
                "volume_24h",
                volume_24h,
                candles.source,
            )
        return response

    async def assess_batch(self, request: BatchAssessmentRequest) -> BatchAssessmentResponse:
        batch_id = str(uuid.uuid4())
        created_at = utcnow()
        semaphore = asyncio.Semaphore(4)

        async def assess_pair(pair: str) -> AssessmentResponse:
            async with semaphore:
                payload = AssessmentRequest(
                    pair=pair,
                    side=request.side,
                    amount=request.amount_per_pair,
                    amount_unit="USD",
                    venue=request.venue,
                    order_type=request.order_type,
                    limit_price=request.limit_price,
                    max_total_cost_pct=request.max_total_cost_pct,
                    trading_fee_pct=request.trading_fee_pct,
                    involves_onchain_transfer=request.involves_onchain_transfer,
                    expected_confirmation_minutes=request.expected_confirmation_minutes,
                    risk_preference=request.risk_preference,
                )
                return await self.assess(payload, use_llm=False)

        assessments = await asyncio.gather(*(assess_pair(pair) for pair in request.pairs))
        scored = sorted(
            ((is_rankable(assessment), score_comparison(assessment), assessment)
             for assessment in assessments),
            key=lambda item: (not item[0], item[1][0], item[2].request.pair),
        )
        comparisons = [
            PairComparison(
                rank=index if rankable else None,
                pair=assessment.request.pair,
                risk_score=score,
                assessment=assessment,
                score_breakdown=breakdown,
            )
            for index, (rankable, (score, breakdown), assessment) in enumerate(scored, 1)
        ]
        ranked = [item for item in comparisons if item.rank is not None]
        narrative = await self.narrator.explain_portfolio(comparisons)
        response = BatchAssessmentResponse(
            batch_id=batch_id,
            created_at=created_at,
            request=request,
            lowest_risk_pair=ranked[0].pair if ranked else None,
            highest_risk_pair=ranked[-1].pair if ranked else None,
            comparisons=comparisons,
            llm_narrative=narrative,
            report_markdown=render_batch_markdown(comparisons, narrative),
            report_html=render_batch_html(comparisons, narrative, created_at.isoformat()),
            limitations=[
                "风险分数只用于同批次横向比较，不是收益预测。",
                "默认比较交易所内成交，不涉及链上转账。",
                "非BTC资产未接入原生链结算数据时，不会使用BTC mempool代替。",
            ],
        )
        self.batch_assessments[batch_id] = response
        return response

    def get(self, assessment_id: str) -> Optional[AssessmentResponse]:
        return self.assessments.get(assessment_id)

    def _failed_response(
        self,
        assessment_id: str,
        created_at: datetime,
        request: AssessmentRequest,
        exc: Exception,
    ) -> AssessmentResponse:
        source = exc.source if isinstance(exc, DataSourceError) else "market_data"
        detail = exc.message if isinstance(exc, DataSourceError) else str(exc)
        gate = QualityResult(
            status=GateStatus.FAIL,
            confidence=0.0,
            checks=[SourceCheck(name=source, status=GateStatus.FAIL, detail=detail)],
        )
        finding = evidence_finding(gate, created_at)
        recommendation = "证据不足，暂时无法给出可靠风险评级。"
        report = render_report(request, gate.status, RiskLevel.UNKNOWN, recommendation, [finding])
        return AssessmentResponse(
            assessment_id=assessment_id,
            created_at=created_at,
            request=request,
            gate=gate,
            overall_level=RiskLevel.UNKNOWN,
            recommendation=recommendation,
            findings=[finding],
            llm_narrative=None,
            evidence={"failed_source": source, "error": detail},
            report_markdown=report,
            limitations=["核心市场数据不可用，未执行风险计算。"],
        )

    async def source_health(self) -> Dict[str, Dict]:
        endpoints = {
            "coinbase": "https://api.exchange.coinbase.com/time",
            "kraken": "https://api.kraken.com/0/public/Time",
            "mempool.space": "https://mempool.space/api/v1/fees/recommended",
            "blockstream": "https://blockstream.info/api/blocks/tip/height",
            "gemini": "https://api.gemini.com/v1/pubticker/btcusd",
        }

        async def check(name: str, url: str):
            started = asyncio.get_running_loop().time()
            try:
                response = await self.http_client.get(url)
                latency = (asyncio.get_running_loop().time() - started) * 1000
                return name, {"ok": response.status_code == 200, "status_code": response.status_code, "latency_ms": round(latency, 1)}
            except Exception as exc:
                return name, {"ok": False, "error": str(exc)}

        results = await asyncio.gather(*(check(name, url) for name, url in endpoints.items()))
        return dict(results)

    async def llm_health(self) -> Dict:
        return await self.narrator.health()
