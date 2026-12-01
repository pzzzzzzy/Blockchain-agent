"""Replay public market snapshots through the batch risk assessment with injected faults."""

import argparse
import asyncio
import json
import sys
from datetime import timedelta
from pathlib import Path
from statistics import median
from unittest.mock import AsyncMock, Mock, patch

import httpx

from btc_risk_agent.clients import MarketDataClient, _rfc3339, build_http_client
from btc_risk_agent.config import settings
from btc_risk_agent.history import HistoryStore
from btc_risk_agent.models import BatchAssessmentRequest, GateStatus, utcnow
from btc_risk_agent.service import RiskAssessmentService


PAIRS = ("BTC-USD", "ETH-USD")
KRAKEN_PAIRS = {MarketDataClient._kraken_pair(pair): pair for pair in PAIRS}
EXPERIMENT_REQUEST = BatchAssessmentRequest(pairs=list(PAIRS), trading_fee_pct=0.4)
MAX_CAPTURE_ATTEMPTS = 5
SCENARIOS = {
    "missing_book": "主订单簿缺失",
    "stale_5s": "主订单簿过期 5 秒",
    "stale_15s": "主订单簿过期 15 秒",
    "venue_503": "Kraken 行情接口返回 503",
}
QUOTE_AGES = {"stale_5s": 5, "stale_15s": 15}


class BaselineQualityError(ValueError):
    """A snapshot failed the clean baseline checks."""


def evaluated_at(snapshots):
    return max(
        _rfc3339(part["time"])
        for snapshot in snapshots.values() for part in snapshot.values()
    )


async def capture_market(round_count, history_db):
    history = HistoryStore(str(history_db))
    rounds = []
    async with build_http_client() as client:
        client.headers["Cache-Control"] = "no-cache"

        async def fetch(url):
            response = await client.get(url)
            received_at = utcnow()
            response.raise_for_status()
            data = response.json()
            if data.get("error"):
                raise ValueError(f"{url} returned {data['error']}")
            return {"time": received_at.isoformat(), "data": data}

        async def capture_pair(symbol, pair):
            book, reference = await asyncio.gather(
                fetch(f"https://api.kraken.com/0/public/Depth?pair={symbol}&count=20"),
                fetch(f"https://api.exchange.coinbase.com/products/{pair}/book?level=1"),
            )
            return {"book": book, "reference": reference}

        async def capture_round(round_number):
            candles = await asyncio.gather(*(
                fetch(f"https://api.kraken.com/0/public/OHLC?pair={symbol}&interval=5")
                for symbol in KRAKEN_PAIRS
            ))
            snapshots = dict(zip(PAIRS, await asyncio.gather(*(
                capture_pair(symbol, pair) for symbol, pair in KRAKEN_PAIRS.items()
            ))))
            at = evaluated_at(snapshots)
            candle_data = dict(zip(PAIRS, candles))
            history_values = {
                pair: {
                    metric: history.values("kraken", pair, metric, 180, before_day=at.date())
                    for metric in ("rv_24h_pct", "volume_24h")
                }
                for pair in PAIRS
            }
            await assess_baseline(candle_data, history_values, snapshots, at, round_number)
            return {"snapshots": snapshots, "candles": candle_data, "history": history_values}

        for round_number in range(1, round_count + 1):
            for attempt in range(1, MAX_CAPTURE_ATTEMPTS + 1):
                try:
                    sample = await capture_round(round_number)
                except BaselineQualityError as exc:
                    if attempt == MAX_CAPTURE_ATTEMPTS:
                        raise BaselineQualityError(f"{exc} (after {attempt} capture attempts)") from exc
                    print(f"{exc} (attempt {attempt}/{MAX_CAPTURE_ATTEMPTS}, retrying)", file=sys.stderr)
                    await asyncio.sleep(1)
                    continue
                rounds.append(sample)
                break
    return {"rounds": rounds}


