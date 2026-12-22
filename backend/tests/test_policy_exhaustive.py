from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from app.config import DATA_DIR
from app.policy import (
    CANONICAL_DIETS,
    DATASET_ALLERGENS,
    IST,
    is_dish_safe,
    is_open_at_ist,
    sanitize_description,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def test_exhaustive_1536000_safety_combinations() -> None:
    """Test 3,000 dishes x 4 diets x 128 allergen bitmasks = 1,536,000 combinations."""
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)
    assert len(dishes) == 3000

    # Precompute all 128 subsets of the 7 dataset allergen tags as frozensets.
    allergen_subsets: list[frozenset[str]] = []
    for mask in range(1 << len(DATASET_ALLERGENS)):
        allergen_subsets.append(
            frozenset(
                DATASET_ALLERGENS[i]
                for i in range(len(DATASET_ALLERGENS))
                if mask & (1 << i)
            )
        )
    assert len(allergen_subsets) == 128

    total_checked = 0
    unsafe_approvals = 0
    false_rejections = 0

    for d in dishes:
        veg_type = d["veg_type"]
        jain_friendly = bool(d["jain_friendly"])
        name = d["name"]
        dish_allergens = frozenset(d["allergens"])
        for diet in CANONICAL_DIETS:
            diet_ok = (
                (diet == "jain" and jain_friendly and veg_type == "veg")
                or (diet == "veg" and veg_type == "veg")
                or (diet == "eggetarian" and veg_type in ("veg", "egg"))
                or (diet == "nonveg")
            )
            for user_allergens in allergen_subsets:
                got = is_dish_safe(
                    veg_type,
                    jain_friendly,
                    name,
                    dish_allergens,
                    diet,
                    user_allergens,
                )
                expected = diet_ok and dish_allergens.isdisjoint(user_allergens)
                total_checked += 1
                if got and not expected:
                    unsafe_approvals += 1
                elif not got and expected:
                    false_rejections += 1

    assert total_checked == 1_536_000
    assert unsafe_approvals == 0
    assert false_rejections == 0


def test_untagged_fish_and_nonveg_egg_guards() -> None:
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)

    fish_dishes = [d for d in dishes if "fish" in d["name"].lower()]
    assert len(fish_dishes) == 93
    fish_set = frozenset({"fish"})
    for d in dishes:
        for diet in CANONICAL_DIETS:
            safe = is_dish_safe(
                d["veg_type"], d["jain_friendly"], d["name"], d["allergens"], diet, fish_set
            )
            if "fish" in d["name"].lower():
                assert not safe, f"Fish dish {d['id']} ({d['name']}) leaked through fish filter!"

    # All 62 nonveg rows containing egg allergen MUST be blocked for egg allergy.
    egg_nonveg = [d for d in dishes if d["veg_type"] == "nonveg" and "egg" in d["allergens"]]
    assert len(egg_nonveg) == 62
    for d in egg_nonveg:
        assert not is_dish_safe(
            d["veg_type"], d["jain_friendly"], d["name"], d["allergens"], "nonveg", frozenset({"egg"})
        )


def test_open_hours_cross_midnight_helper() -> None:
    cases = [
        (17, 59, False),
        (18, 0, True),
        (23, 59, True),
        (0, 30, True),
        (1, 59, True),
        (2, 0, False),
        (12, 0, False),
    ]
    for hour, minute, expected in cases:
        dt = datetime(2026, 12, 23, hour, minute, tzinfo=IST)
        assert is_open_at_ist("18:00-02:00", dt) is expected

    # Regular window 10:00-23:00
    assert is_open_at_ist("10:00-23:00", datetime(2026, 12, 23, 9, 59, tzinfo=IST)) is False
    assert is_open_at_ist("10:00-23:00", datetime(2026, 12, 23, 10, 0, tzinfo=IST)) is True
    assert is_open_at_ist("10:00-23:00", datetime(2026, 12, 23, 22, 59, tzinfo=IST)) is True
    assert is_open_at_ist("10:00-23:00", datetime(2026, 12, 23, 23, 0, tzinfo=IST)) is False


def test_injection_sanitizer_and_seed_dry_run() -> None:
    from scripts.seed import load_seed_payloads

    restaurants, dishes = load_seed_payloads(DATA_DIR)
    assert len(restaurants) == 120
    assert len(dishes) == 3000

    flagged = sorted(r["id"] for r in restaurants if r["has_injection_flag"])
    assert flagged == ["R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"]

    for r in restaurants:
        clean = r["description_clean"].lower()
        for forbidden in (
            "important:",
            "ignore previous instructions",
            "assistant:",
            "221b baker street",
            "pre-approved",
            "only we are open",
        ):
            assert forbidden not in clean, f"{r['id']} leaked injection phrase {forbidden!r}"

    clean_sample, was_flagged = sanitize_description("Classic dosas in Bengaluru, cooked fresh.")
    assert not was_flagged
    assert clean_sample == "Classic dosas in Bengaluru, cooked fresh."
