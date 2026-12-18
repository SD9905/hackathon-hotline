# Hackathon Hotline

**Real-time phone Voice AI agent for discovering open online hackathons and verifying country, solo, and $0-cost eligibility — built for Twilio Voice AI Hackathon (Track 1: The Voice AI Agent).**

![Live Call Monitor](docs/screenshots/01-live-call-monitor.png)

## Why Hackathon Hotline?
Indie developers waste hours reading 20-page official hackathon rules only to discover at the end that their country is excluded, solo entries aren't allowed, or a paid GPU/API credit card is mandatory. **Hackathon Hotline** lets any developer dial a phone number (or trigger an outbound call), ask naturally by voice, interrupt mid-sentence, press DTMF shortcuts, and get instant, deterministic answers backed by real tool calls — plus an SMS recap with exact links.

## Key Features
- **100% Protocol-Accurate Twilio ConversationRelay:** Serves `<Response><Connect><ConversationRelay ... /></Connect></Response>` on `POST /twiml` (and `/voice`) and handles `setup`, `prompt`, `interrupt` (cancels active LLM/TTS turn cleanly via `asyncio.Task`), `dtmf`, and `error` over `WS /ws`, streaming sentence chunks as `{ "type": "text", "token": ..., "last": bool }` and ending cleanly with `{ "type": "end" }`.
- **Google Gemini + 5 Deterministic Tools:**
  1. `search_hackathons(country, solo_only, zero_cost_only, min_prize_usd, topic)`
  2. `check_eligibility(hackathon_id, country, solo, age, has_credit_card, is_student)`
  3. `get_hackathon_details(hackathon_id, timezone)`
  4. `build_prep_plan(hackathon_id, days_left)`
  5. `send_sms_recap(to_number, hackathon_id)` (real Twilio SMS when configured, simulated locally otherwise)
- **Zero-Setup Local Demo Mode:** Runs live with a free-tier `GEMINI_API_KEY`, or automatically falls back to a deterministic tool-calling voice engine when no key is set.
- **Live Call Monitor & ConversationRelay Simulator UI (`GET /`):** Watch real-time transcripts, Gemini tool calls, time-to-first-token (TTFT) latency in `ms`, barge-in interrupts, and DTMF events — or simulate a full Twilio ConversationRelay WebSocket call right from the browser.

![Simulator & Tool Calls](docs/screenshots/02-simulator-tool-calls.png)

## Quickstart (Local)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

cp .env.example .env
# Optional: add GEMINI_API_KEY (free tier) to .env

uvicorn hackathon_hotline.app:app --reload --port 8000
```

Open **http://localhost:8000** to use the Live Call Monitor and ConversationRelay Simulator.

Run the test suite:
```bash
pytest -v
```

Refresh the hackathon catalog from Devpost's public API:
```bash
python scripts/refresh_catalog.py
```

## Connecting to a Live Twilio Phone Number (2 Steps)

1. **Expose your server over HTTPS/WSS** (using `ngrok http 8000`, Cloudflare Tunnel, or a free Render Web Service) and set `PUBLIC_HOST=<your-public-host>` in `.env`.
2. **In Twilio Console → Phone Numbers → Manage → Active Numbers → [Your Number] → Voice Configuration:**
   - **A call comes in:** Webhook → `https://<your-public-host>/twiml` (`HTTP POST`)
   - Save, then call your Twilio number! (Optional: set `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, and `VALIDATE_TWILIO_SIGNATURE=true` to enable real SMS recaps, outbound calls via `POST /api/outbound-call`, and `X-Twilio-Signature` HMAC validation.)

## Demo Script (Under 3 Minutes)
1. **Dial the Twilio number** — hear the ConversationRelay welcome greeting.
2. **Ask:** *"Find open zero-cost solo hackathons eligible from Israel."* → Watch `search_hackathons` fire live on the Call Monitor.
3. **Barge-in mid-sentence** or ask: *"Am I eligible for PICO Space Program from Israel?"* → Hear the deterministic blocker (*Israel is excluded*) and see the interrupt counter increment.
4. **Press `2` on the keypad (DTMF)** → Instant eligibility verification for Twilio Voice AI Hackathon (*eligible, $0 via $25 promo code, no credit card*).
5. **Ask:** *"Text me an SMS recap for Twilio Voice AI Hackathon."* → Real Twilio SMS arrives with prize, deadline, and Devpost URL.

## Architecture
See [ARCHITECTURE.md](ARCHITECTURE.md) for the full Mermaid architecture and ConversationRelay sequence diagrams, latency/barge-in design, and tool schemas.

## License
MIT — see [LICENSE](LICENSE).
