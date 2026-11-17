#!/usr/bin/env python3
"""Generate the ten-pair live JSON, Markdown, and visual HTML reports."""

import argparse
import asyncio
import json
from pathlib import Path

from btc_risk_agent.clients import build_http_client
from btc_risk_agent.models import BatchAssessmentRequest
from btc_risk_agent.service import RiskAssessmentService


async def main(output_dir: Path) -> None:
    client = build_http_client()
    try:
        result = await RiskAssessmentService(client).assess_batch(
            BatchAssessmentRequest(trading_fee_pct=0.4)
        )
    finally:
        await client.aclose()
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "multi-asset-risk-report.json").write_text(
        json.dumps(result.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (output_dir / "multi-asset-risk-report.md").write_text(
        result.report_markdown + "\n", encoding="utf-8"
    )
    (output_dir / "multi-asset-risk-dashboard.html").write_text(
        result.report_html + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "batch_id": result.batch_id,
                "lowest_risk_pair": result.lowest_risk_pair,
                "highest_risk_pair": result.highest_risk_pair,
                "llm_used": bool(result.llm_narrative and result.llm_narrative.used_llm),
                "ranking": [
                    {"rank": item.rank, "pair": item.pair, "risk_score": item.risk_score}
                    for item in result.comparisons
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    args = parser.parse_args()
    asyncio.run(main(args.output_dir))
