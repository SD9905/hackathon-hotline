from __future__ import annotations

import json

from fastapi.testclient import TestClient

from hackathon_hotline.app import create_app
from hackathon_hotline.config import Settings


def _collect_turn(ws) -> list[dict]:
    frames = []
    while True:
        msg = ws.receive_json()
        frames.append(msg)
        if msg.get("type") == "text" and msg.get("last") is True:
            break
        if msg.get("type") == "end":
            break
    return frames


def test_conversation_relay_full_lifecycle_and_monitor() -> None:
    app = create_app(Settings(gemini_api_key=""))
    client = TestClient(app)

    with client.websocket_connect("/ws/monitor") as mon:
        snap = mon.receive_json()
        assert snap["type"] == "snapshot"

        with client.websocket_connect("/ws") as ws:
            ws.send_json(
                {
                    "type": "setup",
                    "sessionId": "VX_TEST_1",
                    "callSid": "CA_SIM_TEST1",
                    "from": "+972501234567",
                    "to": "+18005550199",
                    "direction": "inbound",
                }
            )

            # 1. Voice prompt -> streamed text chunks ending with last=True
            ws.send_json(
                {
                    "type": "prompt",
                    "voicePrompt": "Find open zero-cost solo hackathons eligible from Israel.",
                    "lang": "en-US",
                    "last": True,
                }
            )
            frames = _collect_turn(ws)
            assert len(frames) >= 1
            assert all(f["type"] == "text" for f in frames)
            assert frames[-1]["last"] is True
            spoken = "".join(f["token"] for f in frames)
            assert "Twilio" in spoken or "eligible" in spoken.lower()

            # 2. DTMF press "2" -> eligibility check
            ws.send_json({"type": "dtmf", "digit": "2"})
            dtmf_frames = _collect_turn(ws)
            dtmf_spoken = "".join(f["token"] for f in dtmf_frames)
            assert "eligible" in dtmf_spoken.lower()

            # 3. Unknown DTMF digit -> keypad help
            ws.send_json({"type": "dtmf", "digit": "9"})
            help_frames = _collect_turn(ws)
            assert "Press 1" in help_frames[0]["token"]

            # 4. Barge-in interrupt + error event
            ws.send_json(
                {
                    "type": "interrupt",
                    "utteranceUntilInterrupt": "I found",
                    "durationUntilInterruptMs": 280,
                }
            )
            ws.send_json({"type": "error", "description": "Simulated minor warning"})

            # 5. Goodbye -> sends text + ConversationRelay end message
            ws.send_json({"type": "prompt", "voicePrompt": "Thanks, goodbye!", "last": True})
            farewell = ws.receive_json()
            assert farewell["type"] == "text"
            end_msg = ws.receive_json()
            assert end_msg["type"] == "end"
            handoff = json.loads(end_msg["handoffData"])
            assert handoff["reason"] == "caller_goodbye"

    calls = client.get("/api/calls").json()["calls"]
    assert len(calls) == 1
    call = calls[0]
    assert call["call_sid"] == "CA_SIM_TEST1"
    assert call["status"] == "ended"
    assert call["interrupts"] == 1
    assert len(call["dtmf_events"]) == 1
    assert len(call["tool_calls"]) >= 2
