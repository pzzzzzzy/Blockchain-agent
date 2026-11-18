from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from btc_risk_agent.main import app
from btc_risk_agent.models import BookLevel, Candle, CandleSeries, OrderBookSnapshot


def test_health_and_openapi():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        schema = client.get("/openapi.json")
        assert schema.status_code == 200
        assert "/risk-assessments" in schema.json()["paths"]


def test_invalid_request_returns_422_without_calling_sources():
    with TestClient(app) as client:
        response = client.post(
            "/risk-assessments",
            json={"pair": "BCH-USD", "side": "buy", "amount": 100, "amount_unit": "USD", "venue": "coinbase"},
        )
        assert response.status_code == 422


def test_openapi_includes_batch_assessment():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
        assert "/batch-risk-assessments" in schema["paths"]


@pytest.mark.parametrize("case", ["empty", "five_minutes", "unclosed"])
def test_kline_evidence_in_single_and_batch_reports(monkeypatch, case):
    now = datetime(2026, 1, 2, 12, 2, tzinfo=timezone.utc)
    current_open = now.replace(minute=0)
    clock_time = now
    cross_close_boundary = case == "unclosed"
    count = {"empty": 0, "five_minutes": 2, "unclosed": 289}[case]
    candles = [
        Candle(timestamp=current_open - timedelta(minutes=5 * i), open=100,
               high=100, low=100, close=100, volume=1)
        for i in range(count, 0, -1)
    ]
    if case == "unclosed":
        candles.append(Candle(
            timestamp=current_open, open=100, high=200, low=100, close=200, volume=1
        ))

    async def fetch_bundle(venue, pair):
        nonlocal clock_time
        if cross_close_boundary:
            clock_time = now + timedelta(minutes=4)
        book = OrderBookSnapshot(
            source=venue.value, pair=pair, source_time=clock_time, fetched_at=clock_time,
            bids=[BookLevel(price=99.9, quantity=10)],
            asks=[BookLevel(price=100.1, quantity=10)],
        )
        series = CandleSeries(
            source=venue.value, pair=pair, interval_seconds=300,
            candles=candles, fetched_at=clock_time,
        )
        return book, series

    history = Mock()
    history.values.return_value = [1.0] * 90
    history.sample_days.return_value = 90
    monkeypatch.setattr("btc_risk_agent.service.HistoryStore", lambda: history)
    monkeypatch.setattr("btc_risk_agent.service.utcnow", lambda: clock_time)
    monkeypatch.setattr("btc_risk_agent.quality.utcnow", lambda: clock_time)

    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service.market, "fetch_market_bundle", fetch_bundle)
        monkeypatch.setattr(service.market, "cross_source_mid", AsyncMock(return_value=("kraken", 100, now)))
        monkeypatch.setattr(service.narrator, "explain", AsyncMock(return_value=None))
        monkeypatch.setattr(service.narrator, "explain_portfolio", AsyncMock(return_value=None))
        response = client.post("/risk-assessments", json={
            "pair": "BTC-USD", "side": "buy", "amount": 100, "venue": "coinbase",
        })
        cross_close_boundary = False
        clock_time = now
        batch = client.post("/batch-risk-assessments", json={
            "pairs": ["BTC-USD", "ETH-USD"], "amount_per_pair": 100, "venue": "coinbase",
        })

    assert response.status_code == batch.status_code == 200
    report = response.json()
    batch_report = batch.json()
    expected_rv = 0 if case == "unclosed" else None
    for assessment in [report, *(item["assessment"] for item in batch_report["comparisons"])]:
        findings = {finding["category"]: finding for finding in assessment["findings"]}
        assert findings["execution"]["metrics"]["total_cost_pct"] is not None
        assert findings["volatility"]["metrics"]["rv_1h_pct"] == expected_rv
        assert findings["volatility"]["metrics"]["rv_24h_pct"] == expected_rv
        assert assessment["evidence"]["evaluated_at"] == now.isoformat()
        assert assessment["evidence"]["window_coverage"]["24h"]["actual_closes"] == count
        data_time = findings["volatility"]["data_time"]
        if count:
            assert datetime.fromisoformat(data_time.replace("Z", "+00:00")) == current_open
        else:
            assert data_time is None
            assert "数据时间：不可用" in assessment["report_markdown"]
    if case == "unclosed":
        assert history.upsert.call_count == 3
        assert all(call.args[4] == 0 for call in history.upsert.call_args_list)
        assert 'class="bar orange"' in batch_report["report_html"]
    else:
        history.upsert.assert_not_called()
        assert 'class="bar orange"' not in batch_report["report_html"]
        assert "不可用" in batch_report["report_html"]
        reason = "仅覆盖 5 分钟" if case == "five_minutes" else "没有已收盘的 K 线"
        assert reason in report["report_markdown"]
        assert reason in batch_report["report_markdown"]
        assert reason in batch_report["report_html"]
