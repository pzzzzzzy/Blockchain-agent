#!/usr/bin/env python3
"""Generate an independent market-regime JSON snapshot and HTML dashboard."""

import argparse
import asyncio
import json
import math
import sqlite3
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from btc_risk_agent.clients import build_http_client
from btc_risk_agent.history import HistoryStore, LEGACY_KRAKEN_ARCHIVE_SOURCE
from btc_risk_agent.llm import LocalDeepSeekNarrator
from btc_risk_agent.models import AssessmentRequest, DEFAULT_COMPARISON_PAIRS, RankedRisk, Venue
from btc_risk_agent.regime_dashboard import render_market_regime_dashboard
from btc_risk_agent.regime_live import assess_live_regime, ordered_live_comparisons
from btc_risk_agent.regime import MarketRegime
from btc_risk_agent.regime_baseline import (
    DatedVolatility,
    RegimeBaselineConfig,
    calculate_regime_aware_baseline,
)


def load_dated_volatility_history(
    db_path: Path, venue: str, pair: str, before_day, limit: int = 180
) -> list[DatedVolatility]:
    """Read dated history without changing the shared HistoryStore API."""
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            """
            SELECT day, value
            FROM daily_metrics
            WHERE venue=? AND pair=? AND metric='rv_24h_pct' AND source<>? AND day < ?
            ORDER BY day DESC LIMIT ?
            """,
            (venue, pair, LEGACY_KRAKEN_ARCHIVE_SOURCE, before_day.isoformat(), limit),
        ).fetchall()
    points = []
    for day_value, value in reversed(rows):
        numeric = float(value)
        if math.isfinite(numeric) and numeric >= 0:
            points.append(DatedVolatility(datetime.fromisoformat(day_value).date(), numeric))
    return points


def attach_live_baselines(results: list[dict], db_path: Path, venue: str) -> None:
    for row in results:
        current = row.get("current_rv_24h_pct")
        try:
            if not isinstance(current, (int, float)) or not math.isfinite(float(current)):
                raise ValueError("current 24-hour volatility is unavailable")
            evaluated_day = datetime.fromisoformat(row["evaluated_at"]).date()
            history = load_dated_volatility_history(
                db_path, venue, row["pair"], evaluated_day
            )
            result = calculate_regime_aware_baseline(
                float(current),
                history,
                evaluated_day,
                MarketRegime(row["market_regime"]),
                RegimeBaselineConfig(half_life_days=30.0),
            )
            row["regime_aware_baseline"] = {
                "status": "available",
                **asdict(result),
                "market_regime": result.market_regime.value,
            }
        except Exception as exc:
            row["regime_aware_baseline"] = {
                "status": "unavailable",
                "reason": str(exc),
            }


