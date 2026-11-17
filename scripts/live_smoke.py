#!/usr/bin/env python3
import argparse
import asyncio
import json
from pathlib import Path
from typing import Optional

from btc_risk_agent.clients import build_http_client
from btc_risk_agent.models import AssessmentRequest
from btc_risk_agent.service import RiskAssessmentService


async def main(
    json_output: Optional[Path] = None, markdown_output: Optional[Path] = None
) -> None:
    client = build_http_client()
    try:
        service = RiskAssessmentService(client)
        request = AssessmentRequest(
            pair="BTC-USD",
            side="buy",
            amount=10_000,
            amount_unit="USD",
            venue="kraken",
            order_type="market",
            max_total_cost_pct=0.8,
            involves_onchain_transfer=True,
            expected_confirmation_minutes=30,
        )
        result = await service.assess(request)
        rendered = json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2)
        print(rendered)
        if json_output:
            json_output.parent.mkdir(parents=True, exist_ok=True)
            json_output.write_text(rendered + "\n", encoding="utf-8")
        if markdown_output:
            markdown_output.parent.mkdir(parents=True, exist_ok=True)
            markdown_output.write_text(result.report_markdown + "\n", encoding="utf-8")
    finally:
        await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run a live Kraken BTC risk assessment")
    parser.add_argument("--json-output", type=Path)
    parser.add_argument("--markdown-output", type=Path)
    args = parser.parse_args()
    asyncio.run(main(args.json_output, args.markdown_output))
