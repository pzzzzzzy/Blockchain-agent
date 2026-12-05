import asyncio
import json
from argparse import Namespace
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from btc_risk_agent.clients import DataSourceError, MarketDataClient
from btc_risk_agent.history import HistoryStore, LEGACY_KRAKEN_ARCHIVE_SOURCE
from btc_risk_agent.llm import LocalDeepSeekNarrator
from btc_risk_agent.models import (
    AssessmentRequest,
    BatchAssessmentRequest,
    BookLevel,
    Candle,
    CandleSeries,
    MarketQuote,
    OrderBookSnapshot,
    QuoteTimestampType,
)
from btc_risk_agent.regime_dashboard import render_market_regime_dashboard
from btc_risk_agent.regime_live import assess_live_regime
from btc_risk_agent.service import RiskAssessmentService
from scripts import live_regime_dashboard
from scripts.live_regime_dashboard import attach_live_baselines


def test_dashboard_separates_live_and_historical_evidence():
    snapshot = {
        "generated_at_utc": "2026-12-01T00:00:00+00:00",
        "live_snapshot": {
            "venue": "kraken",
            "evaluated_at_utc": "2026-12-01T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD",
                "market_regime": "normal",
                "data_quality": "PASS",
                "confidence": 0.98,
                "triggered_signals": [],
                "key_metrics": {
                    "coverage_ratio": 50.0,
                    "book_impact_pct": 0.01,
                    "volatility_z_score": 1.0,
                    "return_5min_pct": -0.1,
                },
            }],
        },
        "historical_replay": {
            "source": {
                "window_start_utc": "2021-10-30T00:00:00Z",
                "window_end_utc": "2021-12-05T00:00:00Z",
            },
            "thresholds": {
                "return_5min_pct_lte": -3.0,
                "volatility_z_score_gte": 2.0,
            },
            "matches": [{
                "event_time_utc": "2021-12-04T05:25:00+00:00",
                "previous_close_usd": 48867.0,
                "current_close_usd": 47345.8,
                "return_5min_pct": -3.113,
                "volatility_z_score": 3.892,
                "prior_baseline_samples": 33,
                "triggered_signals": ["rapid_price_decline", "abnormal_volatility"],
            }],
        },
        "validation_matrix": [{
            "regime": "normal",
            "evidence_type": "真实实时行情",
            "validation": "已验证",
            "scope_note": "实时验证。",
        }],
    }
    html = render_market_regime_dashboard(snapshot)
    assert "多资产实时结果" in html
    assert "Historical Flash-Crash Replay" in html
    assert "不代表完整市场状态分类" in html
    assert "BTC-USD" in html
    assert "-3.113%" in html
    assert "此快照没有风险贡献度" in html


def test_dashboard_escapes_live_signal_text():
    snapshot = {
        "generated_at_utc": "2026-12-01T00:00:00+00:00",
        "live_snapshot": {
            "venue": "kraken",
            "evaluated_at_utc": "2026-12-01T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD",
                "market_regime": "unknown",
                "data_quality": "FAIL",
                "confidence": 0.0,
                "triggered_signals": ["<unsafe>"],
                "key_metrics": {},
            }],
        },
        "historical_replay": {
            "source": {"window_start_utc": "a", "window_end_utc": "b"},
            "thresholds": {"return_5min_pct_lte": -3.0, "volatility_z_score_gte": 2.0},
            "matches": [],
        },
        "validation_matrix": [],
    }
    html = render_market_regime_dashboard(snapshot)
    assert "&lt;unsafe&gt;" in html
    assert "<unsafe>" not in html


