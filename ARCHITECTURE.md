# Architecture — Hackathon Hotline

## System Overview

```mermaid
flowchart LR
    Caller((Phone Caller)) -->|PSTN / Voice| Twilio[Twilio Voice + ConversationRelay]
    Twilio -->|POST /twiml| API[FastAPI Backend]
    Twilio <-->|WSS /ws JSON| WS[ConversationRelay WS Handler]
    WS --> Agent[VoiceAgent: Gemini Flash + Tool Loop]
    Agent --> Tools[5 Deterministic Tools]
    Tools --> Catalog[(data/hackathons.json)]
    Tools -->|Optional REST| TwilioSMS[Twilio SMS API]
    WS -->|Broadcast Events| Monitor[CallMonitor Hub]
    Monitor -->|WSS /ws/monitor| UI[Live Call Monitor & Simulator UI]
    UI <-->|Simulator WSS /ws| WS
```

## ConversationRelay WebSocket Sequence (Including Barge-In)

```mermaid
sequenceDiagram
    participant C as Caller
    participant T as Twilio ConversationRelay
    participant S as Hackathon Hotline (/ws)
    participant G as Gemini + Deterministic Tools

    C->>T: Dials Twilio Number
    T->>S: POST /twiml
    S-->>T: <Response><Connect><ConversationRelay url="wss://.../ws" dtmfDetection="true" interruptible="true"/></Connect></Response>
    T->>S: WS connect + {"type":"setup","callSid":"CA...","from":"+972..."}
    C->>T: "Find open zero-cost solo hackathons eligible from Israel."
    T->>S: {"type":"prompt","voicePrompt":"...","last":true}
    S->>G: generateContent(history, 5 functionDeclarations)
    G-->>S: functionCall: search_hackathons(country="Israel", solo_only=true, zero_cost_only=true)
    S->>G: functionResponse(verified catalog matches)
    G-->>S: Concise spoken answer (no markdown/URLs)
    loop Sentence-by-sentence streaming
        S-->>T: {"type":"text","token":"I found 5 open... ","last":false}
        T-->>C: Real-time ElevenLabs TTS
    end
    C->>T: Speaks mid-sentence (Barge-In)
    T->>S: {"type":"interrupt","utteranceUntilInterrupt":"..."}
    S->>S: active_task.cancel() (aborts remaining chunks cleanly)
    C->>T: Presses keypad "2"
    T->>S: {"type":"dtmf","digit":"2"}
    S->>G: check_eligibility("twilio-voice-ai-2026", country="Israel", solo=true, has_credit_card=false)
    S-->>T: {"type":"text","token":"Good news! You are eligible...","last":true}
```

## Low-Latency & Interruption Design
- **Voice-First Prompting:** System prompt enforces 2–4 short spoken sentences with zero markdown or raw URLs, minimizing token generation time and TTS synthesis latency.
- **Chunked Token Streaming:** Replies are split at sentence boundaries and emitted immediately as `{ "type": "text", "token": ..., "last": false/true }` so ConversationRelay begins TTS playback on the first sentence.
- **Clean Barge-In Cancellation:** Every turn executes inside a tracked `asyncio.Task`. Incoming `interrupt`, `dtmf`, or new `prompt` messages cancel the active task cleanly before starting the next turn, preventing overlapping audio.
- **Gemini Multi-Turn Tool Safety:** The agent preserves the full model `content` object (including `thoughtSignature` on Gemini 2.5+/3+ models) across tool-calling turns, and gracefully degrades to a deterministic tool-backed local engine if `GEMINI_API_KEY` is absent or rate-limited.

## Deterministic Tool Schemas
| Tool | Purpose | Key Inputs |
| --- | --- | --- |
| `search_hackathons` | Filter verified open hackathons | `country`, `solo_only`, `zero_cost_only`, `min_prize_usd`, `topic` |
| `check_eligibility` | Deterministic rule & $0-cost verifier | `hackathon_id`, `country`, `solo`, `age`, `has_credit_card`, `is_student` |
| `get_hackathon_details` | Tracks, deliverables, judging, local deadline | `hackathon_id`, `timezone` |
| `build_prep_plan` | Spoken 3-step build & submission checklist | `hackathon_id`, `days_left` |
| `send_sms_recap` | Sends prize, deadline & URL via Twilio SMS | `to_number`, `hackathon_id` |