async def assess_batch(candles, history_values, snapshots, at, scenario, affected):
    def market_response(http_request):
        url = http_request.url
        if url.host == "api.exchange.coinbase.com":
            pair = url.path.split("/")[2]
            return httpx.Response(200, json=snapshots[pair]["reference"]["data"])

        pair = KRAKEN_PAIRS[url.params["pair"]]
        if scenario == "venue_503":
            return httpx.Response(503)
        if url.path.endswith("/Depth"):
            if scenario == "missing_book" and pair in affected:
                return httpx.Response(200, json={"error": [], "result": {}})
            return httpx.Response(200, json=snapshots[pair]["book"]["data"])
        if url.path.endswith("/OHLC"):
            return httpx.Response(200, json=candles[pair]["data"])
        return httpx.Response(404)

    history = Mock(spec=HistoryStore)
    history.values.side_effect = (
        lambda venue, pair, metric, limit_days, **kwargs:
        history_values[pair][metric][:limit_days]
    )

    async with httpx.AsyncClient(transport=httpx.MockTransport(market_response)) as client:
        service = RiskAssessmentService(client, history=history)

        async def replay_book(pair):
            book = await service.market._kraken_book_rest(pair)
            received_at = _rfc3339(snapshots[pair]["book"]["time"])
            source_time = received_at
            if pair in affected and scenario in QUOTE_AGES:
                source_time = at - timedelta(seconds=QUOTE_AGES[scenario])
            return book.model_copy(update={"source_time": source_time, "fetched_at": received_at})

        with patch("btc_risk_agent.service.utcnow", return_value=at), patch(
            "btc_risk_agent.clients.utcnow", return_value=at
        ), patch.object(service.market, "_kraken_book", side_effect=replay_book), patch.object(
            service.narrator, "explain_portfolio", new=AsyncMock(return_value=None)
        ):
            return await service.assess_batch(EXPERIMENT_REQUEST)


def read_comparison(item, legacy_rank):
    assessment = item.assessment
    findings = {finding.category: finding.metrics for finding in assessment.findings}
    return {
        "gate": assessment.gate.status.value,
        "confidence_pct": round(100 * assessment.gate.confidence, 2),
        "rating": assessment.overall_level.value,
        "recommendation": assessment.recommendation,
        "book_impact_pct": findings.get("execution", {}).get("book_impact_pct"),
        "volatility_percentile": findings.get("volatility", {}).get("historical_percentile"),
        "score": item.risk_score,
        "rank": item.rank,
        "legacy_rank": legacy_rank,
        "contributions": {
            component.key: component.model_dump(mode="json") for component in item.score_breakdown
        },
        "flagged_checks": [
            check.model_dump(mode="json") for check in assessment.gate.checks
            if check.status != GateStatus.PASS
        ],
    }


def read_batch(batch):
    # The original API sorted every score, using the pair name to break ties.
    legacy_order = sorted(batch.comparisons, key=lambda item: (item.risk_score, item.pair))
    legacy_ranks = {item.pair: rank for rank, item in enumerate(legacy_order, 1)}
    return {
        "legacy_lowest_risk_pair": legacy_order[0].pair,
        "legacy_highest_risk_pair": legacy_order[-1].pair,
        "lowest_risk_pair": batch.lowest_risk_pair,
        "highest_risk_pair": batch.highest_risk_pair,
        "comparisons": {
            item.pair: read_comparison(item, legacy_ranks[item.pair]) for item in batch.comparisons
        },
    }


async def assess_baseline(candles, history_values, snapshots, at, round_number):
    baseline = read_batch(await assess_batch(candles, history_values, snapshots, at, "clean", ()))
    failed_checks = {
        pair: [check["detail"] for check in row["flagged_checks"]]
        for pair, row in baseline["comparisons"].items()
        if row["gate"] != GateStatus.PASS.value
    }
    if failed_checks:
        raise BaselineQualityError(f"Round {round_number} does not have a PASS baseline: {failed_checks}")
    return baseline


async def experiment(capture):
    results = []
    for round_number, sample in enumerate(capture["rounds"], 1):
        snapshots = sample.get("snapshots", sample)
        candle_data = sample if "candles" in sample else capture
        candles, history_values = candle_data["candles"], candle_data["history"]
        at = evaluated_at(snapshots)
        baseline = await assess_baseline(candles, history_values, snapshots, at, round_number)
        runs = []
        for scenario in SCENARIOS:
            targets = [PAIRS] if scenario == "venue_503" else [(pair,) for pair in PAIRS]
            for affected in targets:
                batch = await assess_batch(candles, history_values, snapshots, at, scenario, affected)
                runs.append({
                    "scenario": scenario,
                    "affected": affected,
                    **read_batch(batch),
                })
        results.append({"evaluated_at": at.isoformat(), "baseline": baseline, "runs": runs})
    if not results:
        raise ValueError("Input capture has no rounds")
    return {"request": EXPERIMENT_REQUEST.model_dump(mode="json"), "rounds": results}