def test_dashboard_renders_v2_baseline_controls_and_counterexample():
    baseline = {
        "method": "calendar_ewma_half_life_30d",
        "historical_mean": 3.0,
        "historical_std": 1.0,
        "z_score": 3.0,
        "sample_count": 40,
        "effective_sample_size": 35.0,
        "is_reliable": True,
    }
    raw = {**baseline, "method": "equal_weight", "z_score": 2.5, "effective_sample_size": 40.0}
    flash = {
        "pair": "BTC-USD",
        "sample_type": "flash_crash",
        "event_time_utc": "2021-12-04T05:25:00+00:00",
        "return_5min_pct": -3.1,
        "rv_24h_pct": 6.8,
        "market_regime": "flash_crash",
        "prior_baseline_samples": 40,
        "raw_baseline": raw,
        "history_quality": {"warnings": []},
        "half_lives": [
            {"half_life_days": days, "baseline": {**baseline, "z_score": value},
             "formal_adjustment_applied": True, "research_only": False, "fallback_reason": None}
            for days, value in ((14, 3.4), (30, 3.0), (60, 2.8))
        ],
    }
    sol = {
        **flash,
        "pair": "SOL-USD",
        "sample_type": "rapid_decline_only",
        "market_regime": "normal",
        "raw_baseline": {**raw, "z_score": 1.9},
        "half_lives": [
            {"half_life_days": days, "baseline": {**baseline, "z_score": value},
             "formal_adjustment_applied": False, "research_only": True, "fallback_reason": None}
            for days, value in ((14, 4.1), (30, 2.7), (60, 2.2))
        ],
    }
    snapshot = {
        "generated_at_utc": "2026-12-02T00:00:00+00:00",
        "test_summary": {"passed": 48},
        "live_snapshot": {
            "venue": "kraken", "evaluated_at_utc": "2026-12-02T00:00:00+00:00",
            "request": {"amount_usd": 10_000},
            "results": [{
                "pair": "BTC-USD", "market_regime": "normal", "data_quality": "PASS",
                "confidence": 0.98, "triggered_signals": [], "key_metrics": {},
                "regime_aware_baseline": {
                    "status": "available", "market_regime": "normal",
                    "raw_baseline": raw, "adjusted_baseline": None,
                    "baseline_method": "equal_weight", "adjustment_applied": False,
                    "adjustment_reason": "Normal retains raw baseline.", "fallback_reason": None,
                    "history_quality": {"warnings": ["stale_history"], "latest_age_days": 14,
                                        "maximum_calendar_gap_days": 49},
                },
            }],
        },
        "historical_replay": {"matches": []},
        "historical_baseline_experiment": {
            "cache": {"window": {"start_utc": "2021-10-30Z", "end_utc": "2021-12-05Z"}},
            "event": {"prior_baseline_samples": 34},
            "baseline_result": {"raw_baseline": {**raw, "z_score": 3.956},
                                "adjusted_baseline": {**baseline, "z_score": 4.008}},
        },
        "multi_asset_sensitivity": {
            "assets": [
                {"pair": "BTC-USD", "status": "available_complete",
                 "cache": {"window": {"start_utc": "2021-07-01Z", "end_utc": "2022-01-01Z"},
                           "coverage": {"coverage_pct": 100.0, "missing_candles": 0}},
                 "samples": [flash]},
                {"pair": "SOL-USD", "status": "available_complete",
                 "cache": {"window": {}, "coverage": {"coverage_pct": 100.0, "missing_candles": 0}},
                 "samples": [sol]},
            ]
        },
    }

    html = render_market_regime_dashboard(snapshot)

    assert "Market Regime Monitor V2" in html
    assert 'id="asset-select"' in html
    assert 'data-half-life="14"' in html
    assert "同一 BTC 事件的不同历史窗口" in html
    assert "SOL 急跌反例" in html
    assert "stale_history" in html
    assert "Research-only" in html


