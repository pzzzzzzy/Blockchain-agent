#!/usr/bin/env python3
"""Generate one live, read-only V1.3 market-regime report.

This script doesn't invoke RiskAssessmentService, so it doesn't persist a new
history record or modify the existing portfolio score. It only combines the
existing public market client, quality checks and historical RV baseline with
the independent regime module.
"""

import argparse
import asyncio
import json
from pathlib import Path

from btc_risk_agent.clients import build_http_client
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.models import AssessmentRequest, Venue
from btc_risk_agent.regime_live import assess_live_regime


async def main(args: argparse.Namespace) -> None:
    client = build_http_client()
    try:
        request = AssessmentRequest(
            pair=args.pair,
            side="buy",
            amount=args.amount,
            amount_unit="USD",
            venue=Venue(args.venue),
            max_total_cost_pct=args.max_total_cost_pct,
            trading_fee_pct=args.trading_fee_pct,
        )
        history = HistoryStore(str(args.history_db))
        result = await assess_live_regime(client, request, history)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pair", default="BTC-USD")
    parser.add_argument("--venue", choices=["kraken", "coinbase"], default="kraken")
    parser.add_argument("--amount", type=float, default=10_000)
    parser.add_argument("--max-total-cost-pct", type=float, default=0.8)
    parser.add_argument("--trading-fee-pct", type=float, default=0.4)
    parser.add_argument(
        "--history-db",
        type=Path,
        default=Path("data/risk_history.db"),
        help="Read-only SQLite history database containing the per-pair RV baseline.",
    )
    asyncio.run(main(parser.parse_args()))
