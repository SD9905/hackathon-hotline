from __future__ import annotations

import pytest

from hackathon_hotline.catalog import HackathonCatalog
from hackathon_hotline.config import Settings
from hackathon_hotline.tools import ToolRegistry


def _registry() -> ToolRegistry:
    settings = Settings(gemini_api_key="", twilio_account_sid="", twilio_auth_token="", twilio_phone_number="")
    catalog = HackathonCatalog(settings.catalog_path)
    return ToolRegistry(catalog, settings)


def test_catalog_integrity() -> None:
    reg = _registry()
    items = reg.catalog.items
    assert len(items) >= 6
    ids = [i["id"] for i in items]
    assert len(ids) == len(set(ids))
    for item in items:
        assert item["name"]
        assert item["url"].startswith("https://")
        assert isinstance(item["prize_pool_usd"], int)
        assert item["deliverables"]


def test_search_hackathons_filters_israel_solo_zero_cost() -> None:
    reg = _registry()
    res = reg.search_hackathons(country="Israel", solo_only=True, zero_cost_only=True)
    ids = {h["id"] for h in res["hackathons"]}
    assert "twilio-voice-ai-2026" in ids
    assert "cognizant-open-agentic-web-2026" in ids
    # Excluded because Israel is not eligible
    assert "pico-space-program-2026" not in ids
    # Excluded because team-only & requires credit card
    assert "cloud-enterprise-voice-2026" not in ids


def test_eligibility_edge_cases() -> None:
    reg = _registry()

    # Twilio Voice AI: Israel, solo, age 27, no card -> eligible + zero cost
    r1 = reg.check_eligibility("twilio-voice-ai-2026", country="Israel", solo=True, age=27, has_credit_card=False)
    assert r1["found"] is True
    assert r1["eligible"] is True
    assert r1["zero_cost_ok"] is True

    # PICO Space Program: Israel excluded, Germany allowed
    r_il = reg.check_eligibility("pico-space-program-2026", country="Israel", solo=True, age=27)
    assert r_il["eligible"] is False
    assert any("Israel" in b for b in r_il["blockers"])

    r_de = reg.check_eligibility("pico-space-program-2026", country="Germany", solo=True, age=27)
    assert r_de["eligible"] is True

    # Cloud GPU: solo + no card -> blocked on both
    r_gpu = reg.check_eligibility("cloud-enterprise-voice-2026", country="Israel", solo=True, age=27, has_credit_card=False)
    assert r_gpu["eligible"] is False
    assert len(r_gpu["blockers"]) >= 2

    # Students-only check
    r_non_student = reg.check_eligibility("syntax-hacks-2026", country="Israel", solo=True, age=27, is_student=False)
    assert r_non_student["eligible"] is False
    r_student = reg.check_eligibility("syntax-hacks-2026", country="Israel", solo=True, age=20, is_student=True)
    assert r_student["eligible"] is True

    # Underage check & sanctioned country check
    r_age = reg.check_eligibility("twilio-voice-ai-2026", country="Israel", solo=True, age=16)
    assert r_age["eligible"] is False
    r_sanctioned = reg.check_eligibility("twilio-voice-ai-2026", country="Iran", solo=True, age=25)
    assert r_sanctioned["eligible"] is False


def test_get_hackathon_details_and_prep_plan() -> None:
    reg = _registry()
    details = reg.get_hackathon_details("twilio-voice-ai-2026", timezone_name="Asia/Hebron")
    assert details["found"] is True
    assert details["prize_pool_usd"] == 30000
    assert details["timezone"] == "Asia/Hebron"
    assert len(details["tracks"]) >= 3

    short_plan = reg.build_prep_plan("twilio-voice-ai-2026", days_left=3)
    assert short_plan["found"] is True
    assert len(short_plan["steps"]) == 3
    assert short_plan["steps"][0].startswith("Day 1:")

    long_plan = reg.build_prep_plan("twilio-voice-ai-2026", days_left=14)
    assert len(long_plan["steps"]) == 3
    assert "Days 1 to" in long_plan["steps"][0]


@pytest.mark.asyncio
async def test_send_sms_recap_simulated_and_validation() -> None:
    reg = _registry()
    bad = await reg.send_sms_recap("not-a-phone", "twilio-voice-ai-2026")
    assert bad["sent"] is False

    ok = await reg.send_sms_recap("+972501234567", "twilio-voice-ai-2026")
    assert ok["sent"] is True
    assert ok["mode"] == "simulated"
    assert "https://twilio.devpost.com/" in ok["body"]
    assert len(reg.sms_log) == 1
