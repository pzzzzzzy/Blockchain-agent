from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from btc_risk_agent.history import HistoryStore
from scripts import data_quality_experiment


@pytest.mark.parametrize("recovers", [True, False], ids=["resynchronized", "attempts-exhausted"])
async def test_capture_retries_round_with_unsynchronized_quotes(monkeypatch, tmp_path, recovers):
    start = datetime(2026, 1, 2, 12, 2, tzinfo=timezone.utc)
    candle_open = start.replace(minute=0)
    candles = [
        [
            int((candle_open - timedelta(minutes=5 * offset)).timestamp()),
            "10000", "10000", "10000", "10000", "10000", "2", 4,
        ]
        for offset in range(289, -1, -1)
    ]
    book = {"bids": [["9999", "5", 1]], "asks": [["10001", "5", 1]]}
    history_path = tmp_path / "history.db"
    history = HistoryStore(str(history_path))
    history.upsert_many(
        ("kraken", pair, start.date() - timedelta(days=day), metric, 2, "test")
        for pair in data_quality_experiment.PAIRS
        for day in range(1, 31)
        for metric in ("rv_24h_pct", "volume_24h")
    )
    attempts = 0

    def capture_time():
        return start + timedelta(seconds=attempts)

    def handle_request(request):
        nonlocal attempts
        if request.url.path.endswith("/OHLC"):
            if request.url.params["pair"] == "XBTUSD":
                attempts += 1
            return httpx.Response(200, json={"error": [], "result": {"test": candles, "last": 0}})
        if request.url.path.endswith("/Depth"):
            return httpx.Response(200, json={"error": [], "result": {"test": book}})

        timestamp = capture_time()
        assert request.headers["Cache-Control"] == "no-cache"
        if "/BTC-USD/" in request.url.path and (attempts == 2 or (attempts > 2 and not recovers)):
            timestamp -= timedelta(milliseconds=2170)
        return httpx.Response(200, json={**book, "time": timestamp.isoformat()})

    monkeypatch.setattr(data_quality_experiment, "utcnow", capture_time)
    monkeypatch.setattr(data_quality_experiment, "build_http_client", lambda: httpx.AsyncClient(
        transport=httpx.MockTransport(handle_request)
    ))
    pause = AsyncMock()
    monkeypatch.setattr(data_quality_experiment.asyncio, "sleep", pause)

    if recovers:
        capture = await data_quality_experiment.capture_market(2, history_path)
        accepted = [sample["snapshots"]["BTC-USD"]["book"]["time"] for sample in capture["rounds"]]
        assert accepted == [(start + timedelta(seconds=second)).isoformat() for second in (1, 3)]
        assert len((await data_quality_experiment.experiment(capture))["rounds"]) == 2
        assert attempts == 3
        pause.assert_awaited_once()
    else:
        max_attempts = data_quality_experiment.MAX_CAPTURE_ATTEMPTS
        with pytest.raises(data_quality_experiment.BaselineQualityError, match="Round 2 .*2.17"):
            await data_quality_experiment.capture_market(2, history_path)
        assert attempts == 1 + max_attempts
        assert pause.await_count == max_attempts - 1
