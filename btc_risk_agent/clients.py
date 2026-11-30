import asyncio
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

import httpx
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .config import settings
from .models import (
    BookLevel,
    Candle,
    CandleSeries,
    ChainSnapshot,
    MarketQuote,
    OrderBookSnapshot,
    QuoteTimestampType,
    Venue,
    utcnow,
)


class DataSourceError(RuntimeError):
    def __init__(self, source: str, message: str):
        super().__init__(f"{source}: {message}")
        self.source = source
        self.message = message


def _timestamp(value: float) -> datetime:
    return datetime.fromtimestamp(value, tz=timezone.utc)


def _rfc3339(value: str) -> datetime:
    """Parse RFC3339 timestamps while tolerating provider nanoseconds on Python 3.9."""
    normalized = value.replace("Z", "+00:00")
    if "." in normalized:
        prefix, suffix = normalized.split(".", 1)
        match = re.match(r"(\d+)(.*)", suffix)
        if match:
            digits, zone = match.groups()
            normalized = f"{prefix}.{digits[:6]}{zone}"
    return datetime.fromisoformat(normalized)


class MarketDataClient:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def fetch_market_bundle(
        self, venue: Venue, pair: str
    ) -> Tuple[OrderBookSnapshot, CandleSeries]:
        if venue == Venue.COINBASE:
            return await asyncio.gather(
                self._coinbase_book(pair), self._coinbase_candles(pair)
            )
        return await asyncio.gather(self._kraken_book(pair), self._kraken_candles(pair))

    async def fetch_order_book(self, venue: Venue, pair: str) -> OrderBookSnapshot:
        if venue == Venue.COINBASE:
            return await self._coinbase_book(pair)
        return await self._kraken_book(pair)

    async def cross_source_quote(self, primary: Venue, pair: str) -> MarketQuote:
        fetchers = []
        if primary != Venue.KRAKEN:
            fetchers.append(lambda: self._kraken_book(pair))
        if primary != Venue.COINBASE:
            fetchers.append(lambda: self._coinbase_book(pair))
        if pair == "BTC-USD":
            fetchers.append(self._gemini_book)
        errors = []
        for fetch in fetchers:
            try:
                book = await fetch()
                return book.to_quote()
            except Exception as exc:  # try the next independent source
                errors.append(str(exc))
        raise DataSourceError("cross_source", "; ".join(errors))

    async def _get_json(self, source: str, url: str) -> Any:
        try:
            response = await self.client.get(url)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise DataSourceError(source, str(exc)) from exc

    async def _coinbase_book(self, pair: str) -> OrderBookSnapshot:
        source = "coinbase"
        data = await self._get_json(
            source, f"https://api.exchange.coinbase.com/products/{pair}/book?level=2"
        )
        try:
            return OrderBookSnapshot(
                source=source,
                pair=pair,
                bids=[BookLevel(price=float(x[0]), quantity=float(x[1])) for x in data["bids"]],
                asks=[BookLevel(price=float(x[0]), quantity=float(x[1])) for x in data["asks"]],
                source_time=_rfc3339(data["time"]),
                fetched_at=utcnow(),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid order book payload: {exc}") from exc

    async def _coinbase_candles(self, pair: str) -> CandleSeries:
        source = "coinbase"
        data = await self._get_json(
            source,
            f"https://api.exchange.coinbase.com/products/{pair}/candles?granularity={settings.candle_seconds}",
        )
        try:
            candles = [
                Candle(
                    timestamp=_timestamp(float(row[0])),
                    low=float(row[1]),
                    high=float(row[2]),
                    open=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[5]),
                )
                for row in data
            ]
            candles.sort(key=lambda c: c.timestamp)
            return CandleSeries(
                source=source,
                pair=pair,
                interval_seconds=settings.candle_seconds,
                candles=candles,
                fetched_at=utcnow(),
            )
        except (IndexError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid candle payload: {exc}") from exc

    @staticmethod
    def _kraken_pair(pair: str) -> str:
        return pair.replace("BTC", "XBT").replace("DOGE", "XDG").replace("-", "")

    async def _kraken_book(self, pair: str) -> OrderBookSnapshot:
        """Use Kraken's public L2 WebSocket, with REST as a free resilience fallback."""
        # A one-off assessment needs a point-in-time snapshot, not a streaming
        # feed. REST avoids opening and closing one WebSocket per asset in a
        # batch, which can create noisy shutdown callbacks on some networks.
        # The stream remains available for an explicitly enabled live mode.
        if not settings.use_kraken_websocket:
            return await self._kraken_book_rest(pair)
        try:
            return await self._kraken_book_ws(pair)
        except DataSourceError:
            return await self._kraken_book_rest(pair)

    async def _kraken_book_ws(self, pair: str) -> OrderBookSnapshot:
        source = "kraken"
        symbol = pair.replace("-", "/")
        try:
            async with connect(
                "wss://ws.kraken.com/v2",
                open_timeout=settings.request_timeout_seconds,
                close_timeout=0.2,
                max_size=4 * 1024 * 1024,
            ) as websocket:
                await websocket.send(json.dumps({
                    "method": "subscribe",
                    "params": {"channel": "book", "symbol": [symbol], "depth": 1000, "snapshot": True},
                }))
                for _ in range(8):
                    raw = await asyncio.wait_for(websocket.recv(), timeout=settings.request_timeout_seconds)
                    message = json.loads(raw)
                    if message.get("channel") != "book" or message.get("type") != "snapshot":
                        continue
                    payload = message["data"][0]
                    fetched_at = utcnow()
                    # A subscription snapshot is current when received. Kraken's payload
                    # timestamp can reflect the last book mutation and may be old in a quiet
                    # market, so it must not be mistaken for transport staleness.
                    return OrderBookSnapshot(
                        source=source,
                        pair=pair,
                        bids=[BookLevel(price=float(x["price"]), quantity=float(x["qty"])) for x in payload["bids"]],
                        asks=[BookLevel(price=float(x["price"]), quantity=float(x["qty"])) for x in payload["asks"]],
                        source_time=fetched_at,
                        fetched_at=fetched_at,
                        timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
                    )
            raise DataSourceError(source, "websocket snapshot not received")
        except (WebSocketException, asyncio.TimeoutError, KeyError, IndexError, TypeError, ValueError, OSError) as exc:
            raise DataSourceError(source, f"websocket failed: {exc}") from exc

    async def _kraken_book_rest(self, pair: str) -> OrderBookSnapshot:
        source = "kraken"
        symbol = self._kraken_pair(pair)
        data = await self._get_json(
            source, f"https://api.kraken.com/0/public/Depth?pair={symbol}&count=1000"
        )
        try:
            if data.get("error"):
                raise ValueError(", ".join(data["error"]))
            payload = next(iter(data["result"].values()))
            bids = [BookLevel(price=float(x[0]), quantity=float(x[1])) for x in payload["bids"]]
            asks = [BookLevel(price=float(x[0]), quantity=float(x[1])) for x in payload["asks"]]
            # REST levels contain last-change times, not snapshot generation time. A quiet
            # best level can legitimately be older, so freshness is measured at retrieval.
            fetched_at = utcnow()
            return OrderBookSnapshot(
                source=source,
                pair=pair,
                bids=bids,
                asks=asks,
                source_time=fetched_at,
                fetched_at=fetched_at,
                timestamp_type=QuoteTimestampType.LOCAL_RECEIPT,
            )
        except (KeyError, StopIteration, IndexError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid order book payload: {exc}") from exc

    async def _kraken_candles(self, pair: str) -> CandleSeries:
        source = "kraken"
        symbol = self._kraken_pair(pair)
        data = await self._get_json(
            source, f"https://api.kraken.com/0/public/OHLC?pair={symbol}&interval=5"
        )
        try:
            if data.get("error"):
                raise ValueError(", ".join(data["error"]))
            rows = next(v for k, v in data["result"].items() if k != "last")
            # Kraken always includes the current, uncommitted interval as its last row.
            candles = [
                Candle(
                    timestamp=_timestamp(float(row[0])),
                    open=float(row[1]),
                    high=float(row[2]),
                    low=float(row[3]),
                    close=float(row[4]),
                    volume=float(row[6]),
                )
                for row in rows[:-1]
            ]
            candles.sort(key=lambda c: c.timestamp)
            return CandleSeries(
                source=source,
                pair=pair,
                interval_seconds=300,
                candles=candles,
                fetched_at=utcnow(),
            )
        except (KeyError, StopIteration, IndexError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid candle payload: {exc}") from exc

    async def _gemini_book(self) -> OrderBookSnapshot:
        source = "gemini"
        data = await self._get_json(
            source, "https://api.gemini.com/v1/book/btcusd?limit_bids=100&limit_asks=100"
        )
        try:
            bids = [BookLevel(price=float(x["price"]), quantity=float(x["amount"])) for x in data["bids"]]
            asks = [BookLevel(price=float(x["price"]), quantity=float(x["amount"])) for x in data["asks"]]
            source_time = _timestamp(max(float(data["bids"][0]["timestamp"]), float(data["asks"][0]["timestamp"])))
            return OrderBookSnapshot(
                source=source,
                pair="BTC-USD",
                bids=bids,
                asks=asks,
                source_time=source_time,
                fetched_at=utcnow(),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid order book payload: {exc}") from exc


class ChainDataClient:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def fetch(self) -> ChainSnapshot:
        try:
            return await self._mempool_space()
        except DataSourceError:
            return await self._blockstream()

    async def _get_json(self, source: str, url: str) -> Any:
        try:
            response = await self.client.get(url)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise DataSourceError(source, str(exc)) from exc

    async def _mempool_space(self) -> ChainSnapshot:
        source = "mempool.space"
        base = "https://mempool.space/api"
        try:
            summary, fees, projected, blocks = await asyncio.gather(
                self._get_json(source, f"{base}/mempool"),
                self._get_json(source, f"{base}/v1/fees/recommended"),
                self._get_json(source, f"{base}/v1/fees/mempool-blocks"),
                self._get_json(source, f"{base}/v1/blocks"),
            )
            return ChainSnapshot(
                source=source,
                count=int(summary["count"]),
                vsize=int(summary["vsize"]),
                total_fee_sats=int(summary["total_fee"]),
                fee_histogram=summary.get("fee_histogram", []),
                fastest_fee=float(fees["fastestFee"]),
                half_hour_fee=float(fees["halfHourFee"]),
                hour_fee=float(fees["hourFee"]),
                economy_fee=float(fees["economyFee"]),
                minimum_fee=float(fees["minimumFee"]),
                projected_blocks=projected,
                recent_blocks=blocks,
                fetched_at=utcnow(),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid payload: {exc}") from exc

    async def _blockstream(self) -> ChainSnapshot:
        source = "blockstream"
        base = "https://blockstream.info/api"
        try:
            summary, fee_estimates, blocks = await asyncio.gather(
                self._get_json(source, f"{base}/mempool"),
                self._get_json(source, f"{base}/fee-estimates"),
                self._get_json(source, f"{base}/blocks"),
            )
            fee = lambda target: float(fee_estimates.get(str(target), 0)) or None
            return ChainSnapshot(
                source=source,
                count=int(summary["count"]),
                vsize=int(summary["vsize"]),
                total_fee_sats=int(summary["total_fee"]),
                fee_histogram=summary.get("fee_histogram", []),
                fastest_fee=fee(1),
                half_hour_fee=fee(3),
                hour_fee=fee(6),
                economy_fee=fee(12),
                minimum_fee=fee(144),
                recent_blocks=blocks,
                fetched_at=utcnow(),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise DataSourceError(source, f"invalid payload: {exc}") from exc


def build_http_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=settings.request_timeout_seconds,
        headers={"User-Agent": "btc-risk-agent/0.1", "Accept": "application/json"},
        follow_redirects=True,
    )
