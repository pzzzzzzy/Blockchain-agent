from btc_risk_agent.clients import _rfc3339


def test_rfc3339_nanoseconds_are_supported_on_python_39():
    value = _rfc3339("2026-11-17T08:43:07.512646641Z")
    assert value.microsecond == 512646
    assert value.isoformat() == "2026-11-17T08:43:07.512646+00:00"
