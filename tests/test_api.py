import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient

from btc_risk_agent.clients import DataSourceError
from btc_risk_agent.config import settings
from btc_risk_agent.history import HistoryStore, LEGACY_KRAKEN_ARCHIVE_SOURCE
from btc_risk_agent.main import app
from btc_risk_agent.models import (
    BookLevel, Candle, CandleSeries, MarketQuote, OrderBookSnapshot, QuoteTimestampType,
)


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

    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service.market, "fetch_market_bundle", fetch_bundle)
        async def fetch_reference(venue, pair):
            return MarketQuote(
                price=100, source="kraken", timestamp=clock_time,
                timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
            )

        monkeypatch.setattr(service.market, "cross_source_quote", fetch_reference)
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
        assert history.upsert.call_count == 6
        assert {
            (call.args[3], call.args[4]) for call in history.upsert.call_args_list
        } == {("rv_24h_pct", 0), ("volume_24h", 288)}
        assert 'class="bar orange"' in batch_report["report_html"]
    else:
        history.upsert.assert_not_called()
        assert 'class="bar orange"' not in batch_report["report_html"]
        assert "不可用" in batch_report["report_html"]
        reason = "仅覆盖 5 分钟" if case == "five_minutes" else "没有已收盘的 K 线"
        assert reason in report["report_markdown"]
        assert reason in batch_report["report_markdown"]
        assert reason in batch_report["report_html"]


