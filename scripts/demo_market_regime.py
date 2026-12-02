#!/usr/bin/env python3
"""Run the V1.1 rule-based market-regime scenarios without external APIs."""

from btc_risk_agent.models import GateStatus
from btc_risk_agent.regime import RegimeInputs, detect_market_regime


SCENARIOS = [
    (
        "Scenario 01: Normal Market",
        RegimeInputs(-0.5, 0.8, 3.0, 0.03, 0.02),
    ),
    (
        "Scenario 02: Flash Crash",
        RegimeInputs(-3.4, 2.3, 2.0, 0.05, 0.03),
    ),
    (
        "Scenario 03: Thin Execution Liquidity",
        RegimeInputs(-0.3, 0.7, 0.9, 0.04, None),
    ),
    (
        "Scenario 04: Invalid Data",
        RegimeInputs(None, None, None, None, None, GateStatus.FAIL),
    ),
]


def main() -> None:
    for title, inputs in SCENARIOS:
        result = detect_market_regime(inputs)
        print(title)
        print(f"  Result: {result.market_regime.value.upper()}")
        print(f"  Reason: {result.reason}")
        print(f"  Signals: {', '.join(result.triggered_signals) or 'none'}")
        print()
    print(f"Expected: {len(SCENARIOS)}/{len(SCENARIOS)} scenarios evaluated.")


if __name__ == "__main__":
    main()
