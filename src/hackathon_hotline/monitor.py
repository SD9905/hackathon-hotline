from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CallMonitor:
    """In-memory state store and WebSocket fan-out for the Live Call Monitor UI."""

    def __init__(self, max_calls: int = 25) -> None:
        self._max_calls = max_calls
        self._calls: dict[str, dict[str, Any]] = {}
        self._order: list[str] = []
        self._subscribers: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._subscribers.add(ws)
            snapshot = self.list_calls()
        await ws.send_json({"type": "snapshot", "calls": snapshot})

    async def unsubscribe(self, ws: WebSocket) -> None:
        async with self._lock:
            self._subscribers.discard(ws)

    def list_calls(self) -> list[dict[str, Any]]:
        return [self._calls[cid] for cid in reversed(self._order) if cid in self._calls]

    async def start_call(
        self,
        call_sid: str,
        caller: str,
        callee: str,
        mode: str = "twilio",
    ) -> dict[str, Any]:
        record = {
            "call_sid": call_sid,
            "from": caller or "unknown",
            "to": callee or "hotline",
            "mode": mode,
            "status": "active",
            "started_at": _now_iso(),
            "ended_at": None,
            "interrupts": 0,
            "dtmf_events": [],
            "last_ttft_ms": None,
            "transcript": [],
            "tool_calls": [],
        }
        async with self._lock:
            self._calls[call_sid] = record
            if call_sid in self._order:
                self._order.remove(call_sid)
            self._order.append(call_sid)
            while len(self._order) > self._max_calls:
                old = self._order.pop(0)
                self._calls.pop(old, None)
        await self.broadcast({"type": "call_started", "call": record})
        return record

    async def add_transcript(
        self,
        call_sid: str,
        role: str,
        text: str,
        ttft_ms: int | None = None,
        interrupted: bool = False,
    ) -> None:
        entry = {
            "role": role,
            "text": text,
            "at": _now_iso(),
            "ttft_ms": ttft_ms,
            "interrupted": interrupted,
        }
        async with self._lock:
            call = self._calls.get(call_sid)
            if call is not None:
                call["transcript"].append(entry)
                if ttft_ms is not None:
                    call["last_ttft_ms"] = ttft_ms
        await self.broadcast({"type": "transcript", "call_sid": call_sid, "entry": entry})

    async def add_tool_call(
        self,
        call_sid: str,
        name: str,
        args: dict[str, Any],
        result: dict[str, Any],
        duration_ms: int,
    ) -> None:
        entry = {
            "name": name,
            "args": args,
            "result": result,
            "duration_ms": duration_ms,
            "at": _now_iso(),
        }
        async with self._lock:
            call = self._calls.get(call_sid)
            if call is not None:
                call["tool_calls"].append(entry)
        await self.broadcast({"type": "tool_call", "call_sid": call_sid, "entry": entry})

    async def record_interrupt(self, call_sid: str, utterance_until_interrupt: str) -> None:
        async with self._lock:
            call = self._calls.get(call_sid)
            if call is not None:
                call["interrupts"] += 1
        await self.broadcast(
            {
                "type": "interrupt",
                "call_sid": call_sid,
                "utterance_until_interrupt": utterance_until_interrupt,
                "at": _now_iso(),
            }
        )

    async def record_dtmf(self, call_sid: str, digit: str, action: str) -> None:
        event = {"digit": digit, "action": action, "at": _now_iso()}
        async with self._lock:
            call = self._calls.get(call_sid)
            if call is not None:
                call["dtmf_events"].append(event)
        await self.broadcast({"type": "dtmf", "call_sid": call_sid, "event": event})

    async def end_call(self, call_sid: str) -> None:
        async with self._lock:
            call = self._calls.get(call_sid)
            if call is not None:
                call["status"] = "ended"
                call["ended_at"] = _now_iso()
        await self.broadcast({"type": "call_ended", "call_sid": call_sid, "at": _now_iso()})

    async def broadcast(self, event: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._subscribers)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(event)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._subscribers.discard(ws)
