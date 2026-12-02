#!/usr/bin/env python3
"""Run a read-only execution-liquidity experiment against one order-book snapshot.

The script fetches the book and candles once, then simulates several requested
amounts against exactly that same snapshot. No order is sent to an exchange and
no project history or portfolio score is modified.
"""

import argparse
import asyncio
import math
from pathlib import Path

from btc_risk_agent.analytics import relative_anomaly, simulate_execution, volatility_metrics
from btc_risk_agent.clients import MarketDataClient, build_http_client
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.models import AssessmentRequest, Venue, utcnow
from btc_risk_agent.quality import assess_quality
from btc_risk_agent.regime import RegimeInputs, detect_market_regime, five_minute_return_pct


def fmt(value, suffix=""):
    return "—" if value is None else f"{value:.3f}{suffix}"


async def main(args: argparse.Namespace) -> None:
    client = build_http_client()
    try:
        market = MarketDataClient(client)
        evaluated_at = utcnow()
        venue = Venue(args.venue)
        try:
            book, candles = await market.fetch_market_bundle(venue, args.pair)
        except Exception as exc:
            print(f"Pair: {args.pair} | Market data unavailable: {exc}")
            return
        try:
            reference_quote = await market.cross_source_quote(venue, args.pair)
        except Exception:
            reference_quote = None

        volatility = volatility_metrics(candles, evaluated_at)
        history = HistoryStore(str(args.history_db))
        rv_history = [
            value
            for value in history.values(venue.value, args.pair, "rv_24h_pct", 180, evaluated_at.date())
            if math.isfinite(value) and value >= 0
        ]
        anomaly = relative_anomaly(volatility.metrics["rv_24h_pct"], rv_history)
        return_5min = five_minute_return_pct(candles, evaluated_at)

        print(f"Pair: {args.pair} | Venue: {venue.value} | Snapshot: {book.source_time.isoformat()}")
        print(f"5m return: {fmt(return_5min, '%')} | Volatility z-score: {fmt(anomaly['z_score'])}")
        print("| Simulated amount (USD) | Spread | Coverage | Price impact | Market regime | Signals |")
        print("|---:|---:|---:|---:|---|---|")
        for amount in args.amounts:
            request = AssessmentRequest(
                pair=args.pair,
                side="buy",
                amount=amount,
                amount_unit="USD",
                venue=venue,
                max_total_cost_pct=args.max_total_cost_pct,
                trading_fee_pct=args.trading_fee_pct,
            )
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
                check.status.value != "FAIL"
                for check in gate.checks
                if check.name in critical_checks
            )
            regime = detect_market_regime(
                RegimeInputs(
                    return_5min_pct=return_5min,
                    volatility_z_score=anomaly["z_score"],
                    coverage_ratio=execution.coverage_ratio,
                    spread_pct=execution.spread_pct,
                    book_impact_pct=execution.book_impact_pct,
                    data_quality=gate.status,
                    critical_data_available=critical_data_available,
                )
            )
            print(
                f"| ${amount:,.0f} | {fmt(execution.spread_pct, '%')} | "
                f"{fmt(execution.coverage_ratio, 'x')} | {fmt(execution.book_impact_pct, '%')} | "
                f"{regime.market_regime.value} | {', '.join(regime.triggered_signals) or 'none'} |"
            )
    finally:
        await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pair", default="BTC-USD")
    parser.add_argument("--venue", choices=["kraken", "coinbase"], default="kraken")
    parser.add_argument("--amounts", type=float, nargs="+", default=[1_000, 10_000, 100_000, 500_000, 1_000_000])
    parser.add_argument("--max-total-cost-pct", type=float, default=0.8)
    parser.add_argument("--trading-fee-pct", type=float, default=0.4)
    parser.add_argument("--history-db", type=Path, default=Path("data/risk_history.db"))
    asyncio.run(main(parser.parse_args()))
