"""V2.4 multi-asset and EWMA half-life sensitivity experiment."""

import argparse
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from btc_risk_agent.baseline_sensitivity import compare_half_lives
from btc_risk_agent.historical_cache import (
    HistoricalClose,
    daily_rv_baseline,
    read_candle_cache,
    rolling_rv_24h,
)
from btc_risk_agent.regime import MarketRegime, RegimeThresholds
from btc_risk_agent.regime_baseline import DatedVolatility


DEFAULT_PAIRS = ("BTC-USD", "ETH-USD", "SOL-USD", "ADA-USD", "DOGE-USD")
HALF_LIVES = (14.0, 30.0, 60.0)


@dataclass(frozen=True)
class EventCandidate:
    event_index: int
    event_time: datetime
    return_5min_pct: float
    rv_24h_pct: float
    raw_z_score: float
    market_regime: MarketRegime
    prior_history: tuple[DatedVolatility, ...]


def cache_name(pair: str) -> str:
    return f"coinbase-{pair.lower()}-20210701-20220101-5m.json"


def prior_history(
    daily_history: list[tuple[object, float]], event_day, limit: int = 180
) -> list[DatedVolatility]:
    return [
        DatedVolatility(day, value)
        for day, value in daily_history
        if day < event_day
    ][-limit:]


def evaluate_point(
    points: list[HistoricalClose],
    index: int,
    daily_history: list[tuple[object, float]],
    granularity: int,
    return_5min_pct: float,
) -> EventCandidate | None:
    rv_24h_pct = rolling_rv_24h(points, index, granularity)
    if rv_24h_pct is None:
        return None
    event_time = datetime.fromtimestamp(
        points[index].timestamp + granularity, tz=timezone.utc
    )
    history = prior_history(daily_history, event_time.date())
    if len(history) < 30:
        return None
    raw = compare_half_lives(
        rv_24h_pct,
        history,
        event_time.date(),
        MarketRegime.NORMAL,
        HALF_LIVES,
    ).raw_baseline
    if raw.z_score is None:
        return None
    thresholds = RegimeThresholds()
    regime = (
        MarketRegime.FLASH_CRASH
        if return_5min_pct <= thresholds.flash_crash_return_5min_pct
        and raw.z_score >= thresholds.flash_crash_volatility_z_score
        else MarketRegime.NORMAL
    )
    return EventCandidate(
        event_index=index,
        event_time=event_time,
        return_5min_pct=return_5min_pct,
        rv_24h_pct=rv_24h_pct,
        raw_z_score=raw.z_score,
        market_regime=regime,
        prior_history=tuple(history),
    )


def scan_rapid_declines(
    points: list[HistoricalClose],
    daily_history: list[tuple[object, float]],
    granularity: int,
) -> list[EventCandidate]:
    threshold = RegimeThresholds().flash_crash_return_5min_pct
    candidates: list[EventCandidate] = []
    for index in range(1, len(points)):
        previous = points[index - 1]
        current = points[index]
        if current.timestamp - previous.timestamp != granularity:
            continue
        return_pct = (current.close - previous.close) / previous.close * 100
        if return_pct > threshold:
            continue
        candidate = evaluate_point(
            points, index, daily_history, granularity, return_pct
        )
        if candidate is not None:
            candidates.append(candidate)
    return candidates


def choose_distinct(
    candidates: list[EventCandidate], limit: int, minimum_separation_hours: int = 12
) -> list[EventCandidate]:
    selected: list[EventCandidate] = []
    separation = timedelta(hours=minimum_separation_hours)
    for candidate in sorted(candidates, key=lambda item: item.return_5min_pct):
        if all(abs(candidate.event_time - item.event_time) >= separation for item in selected):
            selected.append(candidate)
        if len(selected) == limit:
            break
    return sorted(selected, key=lambda item: item.event_time)


def choose_normal_control(
    points: list[HistoricalClose],
    daily_history: list[tuple[object, float]],
    granularity: int,
) -> EventCandidate | None:
    final_index_by_day = {}
    for index, point in enumerate(points):
        day = datetime.fromtimestamp(point.timestamp + granularity, tz=timezone.utc).date()
        final_index_by_day[day] = index
    for _day, index in sorted(final_index_by_day.items(), reverse=True):
        if index == 0:
            continue
        previous = points[index - 1]
        current = points[index]
        if current.timestamp - previous.timestamp != granularity:
            continue
        return_pct = (current.close - previous.close) / previous.close * 100
        if abs(return_pct) > 0.5:
            continue
        candidate = evaluate_point(
            points, index, daily_history, granularity, return_pct
        )
        if candidate is not None and candidate.market_regime == MarketRegime.NORMAL:
            return candidate
    return None


