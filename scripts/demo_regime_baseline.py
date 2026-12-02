"""Demonstrate V2.2 raw and regime-aware volatility baselines."""

import json
from dataclasses import asdict
from datetime import date, timedelta

from btc_risk_agent.regime import MarketRegime
from btc_risk_agent.regime_baseline import (
    DatedVolatility,
    calculate_regime_aware_baseline,
)


def simulated_history(as_of: date) -> list[DatedVolatility]:
    """Create a deterministic, continuous 45-day volatility history."""
    start = as_of - timedelta(days=45)
    return [
        DatedVolatility(
            day=start + timedelta(days=index),
            value=2.0 + index * 0.04 + (index % 5) * 0.08,
        )
        for index in range(45)
    ]


def compact(result) -> dict:
    payload = asdict(result)
    payload["market_regime"] = result.market_regime.value
    return payload


def main() -> None:
    as_of = date(2026, 7, 1)
    history = simulated_history(as_of)
    scenarios = {
        MarketRegime.NORMAL: 3.2,
        MarketRegime.FLASH_CRASH: 6.8,
        MarketRegime.THIN_EXECUTION_LIQUIDITY: 3.2,
        MarketRegime.UNKNOWN: 3.2,
    }

    results = {
        regime.value: {
            "current_rv_24h_pct": current_volatility,
            **compact(
                calculate_regime_aware_baseline(
                    current_volatility,
                    history,
                    as_of,
                    regime,
                )
            ),
        }
        for regime, current_volatility in scenarios.items()
    }
    print(
        json.dumps(
            {
                "scope": "simulated_v2_2_volatility_baseline_demo",
                "as_of": as_of.isoformat(),
                "history_samples": len(history),
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