def test_live_dashboard_scores_match_batch_report(monkeypatch, tmp_path):
    now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
    pairs = ["ETH-USD", "SOL-USD", "BTC-USD"]
    db_path = tmp_path / "history.db"
    history = HistoryStore(str(db_path))
    history.upsert_many(
        ("kraken", "BTC-USD", now.date() - timedelta(days=day), "rv_24h_pct", day / 100, "kraken")
        for day in range(1, 61)
    )
    history.upsert(
        "kraken", "BTC-USD", now.date() - timedelta(days=61),
        "rv_24h_pct", 99, LEGACY_KRAKEN_ARCHIVE_SOURCE,
    )
    candles = [
        Candle(timestamp=now - timedelta(minutes=5 * index), open=100, high=100,
               low=100, close=100, volume=1)
        for index in range(289, 0, -1)
    ]

    async def fetch_bundle(self, venue, pair):
        if pair == "SOL-USD":
            raise DataSourceError("order book unavailable")
        book = OrderBookSnapshot(
            source="kraken", pair=pair, source_time=now, fetched_at=now,
            bids=[BookLevel(price=99.9, quantity=1000)],
            asks=[BookLevel(price=100.1, quantity=1000)],
        )
        return book, CandleSeries(
            source="kraken", pair=pair, fetched_at=now, interval_seconds=300, candles=candles,
        )

    async def fetch_reference(self, venue, pair):
        return MarketQuote(
            price=100, source="coinbase", timestamp=now,
            timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
        )

    monkeypatch.setattr(MarketDataClient, "fetch_market_bundle", fetch_bundle)
    monkeypatch.setattr(MarketDataClient, "cross_source_quote", fetch_reference)
    monkeypatch.setattr("btc_risk_agent.regime_live.utcnow", lambda: now)
    monkeypatch.setattr("btc_risk_agent.service.utcnow", lambda: now)
    trade = {"venue": "kraken", "side": "buy", "trading_fee_pct": 0.4, "max_total_cost_pct": 0.8}

    async def assess():
        async with httpx.AsyncClient() as client:
            rows = [
                await assess_live_regime(
                    client, AssessmentRequest(pair=pair, amount=10_000, **trade), history
                )
                for pair in pairs
            ]
            service = RiskAssessmentService(client, history)
            service.narrator.explain_portfolio = AsyncMock(return_value=None)
            batch = await service.assess_batch(
                BatchAssessmentRequest(pairs=pairs, amount_per_pair=10_000, **trade)
            )
            return rows, {item.pair: item for item in batch.comparisons}

    rows, batch = asyncio.run(assess())
    for row in rows:
        comparison = row["comparison"]
        expected = batch[row["pair"]]
        if expected.rank is None:
            assert comparison == {"risk_score": None, "score_breakdown": []}
        else:
            assert comparison["risk_score"] == expected.risk_score
            assert comparison["score_breakdown"] == [
                part.model_dump(mode="json") for part in expected.score_breakdown
            ]
            total_points = sum(part["contribution_points"] for part in comparison["score_breakdown"])
            assert round(total_points, 2) == expected.risk_score

    attach_live_baselines(rows, db_path, "kraken")
    btc = next(row for row in rows if row["pair"] == "BTC-USD")
    assert btc["regime_aware_baseline"]["raw_baseline"]["sample_count"] == btc["history_days"] == 60

    snapshot = {
        "generated_at_utc": now.isoformat(),
        "live_snapshot": {
            "venue": "kraken", "evaluated_at_utc": now.isoformat(),
            "request": {"amount_usd": 10_000}, "results": rows,
        },
        "historical_replay": {"matches": []},
    }
    html = render_market_regime_dashboard(snapshot)
    contributions = html.split('id="risk-contributions"', 1)[1].split("</section>", 1)[0]
    btc, eth, sol = contributions.split('<div class="score-row"')[1:]
    assert "<strong>BTC-USD</strong>" in btc
    assert "<strong>ETH-USD</strong>" in eth
    assert "<strong>SOL-USD</strong>" in sol
    assert '<div class="track contribution-track"' in btc
    assert "最大贡献" in btc
    for scored_row in (btc, eth):
        assert scored_row.count("<details>") == 1
        assert "<summary>查看计算明细" in scored_row
        details = scored_row.split("<details>", 1)[1]
        assert "半边买卖价差" in details
        assert "历史分位" in details
        assert "质量闸门" in details
        assert "权重 45%" in details
    assert "保守计分 · 有效历史样本不足" in eth
    assert "证据不足，未参与排名" in sol
    assert "<details>" not in sol
    assert ".contribution-panel .execution{background:#2563eb}" in html
    assert ".contribution-panel .volatility{background:#ea580c}" in html
    assert ".contribution-panel .evidence{background:#0d9488}" in html


