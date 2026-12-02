#!/usr/bin/env python3
"""Create a read-only V1.4 market-regime comparison table for multiple assets."""

import argparse
import asyncio
from pathlib import Path

from btc_risk_agent.clients import build_http_client
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.models import AssessmentRequest, DEFAULT_COMPARISON_PAIRS, Venue
from btc_risk_agent.regime_live import assess_live_regime


def fmt(value, suffix=""):
    return "—" if value is None else f"{value:.3f}{suffix}"


async def main(args: argparse.Namespace) -> None:
    client = build_http_client()
    history = HistoryStore(str(args.history_db))
    semaphore = asyncio.Semaphore(args.concurrency)

    async def assess_pair(pair: str):
        async with semaphore:
            request = AssessmentRequest(
                pair=pair,
                side="buy",
                amount=args.amount,
                amount_unit="USD",
                venue=Venue(args.venue),
                max_total_cost_pct=args.max_total_cost_pct,
                trading_fee_pct=args.trading_fee_pct,
            )
            return await assess_live_regime(client, request, history)

    try:
        results = await asyncio.gather(*(assess_pair(pair) for pair in args.pairs))
    finally:
        await client.aclose()

    print("| Pair | Market regime | 5m return | Volatility z | Coverage | Quality | Confidence | Signals |")
    print("|---|---|---:|---:|---:|---|---:|---|")
    for result in results:
        metrics = result["key_metrics"]
        print(
            f"| {result['pair']} | {result['market_regime']} | "
            f"{fmt(metrics.get('return_5min_pct'), '%')} | "
            f"{fmt(metrics.get('volatility_z_score'))} | "
            f"{fmt(metrics.get('coverage_ratio'), 'x')} | "
            f"{result['data_quality']} | {result['confidence']:.0%} | "
            f"{', '.join(result['triggered_signals']) or 'none'} |"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", nargs="+", default=DEFAULT_COMPARISON_PAIRS)
    parser.add_argument("--venue", choices=["kraken", "coinbase"], default="kraken")
    parser.add_argument("--amount", type=float, default=10_000)
    parser.add_argument("--max-total-cost-pct", type=float, default=0.8)
    parser.add_argument("--trading-fee-pct", type=float, default=0.4)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--history-db", type=Path, default=Path("data/risk_history.db"))
    args = parser.parse_args()
    asyncio.run(main(args))
