from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from .catalog import HackathonCatalog
from .config import Settings

COUNTRY_ALIASES: dict[str, str] = {
    "us": "united states",
    "usa": "united states",
    "u.s.": "united states",
    "u.s.a.": "united states",
    "uk": "united kingdom",
    "u.k.": "united kingdom",
    "il": "israel",
    "uae": "united arab emirates",
    "turkey": "turkiye",
}


def normalize_country(country: str | None) -> str:
    if not country:
        return ""
    cleaned = country.strip().lower()
    return COUNTRY_ALIASES.get(cleaned, cleaned)


def _format_deadline(deadline_utc: str, tz_name: str = "UTC") -> dict[str, Any]:
    try:
        dt_utc = datetime.fromisoformat(deadline_utc.replace("Z", "+00:00"))
    except ValueError:
        return {"local_str": deadline_utc, "timezone": tz_name, "days_left": None}
    try:
        tz = ZoneInfo(tz_name)
        label = tz_name
    except ZoneInfoNotFoundError:
        tz = timezone.utc
        label = "UTC"
    local_dt = dt_utc.astimezone(tz)
    now_utc = datetime.now(timezone.utc)
    days_left = max(0, (dt_utc - now_utc).days)
    return {
        "local_str": local_dt.strftime("%A, %B %d, %Y at %H:%M %Z"),
        "timezone": label,
        "days_left": days_left,
    }


