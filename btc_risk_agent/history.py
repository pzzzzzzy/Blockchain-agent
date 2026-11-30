import os
import sqlite3
from datetime import date, datetime, timezone
from typing import Iterable, List, Optional, Tuple

from .config import settings


LEGACY_KRAKEN_ARCHIVE_SOURCE = "kraken_ohlcvt"
KRAKEN_ARCHIVE_SOURCE = "kraken_ohlcvt_5m_validated"


class HistoryStore:
    def __init__(self, path: str = settings.history_db_path):
        self.path = path
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def _init_db(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_metrics (
                    venue TEXT NOT NULL,
                    pair TEXT NOT NULL,
                    day TEXT NOT NULL,
                    metric TEXT NOT NULL,
                    value REAL NOT NULL,
                    source TEXT NOT NULL,
                    PRIMARY KEY (venue, pair, day, metric)
                )
                """
            )

    def upsert(self, venue: str, pair: str, day: date, metric: str, value: float, source: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO daily_metrics(venue, pair, day, metric, value, source)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(venue, pair, day, metric)
                DO UPDATE SET value=excluded.value, source=excluded.source
                """,
                (venue, pair, day.isoformat(), metric, value, source),
            )

    def upsert_many(self, rows: Iterable[Tuple[str, str, date, str, float, str]]) -> None:
        payload = [(v, p, d.isoformat(), m, x, s) for v, p, d, m, x, s in rows]
        with self._connect() as connection:
            connection.executemany(
                """
                INSERT INTO daily_metrics(venue, pair, day, metric, value, source)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(venue, pair, day, metric)
                DO UPDATE SET value=excluded.value, source=excluded.source
                """,
                payload,
            )

    def delete_source(self, venue: str, pair: str, metric: str, source: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM daily_metrics WHERE venue=? AND pair=? AND metric=? AND source=?",
                (venue, pair, metric, source),
            )

    def values(
        self,
        venue: str,
        pair: str,
        metric: str,
        limit_days: int = 180,
        before_day: Optional[date] = None,
    ) -> List[float]:
        day_filter = " AND day < ?" if before_day is not None else ""
        # Older archive imports could join returns across missing bars or store
        # partial daily volumes. The raw candles are needed to rebuild those rows.
        parameters = [venue, pair, metric, LEGACY_KRAKEN_ARCHIVE_SOURCE]
        if before_day is not None:
            parameters.append(before_day.isoformat())
        parameters.append(limit_days)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT value FROM daily_metrics
                WHERE venue=? AND pair=? AND metric=? AND source<>?
                {day_filter}
                ORDER BY day DESC LIMIT ?
                """,
                tuple(parameters),
            ).fetchall()
        return [float(row[0]) for row in rows]

    def sample_days(self, venue: str, pair: str) -> int:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COUNT(DISTINCT day) FROM daily_metrics WHERE venue=? AND pair=?",
                (venue, pair),
            ).fetchone()
        return int(row[0]) if row else 0