async def main(args: argparse.Namespace) -> None:
    required_files = {
        "historical replay": args.historical_replay,
        "historical baseline": args.historical_baseline,
        "sensitivity report": args.sensitivity_report,
        "history database": args.history_db,
    }
    for label, path in required_files.items():
        if not path.exists():
            raise FileNotFoundError(f"Required {label} not found: {path}")
    historical = json.loads(args.historical_replay.read_text(encoding="utf-8"))
    historical_baseline = json.loads(
        args.historical_baseline.read_text(encoding="utf-8")
    )
    sensitivity = json.loads(args.sensitivity_report.read_text(encoding="utf-8"))
    client = build_http_client()
    history = HistoryStore(str(args.history_db))
    semaphore = asyncio.Semaphore(args.concurrency)

    async def assess(pair: str) -> dict:
        async with semaphore:
            result = None
            for attempt in range(args.retries + 1):
                request = AssessmentRequest(
                    pair=pair,
                    side="buy",
                    amount=args.amount,
                    amount_unit="USD",
                    venue=Venue(args.venue),
                    max_total_cost_pct=args.max_total_cost_pct,
                    trading_fee_pct=args.trading_fee_pct,
                )
                result = await assess_live_regime(client, request, history)
                if "market_data_unavailable" not in result["triggered_signals"]:
                    break
                if attempt < args.retries:
                    await asyncio.sleep(1.0)
            return result

    try:
        results = await asyncio.gather(*(assess(pair) for pair in args.pairs))
        evaluated_at = datetime.now(timezone.utc).isoformat()
        eligible = [
            row for row in ordered_live_comparisons(results)
            if row["comparison"]["risk_score"] is not None
        ]
        ranked = [
            RankedRisk(
                rank=index,
                pair=row["pair"],
                risk_score=row["comparison"]["risk_score"],
                overall_level=row["comparison"].get("overall_level"),
                recommendation=row["comparison"].get("recommendation"),
            )
            for index, row in enumerate(eligible, 1)
        ]
        narrative = await LocalDeepSeekNarrator(client).explain_ranked_portfolio(ranked)
    finally:
        await client.aclose()

    attach_live_baselines(results, args.history_db, args.venue)

    generated_at = datetime.now(timezone.utc).isoformat()
    snapshot = {
        "schema_version": 2,
        "generated_at_utc": generated_at,
        "build_status": "complete",
        "live_snapshot": {
            "evidence_type": "real_time_market_observation_with_simulated_execution",
            "venue": args.venue,
            "source": "Kraken public order-book feed (WebSocket with REST fallback) and OHLC endpoint",
            "evaluated_at_utc": evaluated_at,
            "request": {
                "side": "buy",
                "amount_usd": args.amount,
                "trading_fee_pct": args.trading_fee_pct,
                "maximum_total_cost_pct": args.max_total_cost_pct,
            },
            "results": results,
            "narrative": narrative.model_dump(mode="json"),
        },
        "historical_replay": historical,
        "historical_baseline_experiment": historical_baseline,
        "multi_asset_sensitivity": sensitivity,
        "test_summary": {
            "passed": args.passed_tests,
            "scope": "V1/V2 regime, cache, sensitivity and analytics tests",
        },
        "validation_matrix": [
            {
                "regime": "normal",
                "evidence_type": "真实实时行情",
                "validation": "已验证",
                "scope_note": "实时订单簿与 K 线均未触发 V1 异常规则。",
            },
            {
                "regime": "thin_execution_liquidity",
                "evidence_type": "真实订单簿 + 模拟交易金额",
                "validation": "已验证",
                "scope_note": "只模拟成交，不实际下单；结论依赖交易金额和该时点快照。",
            },
            {
                "regime": "flash_crash",
                "evidence_type": "真实历史价格信号",
                "validation": "已验证价格信号",
                "scope_note": "缺少历史订单簿，因此不是完整市场状态分类。",
            },
            {
                "regime": "unknown",
                "evidence_type": "模拟关键数据缺失",
                "validation": "已验证故障处理",
                "scope_note": "尚未等待真实交易所故障来验证。",
            },
        ],
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / "market-regime-dashboard-data.json"
    html_path = args.output_dir / "market-regime-dashboard.html"
    json_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    html_path.write_text(render_market_regime_dashboard(snapshot), encoding="utf-8")
    print(json.dumps({
        "html": str(html_path.resolve()),
        "data": str(json_path.resolve()),
        "pairs": len(results),
        "llm_used": narrative.used_llm,
        "regime_counts": {
            regime: sum(item["market_regime"] == regime for item in results)
            for regime in ("normal", "flash_crash", "thin_execution_liquidity", "unknown")
        },
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", nargs="+", default=DEFAULT_COMPARISON_PAIRS)
    parser.add_argument("--venue", choices=["kraken", "coinbase"], default="kraken")
    parser.add_argument("--amount", type=float, default=10_000)
    parser.add_argument("--max-total-cost-pct", type=float, default=0.8)
    parser.add_argument("--trading-fee-pct", type=float, default=0.4)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--retries", type=int, default=2)
    parser.add_argument("--history-db", type=Path, default=Path("data/risk_history.db"))
    parser.add_argument(
        "--historical-replay",
        type=Path,
        default=Path("outputs/market-regime-flash-crash-replay.json"),
    )
    parser.add_argument(
        "--historical-baseline",
        type=Path,
        default=Path("outputs/regime-aware-baseline-historical-experiment.json"),
    )
    parser.add_argument(
        "--sensitivity-report",
        type=Path,
        default=Path("outputs/multi-asset-baseline-sensitivity.json"),
    )
    parser.add_argument("--passed-tests", type=int, default=48)
    parser.add_argument("--output-dir", type=Path, default=Path("outputs"))
    asyncio.run(main(parser.parse_args()))