class ToolRegistry:
    """Five deterministic tools exposed to Gemini and the local fallback voice engine."""

    def __init__(self, catalog: HackathonCatalog, settings: Settings) -> None:
        self.catalog = catalog
        self.settings = settings
        self.sms_log: list[dict[str, Any]] = []

    def search_hackathons(
        self,
        country: str | None = None,
        solo_only: bool = False,
        zero_cost_only: bool = False,
        min_prize_usd: int | float = 0,
        topic: str | None = None,
    ) -> dict[str, Any]:
        norm_country = normalize_country(country)
        norm_topic = (topic or "").strip().lower()
        results: list[dict[str, Any]] = []

        for item in self.catalog.items:
            if solo_only and not item.get("solo_allowed", False):
                continue
            if zero_cost_only and (not item.get("zero_cost_possible", False) or item.get("requires_credit_card", False)):
                continue
            if item.get("prize_pool_usd", 0) < int(min_prize_usd or 0):
                continue
            if norm_country:
                excluded = {normalize_country(c) for c in item.get("excluded_countries", [])}
                allowed = {normalize_country(c) for c in item.get("allowed_countries", [])}
                if norm_country in excluded:
                    continue
                if allowed and norm_country not in allowed:
                    continue
            if norm_topic:
                haystack = " ".join(
                    [item.get("name", ""), item.get("platform", ""), *item.get("topics", []), *item.get("tracks", [])]
                ).lower()
                if norm_topic not in haystack:
                    continue

            dl = _format_deadline(item.get("deadline_utc", ""), "UTC")
            results.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "platform": item["platform"],
                    "prize_pool_usd": item["prize_pool_usd"],
                    "top_prize_usd": item.get("top_prize_usd", 0),
                    "prize_currency": item.get("prize_currency", "USD"),
                    "deadline_utc": item.get("deadline_utc"),
                    "days_left": dl["days_left"],
                    "solo_allowed": item.get("solo_allowed", True),
                    "zero_cost_possible": item.get("zero_cost_possible", False),
                    "students_only": item.get("students_only", False),
                    "cost_notes": item.get("cost_notes", ""),
                }
            )

        results.sort(key=lambda r: r["prize_pool_usd"], reverse=True)
        return {
            "count": len(results),
            "filters": {
                "country": country,
                "solo_only": solo_only,
                "zero_cost_only": zero_cost_only,
                "min_prize_usd": int(min_prize_usd or 0),
                "topic": topic,
            },
            "hackathons": results[:5],
        }

    def check_eligibility(
        self,
        hackathon_id: str,
        country: str = "Israel",
        solo: bool = True,
        age: int = 25,
        has_credit_card: bool = False,
        is_student: bool = False,
    ) -> dict[str, Any]:
        item = self.catalog.get(hackathon_id)
        if not item:
            return {
                "found": False,
                "eligible": False,
                "error": f"No hackathon matched '{hackathon_id}'.",
            }

        blockers: list[str] = []
        caveats: list[str] = []
        norm_country = normalize_country(country)

        excluded = {normalize_country(c) for c in item.get("excluded_countries", [])}
        allowed = {normalize_country(c) for c in item.get("allowed_countries", [])}
        if norm_country in excluded:
            blockers.append(f"{country} is explicitly excluded by the official rules.")
        elif allowed and norm_country not in allowed:
            blockers.append(f"{country} is outside the allowed regions ({item.get('eligible_regions')}).")

        if solo and not item.get("solo_allowed", True):
            blockers.append("Solo participation is not allowed; a team is required.")

        min_age = int(item.get("min_age", 18))
        if int(age) < min_age:
            blockers.append(f"Minimum age is {min_age}, caller age is {age}.")

        if item.get("students_only", False) and not is_student:
            blockers.append("This hackathon is restricted to currently enrolled students only.")

        if item.get("requires_credit_card", False) and not has_credit_card:
            blockers.append("Requires a paid account or credit card on file.")

        if item.get("cost_notes"):
            caveats.append(item["cost_notes"])

        return {
            "found": True,
            "hackathon_id": item["id"],
            "hackathon_name": item["name"],
            "eligible": len(blockers) == 0,
            "zero_cost_ok": bool(item.get("zero_cost_possible", False)) and not bool(item.get("requires_credit_card", False)),
            "blockers": blockers,
            "caveats": caveats,
            "checked": {
                "country": country,
                "solo": solo,
                "age": int(age),
                "has_credit_card": has_credit_card,
                "is_student": is_student,
            },
        }

    def get_hackathon_details(
        self,
        hackathon_id: str,
        timezone_name: str = "Asia/Hebron",
    ) -> dict[str, Any]:
        item = self.catalog.get(hackathon_id)
        if not item:
            return {"found": False, "error": f"No hackathon matched '{hackathon_id}'."}

        dl = _format_deadline(item.get("deadline_utc", ""), timezone_name)
        return {
            "found": True,
            "id": item["id"],
            "name": item["name"],
            "platform": item["platform"],
            "url": item["url"],
            "prize_pool_usd": item["prize_pool_usd"],
            "top_prize_usd": item.get("top_prize_usd", 0),
            "prize_currency": item.get("prize_currency", "USD"),
            "deadline_local": dl["local_str"],
            "timezone": dl["timezone"],
            "days_left": dl["days_left"],
            "tracks": item.get("tracks", []),
            "deliverables": item.get("deliverables", []),
            "judging_criteria": item.get("judging_criteria", []),
            "cost_notes": item.get("cost_notes", ""),
        }

    def build_prep_plan(
        self,
        hackathon_id: str,
        days_left: int | None = None,
    ) -> dict[str, Any]:
        item = self.catalog.get(hackathon_id)
        if not item:
            return {"found": False, "error": f"No hackathon matched '{hackathon_id}'."}

        if days_left is None:
            dl = _format_deadline(item.get("deadline_utc", ""), "UTC")
            days_left = dl["days_left"] if dl["days_left"] is not None else 7

        days_left = max(1, int(days_left))
        deliverables = item.get("deliverables", [])
        top_deliverable = deliverables[0] if deliverables else "working end-to-end prototype"
        video_req = next((d for d in deliverables if "video" in d.lower()), "short demo video")

        if days_left <= 3:
            steps = [
                f"Day 1: Ship the core {top_deliverable} and verify every required integration.",
                f"Day 2: Write automated tests, clean README, and record your {video_req}.",
                f"Day 3: Submit on {item['platform']} at least three hours before the deadline.",
            ]
        else:
            phase1 = max(1, days_left // 2)
            phase2 = max(1, days_left - phase1 - 1)
            steps = [
                f"Days 1 to {phase1}: Build the core {top_deliverable} aligned with {item['judging_criteria'][0] if item.get('judging_criteria') else 'the main track'}.",
                f"Next {phase2} days: Polish edge cases, add tests, and document architecture in a public GitHub repo.",
                f"Final day: Record your {video_req}, capture screenshots, and submit early on {item['platform']}.",
            ]

        return {
            "found": True,
            "hackathon_id": item["id"],
            "hackathon_name": item["name"],
            "days_left": days_left,
            "steps": steps,
        }

    async def send_sms_recap(self, to_number: str, hackathon_id: str) -> dict[str, Any]:
        item = self.catalog.get(hackathon_id)
        if not item:
            return {"sent": False, "error": f"No hackathon matched '{hackathon_id}'."}

        cleaned = re.sub(r"[^0-9+]", "", to_number or "")
        if not cleaned.startswith("+") or len(cleaned) < 8:
            return {"sent": False, "error": "Provide a valid E.164 phone number starting with +."}

        dl = _format_deadline(item.get("deadline_utc", ""), "UTC")
        prize_str = f"{item['prize_pool_usd']:,}"
        body = (
            f"Hackathon Hotline Recap: {item['name']} (USD {prize_str} {item['prize_currency']}). "
            f"Deadline: {dl['local_str']}. Link: {item['url']}"
        )

        if self.settings.has_twilio:
            url = (
                f"https://api.twilio.com/2010-04-01/Accounts/"
                f"{self.settings.twilio_account_sid}/Messages.json"
            )
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    url,
                    auth=(self.settings.twilio_account_sid, self.settings.twilio_auth_token),
                    data={
                        "From": self.settings.twilio_phone_number,
                        "To": cleaned,
                        "Body": body,
                    },
                )
            if resp.status_code >= 400:
                return {"sent": False, "mode": "twilio", "error": f"Twilio HTTP {resp.status_code}"}
            sid = resp.json().get("sid", "")
            record = {"mode": "twilio", "sid": sid, "to": cleaned, "hackathon_id": item["id"], "body": body}
            self.sms_log.append(record)
            return {"sent": True, **record}

        record = {
            "mode": "simulated",
            "sid": f"SM_SIM_{len(self.sms_log) + 1:04d}",
            "to": cleaned,
            "hackathon_id": item["id"],
            "body": body,
        }
        self.sms_log.append(record)
        return {"sent": True, **record}

    async def execute(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        args = args or {}
        if name == "search_hackathons":
            return self.search_hackathons(
                country=args.get("country"),
                solo_only=bool(args.get("solo_only", False)),
                zero_cost_only=bool(args.get("zero_cost_only", False)),
                min_prize_usd=args.get("min_prize_usd", 0),
                topic=args.get("topic"),
            )
        if name == "check_eligibility":
            return self.check_eligibility(
                hackathon_id=str(args.get("hackathon_id", "")),
                country=str(args.get("country", "Israel")),
                solo=bool(args.get("solo", True)),
                age=int(args.get("age", 25)),
                has_credit_card=bool(args.get("has_credit_card", False)),
                is_student=bool(args.get("is_student", False)),
            )
        if name == "get_hackathon_details":
            return self.get_hackathon_details(
                hackathon_id=str(args.get("hackathon_id", "")),
                timezone_name=str(args.get("timezone", "Asia/Hebron")),
            )
        if name == "build_prep_plan":
            raw_days = args.get("days_left")
            return self.build_prep_plan(
                hackathon_id=str(args.get("hackathon_id", "")),
                days_left=int(raw_days) if raw_days is not None else None,
            )
        if name == "send_sms_recap":
            return await self.send_sms_recap(
                to_number=str(args.get("to_number", "")),
                hackathon_id=str(args.get("hackathon_id", "")),
            )
        return {"error": f"Unknown tool: {name}"}

    @staticmethod
    def gemini_declarations() -> list[dict[str, Any]]:
        return [
            {
                "functionDeclarations": [
                    {
                        "name": "search_hackathons",
                        "description": "Search open online hackathons filtered by country eligibility, solo entry, zero-cost / no-credit-card feasibility, minimum prize pool, and topic.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "country": {"type": "STRING", "description": "Caller's country, e.g. Israel, United States, Germany."},
                                "solo_only": {"type": "BOOLEAN", "description": "Only return hackathons allowing solo participants."},
                                "zero_cost_only": {"type": "BOOLEAN", "description": "Only return hackathons doable at $0 with no credit card."},
                                "min_prize_usd": {"type": "INTEGER", "description": "Minimum total prize pool in USD."},
                                "topic": {"type": "STRING", "description": "Keyword such as voice-ai, agents, blockchain, esports."},
                            },
                        },
                    },
                    {
                        "name": "check_eligibility",
                        "description": "Deterministically verify whether a caller is eligible for a specific hackathon and whether it can be completed at $0 without a credit card.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "hackathon_id": {"type": "STRING", "description": "Hackathon slug or name."},
                                "country": {"type": "STRING", "description": "Caller's country."},
                                "solo": {"type": "BOOLEAN", "description": "True if participating solo."},
                                "age": {"type": "INTEGER", "description": "Caller's age in years."},
                                "has_credit_card": {"type": "BOOLEAN", "description": "True if caller is willing to put a credit card on file."},
                                "is_student": {"type": "BOOLEAN", "description": "True if caller is a currently enrolled student."},
                            },
                            "required": ["hackathon_id"],
                        },
                    },
                    {
                        "name": "get_hackathon_details",
                        "description": "Get prize breakdown, tracks, required deliverables, judging criteria, and deadline converted to the caller's timezone.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "hackathon_id": {"type": "STRING", "description": "Hackathon slug or name."},
                                "timezone": {"type": "STRING", "description": "IANA timezone such as Asia/Hebron, America/New_York, UTC."},
                            },
                            "required": ["hackathon_id"],
                        },
                    },
                    {
                        "name": "build_prep_plan",
                        "description": "Generate a concise spoken 3-step build and submission checklist for a hackathon.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "hackathon_id": {"type": "STRING", "description": "Hackathon slug or name."},
                                "days_left": {"type": "INTEGER", "description": "Optional number of days the caller has to build."},
                            },
                            "required": ["hackathon_id"],
                        },
                    },
                    {
                        "name": "send_sms_recap",
                        "description": "Send an SMS recap with the hackathon prize, deadline, and exact URL to the caller's phone number.",
                        "parameters": {
                            "type": "OBJECT",
                            "properties": {
                                "to_number": {"type": "STRING", "description": "Caller E.164 phone number, e.g. +14155550100."},
                                "hackathon_id": {"type": "STRING", "description": "Hackathon slug or name."},
                            },
                            "required": ["to_number", "hackathon_id"],
                        },
                    },
                ]
            }
        ]
