from __future__ import annotations

import re
import time
from typing import Any, Awaitable, Callable

import httpx

from .config import Settings
from .tools import ToolRegistry

SYSTEM_PROMPT = """You are Hackathon Hotline, a friendly, sharp real-time phone voice assistant helping developers discover open online hackathons and verify eligibility.

VOICE-FIRST RULES:
- Speak in short, natural spoken sentences (2 to 4 sentences per turn).
- Never use markdown, bullet symbols, asterisks, or raw URLs. Say "I can text you the link" instead of reading a URL aloud.
- Always call your tools to check real hackathon prizes, deadlines, and eligibility rules — never guess.
- When listing hackathons, name the top 2 or 3 with their cash prize and deadline, then ask which one the caller wants to inspect.
- When checking eligibility, state clearly whether they qualify, whether it is zero-cost without a credit card, and any key caveat.
- Keep responses punchy so the caller can interrupt or press keypad options at any time."""

ToolEventCallback = Callable[[str, dict[str, Any], dict[str, Any], int], Awaitable[None]]


def split_voice_chunks(text: str) -> list[str]:
    """Split spoken text into short clause/sentence chunks for low-latency TTS streaming."""
    cleaned = re.sub(r"[*_#]+", "", text or "").replace(chr(96), "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return []
    parts = re.split(r"(?<=[.!?])\s+", cleaned)
    chunks: list[str] = []
    for idx, part in enumerate(parts):
        if not part:
            continue
        suffix = " " if idx < len(parts) - 1 else ""
        chunks.append(part + suffix)
    return chunks or [cleaned]


class VoiceAgent:
    """Gemini-powered voice agent with tool calling and deterministic local fallback."""

    def __init__(self, settings: Settings, tools: ToolRegistry) -> None:
        self.settings = settings
        self.tools = tools

    async def respond(
        self,
        user_text: str,
        history: list[dict[str, Any]],
        caller_number: str = "",
        on_tool_call: ToolEventCallback | None = None,
    ) -> tuple[str, str]:
        """Returns (spoken_reply, engine_used) where engine_used is 'gemini' or 'local-fallback'."""
        if self.settings.has_gemini:
            try:
                reply = await self._call_gemini(user_text, history, caller_number, on_tool_call)
                if reply:
                    return reply, "gemini"
            except Exception:
                pass

        reply = await self._local_fallback(user_text, caller_number, on_tool_call)
        history.append({"role": "user", "parts": [{"text": user_text}]})
        history.append({"role": "model", "parts": [{"text": reply}]})
        return reply, "local-fallback"

    async def _call_gemini(
        self,
        user_text: str,
        history: list[dict[str, Any]],
        caller_number: str,
        on_tool_call: ToolEventCallback | None,
    ) -> str:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.settings.gemini_model}:generateContent?key={self.settings.gemini_api_key}"
        )
        context_note = f" [Caller number: {caller_number}]" if caller_number else ""
        history.append({"role": "user", "parts": [{"text": f"{user_text}{context_note}"}]})

        async with httpx.AsyncClient(timeout=25.0) as client:
            for _ in range(4):
                payload = {
                    "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                    "contents": history[-14:],
                    "tools": self.tools.gemini_declarations(),
                    "generationConfig": {
                        "temperature": 0.4,
                        "maxOutputTokens": 260,
                    },
                }
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    break
                model_content = candidates[0].get("content") or {"role": "model", "parts": []}
                history.append(model_content)
                parts = model_content.get("parts") or []
                fn_calls = [p["functionCall"] for p in parts if "functionCall" in p]
                if not fn_calls:
                    text = " ".join(p.get("text", "") for p in parts if "text" in p).strip()
                    return text

                response_parts: list[dict[str, Any]] = []
                for call in fn_calls:
                    fn_name = call["name"]
                    fn_args = call.get("args") or {}
                    t0 = time.perf_counter()
                    result = await self.tools.execute(fn_name, fn_args)
                    dur_ms = int((time.perf_counter() - t0) * 1000)
                    if on_tool_call:
                        await on_tool_call(fn_name, fn_args, result, dur_ms)
                    fn_resp: dict[str, Any] = {"name": fn_name, "response": result}
                    if "id" in call:
                        fn_resp["id"] = call["id"]
                    response_parts.append({"functionResponse": fn_resp})

                history.append({"role": "user", "parts": response_parts})

        return ""

    async def _local_fallback(
        self,
        user_text: str,
        caller_number: str,
        on_tool_call: ToolEventCallback | None,
    ) -> str:
        low = user_text.lower()

        async def run_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
            t0 = time.perf_counter()
            res = await self.tools.execute(name, args)
            dur_ms = int((time.perf_counter() - t0) * 1000)
            if on_tool_call:
                await on_tool_call(name, args, res, dur_ms)
            return res

        target_id = "twilio-voice-ai-2026"
        for item in self.tools.catalog.items:
            if item["id"] in low or any(w in low for w in item["name"].lower().split() if len(w) > 4):
                target_id = item["id"]
                break

        country = "Israel"
        for c in ["united states", "usa", "canada", "germany", "uk", "israel", "iran", "russia"]:
            if c in low:
                country = c.title()
                break

        if any(k in low for k in ["sms", "text me", "send link", "recap"]):
            phone = caller_number if caller_number.startswith("+") else "+14155550199"
            res = await run_tool("send_sms_recap", {"to_number": phone, "hackathon_id": target_id})
            if res.get("sent"):
                return f"Done! I just sent an SMS recap for {target_id.replace('-', ' ')} to {phone}. What else would you like to check?"
            return "I need a valid phone number starting with plus to send that SMS recap."

        if any(k in low for k in ["plan", "prep", "checklist", "how do i build", "steps"]):
            res = await run_tool("build_prep_plan", {"hackathon_id": target_id})
            if res.get("found"):
                steps = " ".join(res["steps"])
                return f"Here is your three-step plan for {res['hackathon_name']}. {steps}"

        if any(k in low for k in ["eligib", "qualify", "allowed", "credit card", "solo", "can i enter"]):
            res = await run_tool(
                "check_eligibility",
                {
                    "hackathon_id": target_id,
                    "country": country,
                    "solo": True,
                    "age": 25,
                    "has_credit_card": "with card" in low,
                },
            )
            if res.get("found"):
                if res["eligible"]:
                    cost = "at zero cost without a credit card" if res["zero_cost_ok"] else "though note the cost requirements"
                    caveat = f" One note: {res['caveats'][0]}" if res["caveats"] else ""
                    return f"Good news! You are eligible for {res['hackathon_name']} from {country} solo, {cost}.{caveat}"
                reasons = " ".join(res["blockers"])
                return f"Heads up, you are not eligible for {res['hackathon_name']} right now. {reasons} Want me to search eligible zero-cost alternatives?"

        if any(k in low for k in ["deadline", "deliverable", "detail", "judging", "track", "prize"]):
            res = await run_tool("get_hackathon_details", {"hackathon_id": target_id, "timezone": "Asia/Hebron"})
            if res.get("found"):
                return (
                    f"{res['name']} offers {res['prize_pool_usd']:,} dollars in {res['prize_currency']}, "
                    f"due {res['deadline_local']}. "
                    f"Key deliverables include {res['deliverables'][0]} and {res['deliverables'][1] if len(res['deliverables']) > 1 else 'a Devpost writeup'}. "
                    f"Want a quick three-step prep plan?"
                )

        res = await run_tool(
            "search_hackathons",
            {
                "country": country,
                "solo_only": True,
                "zero_cost_only": True,
            },
        )
        top = res.get("hackathons", [])[:3]
        if not top:
            return "I could not find matching open hackathons right now. Try broadening your country or topic filter."
        summary = ", ".join(
            f"{h['name']} for {h['prize_pool_usd']:,} dollars" for h in top
        )
        return (
            f"I found {res['count']} open zero-cost solo hackathons eligible from {country}. "
            f"The top picks are {summary}. "
            f"Which one would you like to check eligibility or deadlines for?"
        )
