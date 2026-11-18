from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import httpx
import pytest

from btc_risk_agent.clients import DataSourceError, MarketDataClient, _rfc3339
from btc_risk_agent.models import QuoteTimestampType, Venue


def test_rfc3339_nanoseconds_are_supported_on_python_39():
    value = _rfc3339("2026-11-17T08:43:07.512646641Z")
    assert value.microsecond == 512646
    assert value.isoformat() == "2026-11-17T08:43:07.512646+00:00"


async def test_kraken_excludes_the_last_uncommitted_candle():
    start = datetime(2026, 1, 2, tzinfo=timezone.utc)
    rows = [
        [int(start.timestamp()) + 300 * i, "100", "100", "100", "100", "100", "1", 1]
        for i in range(2)
    ]
    transport = httpx.MockTransport(lambda _: httpx.Response(
        200, json={"error": [], "result": {"XXBTZUSD": rows, "last": rows[-1][0]}}
    ))
    async with httpx.AsyncClient(transport=transport) as client:
        series = await MarketDataClient(client)._kraken_candles("BTC-USD")
    assert [candle.timestamp for candle in series.candles] == [start]


@pytest.mark.parametrize("primary", [Venue.KRAKEN, Venue.COINBASE])
async def test_cross_source_quote_preserves_timestamp_type(monkeypatch, primary):
    now = datetime(2026, 1, 2, tzinfo=timezone.utc)
    exchange_time = now - timedelta(seconds=1)
    monkeypatch.setattr("btc_risk_agent.clients.utcnow", lambda: now)

    def handle(request):
        if primary == Venue.KRAKEN:
            assert request.url.host == "api.exchange.coinbase.com"
            payload = {
                "bids": [["99", "5"]], "asks": [["101", "5"]], "time": exchange_time.isoformat(),
            }
        else:
            assert request.url.path == "/0/public/Depth"
            levels = {"bids": [["99", "5", 1]], "asks": [["101", "5", 1]]}
            payload = {"error": [], "result": {"XXBTZUSD": levels}}
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        market = MarketDataClient(client)
        monkeypatch.setattr(market, "_kraken_book_ws", AsyncMock(side_effect=DataSourceError(
            "kraken", "use REST fallback"
        )))
        quote = await market.cross_source_quote(primary, "BTC-USD")

    assert quote.price == 100
    assert quote.received_at == now
    if primary == Venue.KRAKEN:
        assert quote.source == "coinbase"
        assert quote.timestamp == exchange_time
        assert quote.timestamp_type == QuoteTimestampType.EXCHANGE
    else:
        assert quote.source == "kraken"
        assert quote.timestamp == now
        assert quote.timestamp_type == QuoteTimestampType.LOCAL_RECEIPT
