#!/usr/bin/env python3
"""Refresh data/hackathons.json with fresh open online hackathons from Devpost's public API."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

CATALOG_PATH = Path(__file__).resolve().parents[1] / "data" / "hackathons.json"
DEVPOST_API = "https://devpost.com/api/hackathons?status[]=open&challenge_type[]=online&order_by=prize-amount"


def parse_prize(raw: str) -> int:
    digits = re.sub(r"[^0-9]", "", raw or "")
    return int(digits) if digits else 0


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def main() -> int:
    existing: list[dict[str, Any]] = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    by_url = {item["url"].rstrip("/"): item for item in existing}

    resp = httpx.get(DEVPOST_API, timeout=20.0, follow_redirects=True)
    resp.raise_for_status()
    payload = resp.json()

    added = 0
    for h in payload.get("hackathons", [])[:15]:
        url = (h.get("url") or "").rstrip("/")
        if not url or url in by_url:
            continue
        title = h.get("title") or "Untitled Hackathon"
        prize = parse_prize(str(h.get("prize_amount", "")))
        entry = {
            "id": slugify(title),
            "name": title,
            "platform": "Devpost",
            "url": url,
            "prize_pool_usd": prize,
            "prize_currency": "USD (verify official rules)",
            "top_prize_usd": 0,
            "deadline_utc": h.get("submission_period_dates", "See Devpost page"),
            "solo_allowed": True,
            "min_age": 18,
            "students_only": False,
            "zero_cost_possible": True,
            "requires_credit_card": False,
            "cost_notes": "Pulled from Devpost public API; verify official rules before submitting.",
            "eligible_regions": "Verify official rules",
            "excluded_countries": ["Cuba", "Iran", "North Korea", "Syria"],
            "topics": [t.get("name", "").lower() for t in h.get("themes", []) if isinstance(t, dict)],
            "tracks": ["See Devpost page"],
            "deliverables": ["See Devpost rules"],
            "judging_criteria": ["See Devpost rules"],
            "verified_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        }
        existing.append(entry)
        by_url[url] = entry
        added += 1

    CATALOG_PATH.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    print(f"Catalog updated: {len(existing)} total hackathons ({added} newly added).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
