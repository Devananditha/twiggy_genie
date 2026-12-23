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