@pytest.mark.parametrize(
    "history_days,include_other_metric",
    [(0, False), (1, False), (29, False), (30, False), (29, True)],
    ids=["0-days", "1-day", "29-days", "30-days", "29-of-30-records"],
)
def test_history_evidence_in_rating_batch_ranking_and_reports(
    monkeypatch, tmp_path, history_days, include_other_metric
):
    now = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
    history = HistoryStore(str(tmp_path / "history.db"))
    history.upsert_many(
        ("coinbase", "ETH-USD", now.date() - timedelta(days=day), metric, float(day), "coinbase")
        for day in range(1, history_days + 1)
        for metric in ("rv_24h_pct", "volume_24h")
    )
    if include_other_metric:
        history.upsert(
            "coinbase", "ETH-USD", now.date() - timedelta(days=30), "rv_1h_pct", 1.0, "coinbase"
        )
        history.upsert_many(
            ("coinbase", "ETH-USD", now.date() - timedelta(days=30), metric, 1.0, LEGACY_KRAKEN_ARCHIVE_SOURCE)
            for metric in ("rv_24h_pct", "volume_24h")
        )

    history_settings = replace(settings, min_history_days=30)
    monkeypatch.setattr("btc_risk_agent.engine.settings", history_settings)
    monkeypatch.setattr("btc_risk_agent.quality.settings", history_settings)
    monkeypatch.setattr("btc_risk_agent.service.HistoryStore", lambda: history)
    monkeypatch.setattr("btc_risk_agent.service.utcnow", lambda: now)
    candles = [
        Candle(timestamp=now - timedelta(minutes=5 * i), open=100,
               high=100, low=100, close=100, volume=1)
        for i in range(289, 0, -1)
    ]

    async def fetch_bundle(venue, pair):
        book = OrderBookSnapshot(
            source=venue.value, pair=pair, source_time=now, fetched_at=now,
            bids=[BookLevel(price=99.9, quantity=10)],
            asks=[BookLevel(price=100.1, quantity=10)],
        )
        return book, CandleSeries(
            source=venue.value, pair=pair, interval_seconds=300, candles=candles, fetched_at=now,
        )

    trade = {"side": "buy", "venue": "coinbase", "max_total_cost_pct": 0.1, "trading_fee_pct": 0.2}
    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service.market, "fetch_market_bundle", fetch_bundle)
        # A missing reference keeps the evidence subscore at 60 across the history threshold.
        monkeypatch.setattr(service.market, "cross_source_quote", AsyncMock(return_value=None))
        monkeypatch.setattr(service.narrator, "explain", AsyncMock(return_value=None))
        monkeypatch.setattr(service.narrator, "explain_portfolio", AsyncMock(return_value=None))
        single = client.post("/risk-assessments", json={**trade, "pair": "ETH-USD", "amount": 100})
        # The single assessment has now stored today's observation, which the batch must exclude.
        batch = client.post("/batch-risk-assessments", json={
            **trade, "pairs": ["ETH-USD", "BTC-USD"], "amount_per_pair": 100,
        })

    assert single.status_code == batch.status_code == 200
    report = batch.json()
    pairs = {item["pair"]: item for item in report["comparisons"]}
    target = pairs["ETH-USD"]
    eligible = history_days == 30
    expected_percentile = 0 if eligible else None
    assert target["risk_score"] == (54 if eligible else 86)
    assert pairs["BTC-USD"]["risk_score"] == 86
    assert target["rank"] == (1 if eligible else 2)
    assert report["lowest_risk_pair"] == ("ETH-USD" if eligible else "BTC-USD")

    for assessment in (single.json(), target["assessment"]):
        volatility = next(finding for finding in assessment["findings"] if finding["category"] == "volatility")
        assert volatility["level"] == ("low" if eligible else "unknown")
        assert volatility["metrics"]["rv_24h_pct"] == 0
        assert volatility["metrics"]["history_days"] == history_days
        assert volatility["metrics"]["historical_percentile"] == expected_percentile
        assert (volatility["metrics"]["z_score"] is not None) == eligible
        assert (volatility["metrics"]["volume_z_score"] is not None) == eligible
        check = next(check for check in assessment["gate"]["checks"] if check["name"] == "historical_baseline")
        assert check["observed"] == history_days
        assert check["threshold"] == 30
        assert check["status"] == ("PASS" if eligible else "DEGRADED")
        assert f"历史样本天数：{history_days}\n" in assessment["report_markdown"]
        assert f"历史分位：{'0.0' if eligible else '不可用'}\n" in assessment["report_markdown"]

    markdown = report["report_markdown"]
    html = report["report_html"]
    percentile_label = "0.000" if eligible else "不可用"
    assert f"历史分位：{percentile_label}（{history_days}天样本）" in markdown
    assert f"<td>{percentile_label}</td><td>{history_days}</td>" in html
    assert "成交量 log z-score" in html
    if eligible:
        for field in ("z_score", "volume_z_score"):
            value = next(
                finding["metrics"][field] for finding in target["assessment"]["findings"]
                if finding["category"] == "volatility"
            )
            assert f"<td>{value:.3f}</td>" in html
    assert ('class="bar orange"' in html) == eligible
    if not eligible:
        reason = f"历史样本不足，当前有 {history_days} 天有效历史样本，至少需要 30 天"
        assert reason in single.json()["report_markdown"]
        assert reason in markdown
        assert f"ETH-USD：{reason}" in html


