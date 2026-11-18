from datetime import datetime, timezone

import httpx

from btc_risk_agent.clients import MarketDataClient, _rfc3339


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
