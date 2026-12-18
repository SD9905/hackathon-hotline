from __future__ import annotations

from fastapi.testclient import TestClient

from hackathon_hotline.app import create_app
from hackathon_hotline.config import Settings


def test_health_index_and_catalog_apis() -> None:
    app = create_app(Settings(gemini_api_key=""))
    client = TestClient(app)

    idx = client.get("/")
    assert idx.status_code == 200
    assert "Hackathon Hotline" in idx.text

    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    assert health["catalog_count"] >= 6

    all_h = client.get("/api/hackathons").json()
    assert all_h["count"] >= 6

    filtered = client.get("/api/hackathons?country=Israel&solo_only=true&zero_cost_only=true").json()
    assert filtered["count"] >= 4
    assert all(h["id"] != "pico-space-program-2026" for h in filtered["hackathons"])


def test_outbound_call_validation() -> None:
    app = create_app(Settings(gemini_api_key="", twilio_account_sid="", twilio_auth_token="", twilio_phone_number=""))
    client = TestClient(app)

    # Invalid phone format
    r1 = client.post("/api/outbound-call", json={"to_number": "12345"})
    assert r1.status_code == 400

    # Valid E.164 but missing Twilio credentials
    r2 = client.post("/api/outbound-call", json={"to_number": "+14155550199"})
    assert r2.status_code == 400
    assert "Twilio credentials" in r2.json()["detail"]
