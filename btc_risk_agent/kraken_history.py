import csv
from datetime import date, datetime, timezone
from typing import Iterable, Iterator, List, Tuple

from .analytics import daily_24h_metrics
from .history import KRAKEN_ARCHIVE_SOURCE
from .models import Candle, CandleSeries


def read_candles(lines: Iterable[str]) -> List[Candle]:
    candles = []
    for row in csv.reader(lines):
        if not row or row[0].strip().lower() == "timestamp":
            continue
        candles.append(Candle(
            timestamp=datetime.fromtimestamp(int(row[0]), tz=timezone.utc),
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        ))
    return candles


def archive_history_rows(
    candles: List[Candle], venue: str, pair: str, *, fill_no_trade_intervals: bool = False,
) -> Iterator[Tuple[str, str, date, str, float, str]]:
    series = CandleSeries(
        source=KRAKEN_ARCHIVE_SOURCE, pair=pair, interval_seconds=300,
        candles=candles, fetched_at=datetime.now(timezone.utc),
    )
    for day, volatility, volume in daily_24h_metrics(
        series, fill_no_trade_intervals=fill_no_trade_intervals
    ):
        yield venue, pair, day, "rv_24h_pct", volatility, series.source
        if volume is not None:
            yield venue, pair, day, "volume_24h", volume, series.source