@pytest.mark.parametrize("outcome", ["model", "model_unavailable", "no_rankable_pairs"])
async def test_live_dashboard_summarizes_its_ranked_snapshot(monkeypatch, tmp_path, outcome):
    scores = {"ETH-USD": 67.89, "BTC-USD": 31.2, "SOL-USD": None}
    if outcome == "no_rankable_pairs":
        scores = dict.fromkeys(scores)
    model_payloads = []

    async def assess(client, request, history):
        score = scores[request.pair]
        return {
            "pair": request.pair,
            "market_regime": "normal" if score is not None else "unknown",
            "triggered_signals": [],
            "data_quality": "PASS" if score is not None else "FAIL",
            "confidence": 0.98 if score is not None else 0,
            "comparison": {
                "risk_score": score,
                "score_breakdown": [],
                "overall_level": "medium",
                "recommendation": "留意执行成本",
            },
        }

    def respond(request):
        assert request.url.path == "/api/chat"
        payload = json.loads(request.content)
        model_payloads.append(json.loads(payload["messages"][1]["content"].split("\n", 1)[1]))
        if outcome == "model_unavailable":
            return httpx.Response(503)
        text = json.dumps({"executive_summary": "风险水平有差异。留意执行成本。"})
        return httpx.Response(200, json={"message": {"content": text}})

    db_path = tmp_path / "history.db"
    HistoryStore(str(db_path))
    history_artifact = tmp_path / "historical.json"
    history_artifact.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(live_regime_dashboard, "assess_live_regime", assess)
    monkeypatch.setattr(
        live_regime_dashboard, "build_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr(
        live_regime_dashboard, "LocalDeepSeekNarrator",
        lambda client: LocalDeepSeekNarrator(
            client, provider="ollama", model="deepseek-r1:1.5b-local"
        ),
    )

    await live_regime_dashboard.main(Namespace(
        history_db=db_path, historical_replay=history_artifact, historical_baseline=history_artifact,
        sensitivity_report=history_artifact, concurrency=2, retries=0, amount=10_000, venue="kraken",
        max_total_cost_pct=0.8, trading_fee_pct=0.4, pairs=list(scores), passed_tests=0,
        output_dir=tmp_path,
    ))
    artifact = json.loads((tmp_path / "market-regime-dashboard-data.json").read_text(encoding="utf-8"))
    html = (tmp_path / "market-regime-dashboard.html").read_text(encoding="utf-8")
    assert artifact["live_snapshot"]["narrative"]["used_llm"] == (outcome == "model")
    assert html.index('id="market-summary-title"') < html.index("实时市场快照")
    card = html.split('<section class="market-summary"', 1)[1].split("</section>", 1)[0]
    if outcome == "no_rankable_pairs":
        assert not model_payloads
        assert "本批次无可靠风险结论" in card
        assert "最低比较分" not in card
        return
    assert len(model_payloads) == 1
    sent_scores = [(row["rank"], row["pair"], row["risk_score"]) for row in model_payloads[0]]
    assert sent_scores == [(1, "BTC-USD", 31.2), (2, "ETH-USD", 67.89)]
    assert "最低比较分" in card and "31.20" in card
    assert "最高比较分" in card and "67.89" in card
    assert "SOL-USD" not in card
    if outcome == "model":
        assert "DeepSeek 生成" in card and "风险水平有差异" in card
    else:
        assert "规则摘要" in card and "因证据不足未参与排名" in card