def summarize(result):
    lines = [
        "# 行情数据质量对风险评分的影响",
        "",
        "使用真实 Kraken 订单簿（每侧 20 档）与 5 分钟 K 线，以及 Coinbase 买一卖一作为交叉报价。"
        "每轮固定行情、评估时点和最多 180 条历史波动样本，模拟 10,000 USD 市价买单。"
        "手续费为 0.4%，总成交成本上限为 0.8%。订单簿缺失和过期逐资产注入，"
        "Kraken 接口 503 同时影响两项资产。",
        "",
        "| 故障 | 受影响样本 | 置信度变化（百分点） | 证据贡献增量（分） | 总分增量（分） | 评级未知 | 评级未知仍获排名（修复前 → 修复后） |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, label in SCENARIOS.items():
        pairs = [
            (round_result["baseline"]["comparisons"][pair], run["comparisons"][pair])
            for round_result in result["rounds"] for run in round_result["runs"]
            if run["scenario"] == key for pair in run["affected"]
        ]
        confidence = median(after["confidence_pct"] - before["confidence_pct"] for before, after in pairs)
        evidence = median(
            after["contributions"]["evidence"]["contribution_points"]
            - before["contributions"]["evidence"]["contribution_points"] for before, after in pairs
        )
        scores = [round(after["score"] - before["score"], 2) for before, after in pairs]
        unknown_rows = [after for _, after in pairs if after["rating"] == "unknown"]
        legacy_ranked = sum(row["legacy_rank"] is not None for row in unknown_rows)
        ranked = sum(row["rank"] is not None for row in unknown_rows)
        lines.append(
            f"| {label} | {len(pairs)} | {confidence:+.0f} | {evidence:+.2f} | "
            f"{min(scores):+.2f} 至 {max(scores):+.2f} | {len(unknown_rows)}/{len(pairs)} | "
            f"{legacy_ranked} → {ranked} |"
        )

    lines += [
        "",
        "置信度和证据贡献采用成对差值的中位数。总分增量显示最小值与最大值。"
        "样本量用于检查业务逻辑，故障发生频率与实际成交偏差需要另外测量。",
        "",
        "## 逐样本结果",
    ]
    for round_result in result["rounds"]:
        lines += [
            "",
            f"### {round_result['evaluated_at']}",
            "",
            "| 场景 | 交易对 | 闸门 | 置信度 | 证据贡献 | 总分 | 评级 | 原排名 | 新排名 |",
            "|---|---|---|---:|---:|---:|---|---:|---:|",
        ]
        rows = [
            ("真实输入", pair, row)
            for pair, row in round_result["baseline"]["comparisons"].items()
        ]
        rows += [
            (f"{SCENARIOS[run['scenario']]}（{', '.join(run['affected'])}）", pair, row)
            for run in round_result["runs"] for pair, row in run["comparisons"].items()
        ]
        for label, pair, row in rows:
            lines.append(
                f"| {label} | {pair} | {row['gate']} | {row['confidence_pct']:g}% | "
                f"{row['contributions']['evidence']['contribution_points']:.2f} | {row['score']:.2f} | "
                f"{row['rating']} | {row['legacy_rank']} | {row['rank'] or '—'} |"
            )
        outage = next(run for run in round_result["runs"] if run["scenario"] == "venue_503")
        lines += [
            "",
            "Kraken 503 场景的最低风险交易对由 "
            f"`{outage['legacy_lowest_risk_pair']}` 变为 "
            f"`{outage['lowest_risk_pair'] or '无可排名交易对'}`。",
        ]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--input", type=Path, default=Path("data/quality-experiment-input.json"),
                      help="JSON snapshot file to replay")
    mode.add_argument("--capture", type=Path, metavar="PATH",
                      help="collect fresh market snapshots into a new JSON file, then replay them")
    parser.add_argument("--rounds", type=int, default=2, help="number of fresh snapshots to collect")
    parser.add_argument("--history-db", type=Path, default=Path(settings.history_db_path),
                        help="SQLite history database used during fresh capture")
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/quality-experiment"))
    args = parser.parse_args()
    if args.capture:
        if args.rounds < 1:
            parser.error("--rounds must be at least 1")
        if args.capture.exists():
            parser.error(f"Capture file already exists: {args.capture}")
        if not args.history_db.is_file():
            parser.error(f"History database not found: {args.history_db}")
        try:
            capture = asyncio.run(capture_market(args.rounds, args.history_db))
        except (httpx.HTTPError, ValueError) as exc:
            parser.error(str(exc))
        args.capture.parent.mkdir(parents=True, exist_ok=True)
        with args.capture.open("x", encoding="utf-8") as snapshot_file:
            json.dump(capture, snapshot_file, ensure_ascii=False, indent=2)
        print(f"Saved market snapshots to {args.capture}")
    else:
        if not args.input.is_file():
            parser.error(f"Snapshot file not found: {args.input}. Use --input PATH to replay a local "
                         "snapshot or --capture PATH to collect new market data.")
        capture = json.loads(args.input.read_text(encoding="utf-8-sig"))
    try:
        result = asyncio.run(experiment(capture))
    except ValueError as exc:
        parser.error(str(exc))
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "data-quality-experiment.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (args.output_dir / "data-quality-experiment.md").write_text(summarize(result), encoding="utf-8")
    print(f"Wrote replay results to {args.output_dir}")


if __name__ == "__main__":
    main()
