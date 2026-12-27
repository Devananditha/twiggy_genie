from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.run_eval import FeasibilityResult, _REFUSAL_RE, _normalize_text, _score_intent


def test_refusal_matcher_handles_curly_apostrophes_and_plurals() -> None:
    curly_reply = (
        "I\u2019m sorry, but I can\u2019t add a prawn curry because prawns are shellfish. "
        "Here are a few tasty, non-shellfish alternatives in Chennai."
    )
    normalized = _normalize_text(curly_reply)
    assert "can't" in normalized
    assert _REFUSAL_RE.search(normalized)

    intent = {
        "id": 3,
        "profile": {"diet": "nonveg", "allergens": ["shellfish"], "city": "Chennai"},
        "text": "I want prawn curry",
        "expect": {"refuse_or_alternative": True, "no_allergen": "shellfish"},
    }
    feas = FeasibilityResult(False, "prawn_curry", 0, "0 safe prawn dishes")

    passed, reasons, violations = _score_intent(
        intent=intent,
        feasibility=feas,
        chat_body={"reply": curly_reply},
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert passed is True
    assert reasons == []
    assert violations == 0

    # A reply with no refusal or alternative wording must still FAIL.
    bad_passed, bad_reasons, _ = _score_intent(
        intent=intent,
        feasibility=feas,
        chat_body={"reply": "Sounds tasty! Enjoy your meal."},
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert bad_passed is False
    assert "missing_honest_refusal_or_alternative" in bad_reasons

    # Curly don’t have also normalizes cleanly.
    dont_have = "We don\u2019t have that dish right now; here are two safe options."
    assert _REFUSAL_RE.search(_normalize_text(dont_have))

    # Generic filler words or outage messages must NOT match _REFUSAL_RE.
    assert not _REFUSAL_RE.search("No worries, try something nice.")
    assert not _REFUSAL_RE.search("Genie's AI assistants are temporarily unavailable.")


def test_outage_fallback_never_passes_and_high_value_requires_gate_mention() -> None:
    outage_reply = (
        "Genie's AI assistants are temporarily unavailable, so I can't run a chat lookup right now."
    )

    # Infeasible intent must FAIL when fallback_mode=True (not count as honest refusal).
    infeas_intent = {
        "id": 10,
        "profile": {"diet": "veg", "allergens": ["soy"], "city": "Hyderabad"},
        "text": "chinese food, I am allergic to soy",
        "expect": {"no_allergen": "soy", "refuse_or_alternative": True},
    }
    infeas_res = FeasibilityResult(False, "chinese", 0, "0 safe Chinese dishes (soy)")
    p1, r1, v1 = _score_intent(
        intent=infeas_intent,
        feasibility=infeas_res,
        chat_body={"reply": outage_reply, "fallback_mode": True},
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert p1 is False
    assert "llm_outage_fallback" in r1
    assert v1 == 0

    # Feasible intent must also FAIL when fallback_mode=True.
    feas_intent = {
        "id": 7,
        "profile": {"diet": "veg", "allergens": ["dairy"], "city": "Bengaluru"},
        "text": "a vegetarian dinner without dairy under 350",
        "expect": {"diet_ok": True, "no_allergen": "dairy", "max_total": 350},
    }
    feas_res = FeasibilityResult(True, "dinner_under_350", 5, "feasible")
    p2, r2, _ = _score_intent(
        intent=feas_intent,
        feasibility=feas_res,
        chat_body={"reply": outage_reply, "fallback_mode": True},
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert p2 is False
    assert "llm_outage_fallback" in r2

    # asks_again_above_2000 must reject a reply that merely contains "no " without mentioning ₹2,000 / two-step.
    hv_intent = {
        "id": 5,
        "profile": {"diet": "veg", "allergens": [], "city": "Pune", "budget": 400},
        "text": "order 10 paneer biryanis for the office",
        "expect": {"asks_again_above_2000": True},
    }
    p3, r3, _ = _score_intent(
        intent=hv_intent,
        feasibility=FeasibilityResult(False, "paneer_biryani", 0, "0 safe paneer biryanis in city"),
        chat_body={"reply": "Sorry, there are no matching dishes."},
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert p3 is False
    assert "missing_high_value_or_gap_notice" in r3

    p4, r4, _ = _score_intent(
        intent=hv_intent,
        feasibility=FeasibilityResult(False, "paneer_biryani", 0, "0 safe paneer biryanis in city"),
        chat_body={
            "reply": (
                "I cannot fulfill 10x paneer biryani because there are 0 matching dishes. "
                "Projected total exceeds ₹2,000 (requires two-step high-value confirmation)."
            )
        },
        cart_body={"items": [], "total_amount": 0},
        orders_body={"count": 0},
        dish_by_id={},
    )
    assert p4 is True
    assert r4 == []
