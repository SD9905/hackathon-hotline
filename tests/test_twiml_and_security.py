from __future__ import annotations

import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from hackathon_hotline.app import create_app
from hackathon_hotline.config import Settings
from hackathon_hotline.twilio_security import compute_twilio_signature


def test_twiml_and_voice_return_valid_conversation_relay_xml() -> None:
    app = create_app(Settings(gemini_api_key="", public_host="demo.ngrok-free.app"))
    client = TestClient(app)

    for path in ("/twiml", "/voice"):
        resp = client.post(path)
        assert resp.status_code == 200
        assert "application/xml" in resp.headers["content-type"]

        root = ET.fromstring(resp.text)
        assert root.tag == "Response"
        connect = root.find("Connect")
        assert connect is not None
        relay = connect.find("ConversationRelay")
        assert relay is not None
        assert relay.attrib["url"] == "wss://demo.ngrok-free.app/ws"
        assert relay.attrib["dtmfDetection"] == "true"
        assert relay.attrib["interruptible"] == "true"
        assert "Hackathon Hotline" in relay.attrib["welcomeGreeting"]
        assert relay.attrib["language"] == "en-US"


def test_twiml_uses_forwarded_host_when_public_host_unset() -> None:
    app = create_app(Settings(gemini_api_key="", public_host=""))
    client = TestClient(app)

    resp = client.post("/twiml", headers={"X-Forwarded-Host": "hotline.example.com"})
    assert resp.status_code == 200
    root = ET.fromstring(resp.text)
    relay = root.find("./Connect/ConversationRelay")
    assert relay is not None
    assert relay.attrib["url"] == "wss://hotline.example.com/ws"


def test_twilio_signature_validation_enforced_when_enabled() -> None:
    token = "test_auth_token_12345"
    app = create_app(
        Settings(
            gemini_api_key="",
            public_host="secure.example.com",
            twilio_auth_token=token,
            validate_twilio_signature=True,
        )
    )
    client = TestClient(app)

    # Missing signature -> 403
    bad = client.post("/twiml", data={"CallSid": "CA123", "From": "+14155550100"})
    assert bad.status_code == 403

    # Valid signature -> 200
    params = {"CallSid": "CA123", "From": "+14155550100"}
    sig = compute_twilio_signature("https://secure.example.com/twiml", params, token)
    ok = client.post(
        "/twiml",
        data=params,
        headers={"X-Forwarded-Proto": "https", "X-Twilio-Signature": sig},
    )
    assert ok.status_code == 200
    assert "<ConversationRelay" in ok.text