def sample_payload(pair: str, sample_type: str, candidate: EventCandidate) -> dict:
    sensitivity = compare_half_lives(
        candidate.rv_24h_pct,
        candidate.prior_history,
        candidate.event_time.date(),
        candidate.market_regime,
        HALF_LIVES,
    )
    return {
        "pair": pair,
        "sample_type": sample_type,
        "event_time_utc": candidate.event_time.isoformat(),
        "return_5min_pct": candidate.return_5min_pct,
        "rv_24h_pct": candidate.rv_24h_pct,
        "market_regime": candidate.market_regime.value,
        "prior_baseline_samples": len(candidate.prior_history),
        "raw_baseline": asdict(sensitivity.raw_baseline),
        "history_quality": asdict(sensitivity.history_quality),
        "half_lives": [asdict(item) for item in sensitivity.comparisons],
        "raw_alert_preserved": candidate.market_regime == MarketRegime.FLASH_CRASH,
    }


def format_number(value, digits=4):
    return "—" if value is None else f"{value:.{digits}f}"


def render_markdown(report: dict) -> str:
    lines = [
        "# V2.4 Multi-Asset Baseline Sensitivity Report",
        "",
        "All EWMA values for normal controls are research-only. Only raw-rule flash-crash samples can apply a formal dynamic baseline.",
        "",
        "## Data coverage",
        "",
        "| Asset | Status | Coverage | Missing candles | Rapid-decline candidates | Raw flash matches |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for asset in report["assets"]:
        coverage = asset.get("cache", {}).get("coverage", {})
        lines.append(
            "| {pair} | {status} | {coverage:.5f}% | {missing} | {rapid} | {flash} |".format(
                pair=asset["pair"],
                status=asset["status"],
                coverage=coverage.get("coverage_pct", 0.0),
                missing=coverage.get("missing_candles", "—"),
                rapid=asset.get("rapid_decline_candidates", "—"),
                flash=asset.get("raw_flash_crash_matches", "—"),
            )
        )
    lines.extend(
        [
            "",
            "## Selected real-event and control samples",
            "",
        "| Asset | Sample | Time (UTC) | Regime | Raw z | EWMA 14d | EWMA 30d | EWMA 60d | Coverage |",
        "|---|---|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for asset in report["assets"]:
        coverage = asset.get("cache", {}).get("coverage", {}).get("coverage_pct")
        for sample in asset.get("samples", []):
            z_values = {
                int(item["half_life_days"]): (
                    item["baseline"]["z_score"] if item["baseline"] else None
                )
                for item in sample["half_lives"]
            }
            lines.append(
                "| {pair} | {sample_type} | {time} | {regime} | {raw} | {z14} | {z30} | {z60} | {coverage} |".format(
                    pair=asset["pair"],
                    sample_type=sample["sample_type"],
                    time=sample["event_time_utc"],
                    regime=sample["market_regime"],
                    raw=format_number(sample["raw_baseline"]["z_score"]),
                    z14=format_number(z_values.get(14)),
                    z30=format_number(z_values.get(30)),
                    z60=format_number(z_values.get(60)),
                    coverage=format_number(coverage, 2) + "%",
                )
            )
    flash_method_rows = []
    for asset in report["assets"]:
        for sample in asset.get("samples", []):
            if sample["sample_type"] != "flash_crash":
                continue
            raw_z = sample["raw_baseline"]["z_score"]
            for item in sample["half_lives"]:
                baseline = item["baseline"]
                if baseline is None or baseline["z_score"] is None:
                    continue
                flash_method_rows.append(
                    {
                        "half_life": int(item["half_life_days"]),
                        "absolute_delta": abs(baseline["z_score"] - raw_z),
                        "effective_n": baseline["effective_sample_size"],
                        "formal": item["formal_adjustment_applied"],
                        "fallback": item["fallback_reason"],
                    }
                )
    lines.extend(
        [
            "",
            "## Half-life sensitivity summary (selected flash samples)",
            "",
            "| Half-life | Samples | Mean absolute z change | Effective n range | Formal adjustments | Fallbacks |",
            "|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for half_life in (14, 30, 60):
        rows = [item for item in flash_method_rows if item["half_life"] == half_life]
        if not rows:
            continue
        mean_delta = sum(item["absolute_delta"] for item in rows) / len(rows)
        minimum_n = min(item["effective_n"] for item in rows)
        maximum_n = max(item["effective_n"] for item in rows)
        lines.append(
            f"| {half_life}d | {len(rows)} | {mean_delta:.4f} | "
            f"{minimum_n:.2f}–{maximum_n:.2f} | "
            f"{sum(item['formal'] for item in rows)} | "
            f"{sum(item['fallback'] is not None for item in rows)} |"
        )
    lines.extend(
        [
            "",
            "The 14-day half-life is the most responsive and has the smallest effective sample size; the 60-day half-life is the most stable and remains closest to the raw baseline. The 30-day setting remains the provisional compromise, not a proven optimum.",
            "",
            "## Detailed EWMA statistics",
            "",
            "| Asset | Sample | Half-life | Mean | Std | z-score | Effective n | Formal | Research only | Fallback |",
            "|---|---|---:|---:|---:|---:|---:|---|---|---|",
        ]
    )
    for asset in report["assets"]:
        for sample in asset.get("samples", []):
            for item in sample["half_lives"]:
                baseline = item["baseline"]
                lines.append(
                    "| {pair} | {sample_type} | {half_life:g}d | {mean} | {std} | {z} | {neff} | {formal} | {research} | {fallback} |".format(
                        pair=asset["pair"],
                        sample_type=sample["sample_type"],
                        half_life=item["half_life_days"],
                        mean=format_number(baseline["historical_mean"] if baseline else None),
                        std=format_number(baseline["historical_std"] if baseline else None),
                        z=format_number(baseline["z_score"] if baseline else None),
                        neff=format_number(baseline["effective_sample_size"] if baseline else None, 2),
                        formal=str(item["formal_adjustment_applied"]).lower(),
                        research=str(item["research_only"]).lower(),
                        fallback=item["fallback_reason"] or "—",
                    )
                )
    lines.extend(
        [
            "",
            "## Interpretation guardrails",
            "",
            "- A larger or smaller z-score alone does not prove that a half-life is more accurate.",
            "- Event-day and future observations are excluded from every baseline.",
            "- Raw flash-crash alerts remain authoritative and are never overwritten by EWMA results.",
            "- Historical order books are unavailable, so this validates price/volatility signals only.",
            "",
        ]
    )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", nargs="+", default=list(DEFAULT_PAIRS))
    parser.add_argument("--cache-dir", type=Path, default=Path("outputs/history-cache"))
    parser.add_argument("--events-per-type", type=int, default=2)
    parser.add_argument(
        "--output-json",
        type=Path,
        default=Path("outputs/multi-asset-baseline-sensitivity.json"),
    )
    parser.add_argument(
        "--output-markdown",
        type=Path,
        default=Path("outputs/multi-asset-baseline-sensitivity.md"),
    )
    args = parser.parse_args()

    assets = []
    for pair in args.pairs:
        cache_path = args.cache_dir / cache_name(pair)
        try:
            # Long exchange histories can contain genuine missing candles. The
            # cache remains checksum-verified and reports exact coverage; each
            # rolling 24h calculation still requires a fully consecutive local
            # window, so missing prices are never interpolated.
            points, cache_record = read_candle_cache(cache_path, require_complete=False)
        except (OSError, ValueError) as exc:
            assets.append({"pair": pair, "status": "unavailable", "reason": str(exc), "samples": []})
            continue
        granularity = int(cache_record["window"]["granularity_seconds"])
        daily_history = daily_rv_baseline(points, granularity)
        candidates = scan_rapid_declines(points, daily_history, granularity)
        flashes = choose_distinct(
            [item for item in candidates if item.market_regime == MarketRegime.FLASH_CRASH],
            args.events_per_type,
        )
        rapid_only = choose_distinct(
            [item for item in candidates if item.market_regime == MarketRegime.NORMAL],
            args.events_per_type,
        )
        normal = choose_normal_control(points, daily_history, granularity)
        samples = [sample_payload(pair, "flash_crash", item) for item in flashes]
        samples.extend(sample_payload(pair, "rapid_decline_only", item) for item in rapid_only)
        if normal is not None:
            samples.append(sample_payload(pair, "normal_control", normal))
        assets.append(
            {
                "pair": pair,
                "status": (
                    "available_complete"
                    if cache_record["coverage"]["complete"]
                    else "available_partial"
                ),
                "cache": {
                    "path": str(cache_path),
                    "points_sha256": cache_record["points_sha256"],
                    "window": cache_record["window"],
                    "coverage": cache_record["coverage"],
                },
                "rapid_decline_candidates": len(candidates),
                "raw_flash_crash_matches": sum(
                    item.market_regime == MarketRegime.FLASH_CRASH for item in candidates
                ),
                "samples": samples,
            }
        )

    report = {
        "scope": "multi_asset_price_volatility_baseline_sensitivity",
        "pairs": args.pairs,
        "half_lives_days": list(HALF_LIVES),
        "rules_unchanged": True,
        "historical_order_book_available": False,
        "method": {
            "raw_baseline": "up to 180 prior-only daily RV observations",
            "ewma_weights": "2 ** (-calendar_age_days / half_life_days)",
            "normal_ewma": "research_only",
            "look_ahead_prevention": "event-day and future observations excluded",
        },
        "assets": assets,
    }
    args.output_json.parent.mkdir(parents=True, exist_ok=True)
    args.output_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    args.output_markdown.write_text(render_markdown(report), encoding="utf-8")
    print(render_markdown(report))
    print(f"JSON: {args.output_json.resolve()}")
    print(f"Markdown: {args.output_markdown.resolve()}")


if __name__ == "__main__":
    main()