@pytest.mark.parametrize(
    "first_age,refreshed_book_age,refreshed_reference_age,expected_reason",
    [
        (0, None, None, None),
        (2, 0, 0, None),
        (1800, 0, 0, None),
        (2, 0, 3, "报价不同步"),
        (2, 0, 1800, "报价过期"),
        (2, 0, None, "报价过期"),
        (2, None, 0, "报价不同步"),
    ],
)
def test_cross_source_refreshes_both_quotes_concurrently_at_most_once(
    monkeypatch, first_age, refreshed_book_age, refreshed_reference_age, expected_reason
):
    now = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)
    clock_time = now
    refresh_time = now + timedelta(seconds=4)
    monkeypatch.setattr("btc_risk_agent.service.utcnow", lambda: clock_time)
    monkeypatch.setattr("btc_risk_agent.service.settings", replace(settings, book_max_age_seconds=2))
    monkeypatch.setattr("btc_risk_agent.quality.settings", replace(
        settings, book_max_age_seconds=2, cross_quote_max_age_seconds=5,
        cross_quote_max_skew_seconds=1, cross_source_deviation_pct=0.5,
    ))

    def book(price, age, at=now):
        timestamp = at - timedelta(seconds=age)
        return OrderBookSnapshot(
            source="coinbase", pair="BTC-USD", source_time=timestamp, fetched_at=timestamp,
            bids=[BookLevel(price=price - 0.1, quantity=10)],
            asks=[BookLevel(price=price + 0.1, quantity=10)],
        )

    def reference(age, price=100, at=now):
        return MarketQuote(
            price=price, source="kraken", timestamp=at - timedelta(seconds=age),
            timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
        )

    candles = CandleSeries(
        source="coinbase", pair="BTC-USD", interval_seconds=300, fetched_at=now,
        candles=[
            Candle(timestamp=now - timedelta(minutes=5 * i), open=100,
                   high=100, low=100, close=100, volume=1)
            for i in range(289, 0, -1)
        ],
    )
    history = Mock()
    history.values.return_value = [1.0] * 90
    history.sample_days.return_value = 90
    monkeypatch.setattr("btc_risk_agent.service.HistoryStore", lambda: history)
    initial_book = book(100, 0)
    first_reference = reference(first_age)
    new_book = book(110, refreshed_book_age, refresh_time) if refreshed_book_age is not None else None
    new_reference = (
        reference(refreshed_reference_age, price=110, at=refresh_time)
        if refreshed_reference_age is not None else None
    )
    main_started = asyncio.Event()
    reference_started = asyncio.Event()

    async def refresh_book(venue, pair):
        main_started.set()
        await asyncio.wait_for(reference_started.wait(), timeout=2)
        if new_book is None:
            raise DataSourceError("coinbase", "retry unavailable")
        return new_book

    async def fetch_cross_quote(venue, pair):
        nonlocal clock_time
        if fetch_reference.await_count == 1:
            return first_reference
        reference_started.set()
        await asyncio.wait_for(main_started.wait(), timeout=2)
        clock_time = refresh_time
        if new_reference is None:
            raise DataSourceError("cross_source", "retry unavailable")
        return new_reference

    fetch_book = AsyncMock(side_effect=refresh_book)
    fetch_reference = AsyncMock(side_effect=fetch_cross_quote)

    with TestClient(app) as client:
        service = app.state.service
        monkeypatch.setattr(service.market, "fetch_market_bundle", AsyncMock(return_value=(initial_book, candles)))
        monkeypatch.setattr(service.market, "fetch_order_book", fetch_book)
        monkeypatch.setattr(service.market, "cross_source_quote", fetch_reference)
        monkeypatch.setattr(service.narrator, "explain", AsyncMock(return_value=None))
        response = client.post("/risk-assessments", json={
            "pair": "BTC-USD", "side": "buy", "amount": 100, "venue": "coinbase",
        })

    assert response.status_code == 200
    assert fetch_book.await_count == (1 if first_age else 0)
    assert fetch_reference.await_count == (2 if first_age else 1)
    payload = response.json()
    expected_book = new_book or initial_book
    expected_reference = new_reference or first_reference
    evidence = payload["evidence"]
    assert evidence["quote_evaluated_at"] == (refresh_time if first_age else now).isoformat()
    assert evidence["primary_quote"] == expected_book.to_quote().model_dump(mode="json")
    assert evidence["reference_quote"] == expected_reference.model_dump(mode="json")
    execution = next(finding for finding in payload["findings"] if finding["category"] == "execution")
    assert execution["metrics"]["mid_price"] == expected_book.mid
    cross = next(check for check in payload["gate"]["checks"] if check["name"] == "cross_source")
    assert payload["gate"]["status"] == cross["status"] == ("DEGRADED" if expected_reason else "PASS")
    assert cross["observed"] == (None if expected_reason else 0)
    report = payload["report_markdown"]
    assert f"主报价 coinbase {expected_book.mid:g}，交易所时间" in report
    assert f"参考报价 kraken {expected_reference.price:g}，本地接收时间" in report
    if expected_reason:
        assert expected_reason in cross["detail"]
        assert expected_reason in report
        assert "跨源中间价偏差" not in report
