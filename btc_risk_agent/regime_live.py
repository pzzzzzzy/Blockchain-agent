"""Read-only bridge from live market data to the independent regime module."""

import asyncio
import math
from typing import Any, Dict

import httpx

from .analytics import relative_anomaly, simulate_execution, volatility_metrics
from .clients import MarketDataClient
from .engine import evidence_finding, execution_finding, overall_decision, volatility_finding
from .history import HistoryStore
from .models import AssessmentRequest, GateStatus, utcnow
from .portfolio import describe_contribution, is_score_rankable, score_findings
from .quality import assess_quality
from .regime import RegimeInputs, detect_market_regime, five_minute_return_pct


def ordered_live_comparisons(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort market snapshot rows by comparison score, with unranked pairs last."""
    return sorted(
        (row for row in rows if row.get("comparison") is not None),
        key=lambda row: (
            row["comparison"]["risk_score"] is None,
            row["comparison"]["risk_score"] or 0,
            row["pair"],
        ),
    )


async def assess_live_regime(
    client: httpx.AsyncClient, request: AssessmentRequest, history: HistoryStore
) -> Dict[str, Any]:
    """Assess market regime and score a spot trade from the same market snapshot."""
    market = MarketDataClient(client)
    created_at = utcnow()
    try:
        bundle_result, quote_result = await asyncio.gather(
            market.fetch_market_bundle(request.venue, request.pair),
            market.cross_source_quote(request.venue, request.pair),
            return_exceptions=True,
        )
        if isinstance(bundle_result, BaseException):
            raise bundle_result
        book, candles = bundle_result
        reference_quote = None if isinstance(quote_result, BaseException) else quote_result

        volatility = volatility_metrics(candles, created_at)
        rv_history = [
            value
            for value in history.values(
                request.venue.value, request.pair, "rv_24h_pct", 180, created_at.date()
            )
            if math.isfinite(value) and value >= 0
        ]
        execution = simulate_execution(request, book)
        gate = assess_quality(
            book=book,
            volatility=volatility,
            execution=execution,
            reference_quote=reference_quote,
            history_days=len(rv_history),
            chain=None,
            chain_required=False,
            evaluated_at=utcnow(),
        )
        critical_checks = {"order_book_age", "candle_window_24h"}
        critical_data_available = all(
            check.status != GateStatus.FAIL
            for check in gate.checks
            if check.name in critical_checks
        )
        anomaly = relative_anomaly(volatility.metrics["rv_24h_pct"], rv_history)
        regime = detect_market_regime(
            RegimeInputs(
                return_5min_pct=five_minute_return_pct(candles, created_at),
                volatility_z_score=anomaly["z_score"],
                coverage_ratio=execution.coverage_ratio,
                spread_pct=execution.spread_pct,
                book_impact_pct=execution.book_impact_pct,
                data_quality=gate.status,
                critical_data_available=critical_data_available,
            )
        )
        comparison = None
        if not request.involves_onchain_transfer:
            findings = [
                execution_finding(request, execution, book.source_time, gate.confidence),
                volatility_finding(request, volatility, rv_history, gate.confidence),
                evidence_finding(gate, created_at),
            ]
            overall, recommendation = overall_decision(gate, findings)
            comparison = {"risk_score": None, "score_breakdown": []}
            if is_score_rankable(gate.status, overall):
                score, breakdown = score_findings(request.max_total_cost_pct, gate, findings)
                findings_by_key = {finding.category: finding for finding in findings}
                comparison = {
                    "risk_score": score,
                    "overall_level": overall.value,
                    "recommendation": recommendation,
                    "score_breakdown": [part.model_dump(mode="json") for part in breakdown],
                    "score_details": {
                        part.key: describe_contribution(
                            part, findings_by_key[part.key], gate, request.max_total_cost_pct
                        )
                        for part in breakdown
                    },
                }
        return {
            "pair": request.pair,
            "evaluated_at": created_at.isoformat(),
            "market_regime": regime.market_regime.value,
            "triggered_signals": regime.triggered_signals,
            "reason": regime.reason,
            "key_metrics": regime.key_metrics,
            "current_rv_24h_pct": volatility.metrics["rv_24h_pct"],
            "data_quality": gate.status.value,
            "confidence": gate.confidence,
            "history_days": len(rv_history),
            "comparison": comparison,
        }
    except Exception as exc:
        return {
            "pair": request.pair,
            "evaluated_at": created_at.isoformat(),
            "market_regime": "unknown",
            "triggered_signals": ["market_data_unavailable"],
            "reason": f"Live market data could not be assessed: {exc}",
            "key_metrics": {},
            "current_rv_24h_pct": None,
            "data_quality": GateStatus.FAIL.value,
            "confidence": 0.0,
            "history_days": 0,
            "comparison": (
                None if request.involves_onchain_transfer
                else {"risk_score": None, "score_breakdown": []}
            ),
        }
