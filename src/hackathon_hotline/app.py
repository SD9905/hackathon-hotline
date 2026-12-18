from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any
from xml.sax.saxutils import quoteattr

import httpx
from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .catalog import HackathonCatalog
from .config import Settings, get_settings
from .gemini_agent import VoiceAgent, split_voice_chunks
from .monitor import CallMonitor
from .tools import ToolRegistry
from .twilio_security import validate_twilio_signature

STATIC_DIR = Path(__file__).resolve().parent / "static"

DTMF_PROMPTS: dict[str, tuple[str, str]] = {
    "1": ("Top $0 Hackathons", "Find the top open zero-cost solo hackathons eligible from Israel."),
    "2": ("Check Eligibility", "Check my eligibility for Twilio Voice AI Hackathon from Israel solo with no credit card."),
    "3": ("Deadlines & Deliverables", "Give me the deadline, tracks, and deliverables for Twilio Voice AI Hackathon."),
    "0": ("Help Menu", "Briefly explain what I can ask you or press on my keypad."),
}


class OutboundCallRequest(BaseModel):
    to_number: str
    public_host: str | None = None


def build_twiml(ws_url: str, settings: Settings) -> str:
    welcome = (
        "Welcome to Hackathon Hotline! Ask me for open zero-cost hackathons, "
        "check your country or solo eligibility, or press 1 for top prizes, "
        "2 for eligibility, or 3 for deadlines."
    )
    hints = "Twilio, ConversationRelay, Devpost, DoraHacks, Cognizant, Stellar, Israel, eligibility, solo, zero cost"
    attrs = [
        f"url={quoteattr(ws_url)}",
        f"welcomeGreeting={quoteattr(welcome)}",
        'welcomeGreetingInterruptible="any"',
        f"language={quoteattr(settings.language)}",
        f"ttsProvider={quoteattr(settings.tts_provider)}",
        f"voice={quoteattr(settings.tts_voice)}",
        f"transcriptionProvider={quoteattr(settings.transcription_provider)}",
        'dtmfDetection="true"',
        'interruptible="true"',
        f"hints={quoteattr(hints)}",
    ]
    attr_str = " ".join(attrs)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        "  <Connect>\n"
        f"    <ConversationRelay {attr_str} />\n"
        "  </Connect>\n"
        "</Response>\n"
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    catalog = HackathonCatalog(cfg.catalog_path)
    tools = ToolRegistry(catalog, cfg)
    agent = VoiceAgent(cfg, tools)
    monitor = CallMonitor()

    app = FastAPI(title="Hackathon Hotline", version="0.1.0")
    app.state.settings = cfg
    app.state.catalog = catalog
    app.state.tools = tools
    app.state.agent = agent
    app.state.monitor = monitor

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        html_path = STATIC_DIR / "index.html"
        if not html_path.exists():
            return HTMLResponse("<h1>Hackathon Hotline</h1><p>Static UI missing.</p>")
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "hackathon-hotline",
            "gemini_configured": cfg.has_gemini,
            "gemini_model": cfg.gemini_model,
            "twilio_configured": cfg.has_twilio,
            "catalog_count": len(catalog.items),
        }

    @app.get("/api/hackathons")
    async def list_hackathons(
        country: str | None = None,
        solo_only: bool = False,
        zero_cost_only: bool = False,
    ) -> dict[str, Any]:
        if country or solo_only or zero_cost_only:
            return tools.search_hackathons(
                country=country,
                solo_only=solo_only,
                zero_cost_only=zero_cost_only,
            )
        return {"count": len(catalog.items), "hackathons": catalog.items}

    @app.get("/api/calls")
    async def list_calls() -> dict[str, Any]:
        return {"calls": monitor.list_calls()}

    async def _handle_twiml(request: Request) -> Response:
        if cfg.validate_twilio_signature:
            form_data = await request.form()
            params = {str(k): str(v) for k, v in form_data.items()}
            sig = request.headers.get("X-Twilio-Signature")
            proto = request.headers.get("X-Forwarded-Proto", request.url.scheme)
            host = cfg.public_host or request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or request.url.netloc
            full_url = f"{proto}://{host}{request.url.path}"
            if request.url.query:
                full_url += f"?{request.url.query}"
            if not validate_twilio_signature(full_url, params, sig, cfg.twilio_auth_token):
                raise HTTPException(status_code=403, detail="Invalid X-Twilio-Signature")

        host = cfg.public_host or request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or "localhost:8000"
        host = host.replace("https://", "").replace("http://", "").rstrip("/")
        ws_url = f"wss://{host}/ws"
        xml = build_twiml(ws_url, cfg)
        return Response(content=xml, media_type="application/xml")

    @app.post("/twiml")
    @app.get("/twiml")
    async def twiml_endpoint(request: Request) -> Response:
        return await _handle_twiml(request)

    @app.post("/voice")
    @app.get("/voice")
    async def voice_endpoint(request: Request) -> Response:
        return await _handle_twiml(request)

    @app.post("/api/outbound-call")
    async def outbound_call(payload: OutboundCallRequest, request: Request) -> JSONResponse:
        to_num = payload.to_number.strip()
        if not to_num.startswith("+") or len(to_num) < 8:
            raise HTTPException(status_code=400, detail="to_number must be a valid E.164 phone number starting with +")
        if not cfg.has_twilio:
            raise HTTPException(
                status_code=400,
                detail="Twilio credentials (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_PHONE_NUMBER) are not configured.",
            )
        host = (payload.public_host or cfg.public_host or request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or "").strip()
        host = host.replace("https://", "").replace("http://", "").rstrip("/")
        if not host or "localhost" in host or "127.0.0.1" in host:
            raise HTTPException(status_code=400, detail="A public HTTPS host (e.g. ngrok or Render) is required for Twilio outbound calls.")

        twiml_url = f"https://{host}/twiml"
        api_url = f"https://api.twilio.com/2010-04-01/Accounts/{cfg.twilio_account_sid}/Calls.json"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                api_url,
                auth=(cfg.twilio_account_sid, cfg.twilio_auth_token),
                data={
                    "To": to_num,
                    "From": cfg.twilio_phone_number,
                    "Url": twiml_url,
                },
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail=f"Twilio API error: {resp.status_code}")
        data = resp.json()
        return JSONResponse({"status": "initiated", "call_sid": data.get("sid"), "to": to_num, "twiml_url": twiml_url})

    @app.websocket("/ws/monitor")
    async def ws_monitor(websocket: WebSocket) -> None:
        await monitor.subscribe(websocket)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            await monitor.unsubscribe(websocket)

    @app.websocket("/ws")
    async def ws_conversation_relay(websocket: WebSocket) -> None:
        await websocket.accept()
        call_sid = f"CA_LOCAL_{uuid.uuid4().hex[:10]}"
        caller_number = ""
        history: list[dict[str, Any]] = []
        active_task: asyncio.Task[None] | None = None
        started = False
        send_lock = asyncio.Lock()

        async def send_ws(payload: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(payload)

        async def cancel_active() -> None:
            nonlocal active_task
            if active_task and not active_task.done():
                active_task.cancel()
                try:
                    await active_task
                except asyncio.CancelledError:
                    pass
                active_task = None

        async def run_turn(prompt_text: str) -> None:
            t_start = time.perf_counter()

            async def on_tool(name: str, args: dict[str, Any], result: dict[str, Any], dur_ms: int) -> None:
                await monitor.add_tool_call(call_sid, name, args, result, dur_ms)

            reply, _engine = await agent.respond(
                user_text=prompt_text,
                history=history,
                caller_number=caller_number,
                on_tool_call=on_tool,
            )
            chunks = split_voice_chunks(reply)
            if not chunks:
                chunks = ["Sorry, I missed that. Could you repeat your question?"]

            ttft_ms = int((time.perf_counter() - t_start) * 1000)
            spoken_so_far: list[str] = []
            try:
                for idx, chunk in enumerate(chunks):
                    is_last = idx == len(chunks) - 1
                    await send_ws(
                        {
                            "type": "text",
                            "token": chunk,
                            "last": is_last,
                        }
                    )
                    spoken_so_far.append(chunk)
                    if not is_last:
                        await asyncio.sleep(0.05)
                await monitor.add_transcript(call_sid, "assistant", "".join(spoken_so_far).strip(), ttft_ms=ttft_ms)
            except asyncio.CancelledError:
                partial = "".join(spoken_so_far).strip()
                if partial:
                    await monitor.add_transcript(
                        call_sid,
                        "assistant",
                        f"{partial} [interrupted]",
                        ttft_ms=ttft_ms,
                        interrupted=True,
                    )
                raise

        try:
            while True:
                raw = await websocket.receive_text()
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    continue

                msg_type = msg.get("type")

                if msg_type == "setup":
                    call_sid = msg.get("callSid") or call_sid
                    caller_number = msg.get("from") or ""
                    callee = msg.get("to") or cfg.twilio_phone_number or "Hackathon Hotline"
                    mode = "simulator" if str(call_sid).startswith("CA_SIM_") else "twilio"
                    await monitor.start_call(call_sid, caller_number, callee, mode=mode)
                    started = True

                elif msg_type == "prompt":
                    if not started:
                        await monitor.start_call(call_sid, caller_number, "Hackathon Hotline", mode="simulator")
                        started = True
                    voice_prompt = (msg.get("voicePrompt") or "").strip()
                    if not voice_prompt:
                        continue
                    if msg.get("last") is False:
                        continue
                    await cancel_active()
                    await monitor.add_transcript(call_sid, "caller", voice_prompt)
                    if any(bye in voice_prompt.lower() for bye in ["goodbye", "hang up", "end call", "bye bye"]):
                        farewell = "Thanks for calling Hackathon Hotline! Good luck shipping your project. Goodbye!"
                        await send_ws({"type": "text", "token": farewell, "last": True})
                        await monitor.add_transcript(call_sid, "assistant", farewell, ttft_ms=5)
                        await send_ws({"type": "end", "handoffData": json.dumps({"reason": "caller_goodbye"})})
                        break
                    active_task = asyncio.create_task(run_turn(voice_prompt))

                elif msg_type == "interrupt":
                    utterance = msg.get("utteranceUntilInterrupt", "")
                    await cancel_active()
                    if started:
                        await monitor.record_interrupt(call_sid, utterance)

                elif msg_type == "dtmf":
                    if not started:
                        await monitor.start_call(call_sid, caller_number, "Hackathon Hotline", mode="simulator")
                        started = True
                    digit = str(msg.get("digit", "")).strip()
                    if digit in DTMF_PROMPTS:
                        label, synth_prompt = DTMF_PROMPTS[digit]
                        await cancel_active()
                        await monitor.record_dtmf(call_sid, digit, label)
                        await monitor.add_transcript(call_sid, "caller", f"[Keypad {digit}] {label}")
                        active_task = asyncio.create_task(run_turn(synth_prompt))
                    else:
                        await send_ws(
                            {
                                "type": "text",
                                "token": "Press 1 for top zero-cost hackathons, 2 for eligibility, 3 for deadlines, or 0 for help.",
                                "last": True,
                            }
                        )

                elif msg_type == "error":
                    desc = msg.get("description") or "Unknown ConversationRelay error"
                    if started:
                        await monitor.add_transcript(call_sid, "system", f"Twilio error: {desc}")

        except WebSocketDisconnect:
            pass
        finally:
            await cancel_active()
            if started:
                await monitor.end_call(call_sid)

    return app


app = create_app()
