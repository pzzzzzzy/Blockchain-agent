import pytest
from pydantic import ValidationError

from btc_risk_agent.models import AssessmentRequest


def test_valid_request_normalizes_pair_and_unit():
    request = AssessmentRequest(side="sell", amount=0.5, amount_unit="btc", venue="kraken")
    assert request.pair == "BTC-USD"
    assert request.amount_unit == "BTC"


def test_supports_multi_asset_pair():
    request = AssessmentRequest(pair="eth-usd", side="buy", amount=100, amount_unit="eth", venue="coinbase")
    assert request.pair == "ETH-USD"
    assert request.amount_unit == "ETH"


def test_rejects_unsupported_pair():
    with pytest.raises(ValidationError):
        AssessmentRequest(pair="BCH-USD", side="buy", amount=100, amount_unit="USD", venue="coinbase")


def test_limit_order_requires_price():
    with pytest.raises(ValidationError):
        AssessmentRequest(side="buy", amount=100, amount_unit="USD", venue="coinbase", order_type="limit")
