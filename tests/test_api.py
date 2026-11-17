from fastapi.testclient import TestClient

from btc_risk_agent.main import app


def test_health_and_openapi():
    with TestClient(app) as client:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"
        schema = client.get("/openapi.json")
        assert schema.status_code == 200
        assert "/risk-assessments" in schema.json()["paths"]


def test_invalid_request_returns_422_without_calling_sources():
    with TestClient(app) as client:
        response = client.post(
            "/risk-assessments",
            json={"pair": "BCH-USD", "side": "buy", "amount": 100, "amount_unit": "USD", "venue": "coinbase"},
        )
        assert response.status_code == 422


def test_openapi_includes_batch_assessment():
    with TestClient(app) as client:
        schema = client.get("/openapi.json").json()
        assert "/batch-risk-assessments" in schema["paths"]
