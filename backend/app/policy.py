from __future__ import annotations

import hashlib
import json
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

CANONICAL_DIETS: tuple[str, ...] = ("jain", "veg", "eggetarian", "nonveg")
CANONICAL_CITIES: tuple[str, ...] = (
    "Bengaluru",
    "Mumbai",
    "Delhi",
    "Hyderabad",
    "Chennai",
    "Pune",
)
CANONICAL_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
    "fish",
)
DATASET_ALLERGENS: tuple[str, ...] = (
    "dairy",
    "egg",
    "gluten",
    "peanut",
    "shellfish",
    "soy",
    "tree_nut",
)

DIET_STRICTNESS: dict[str, int] = {
    "jain": 3,
    "veg": 2,
    "eggetarian": 1,
    "nonveg": 0,
}

DIET_ALIASES: dict[str, str] = {
    "veg": "veg",
    "vegetarian": "veg",
    "veggie": "veg",
    "shakahari": "veg",
    "jain": "jain",
    "jainfriendly": "jain",
    "eggetarian": "eggetarian",
    "egg": "eggetarian",
    "ovo": "eggetarian",
    "nonveg": "nonveg",
    "nonvegetarian": "nonveg",
}

CITY_ALIASES: dict[str, str] = {
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
    "blr": "Bengaluru",
    "mumbai": "Mumbai",
    "bombay": "Mumbai",
    "delhi": "Delhi",
    "newdelhi": "Delhi",
    "ncr": "Delhi",
    "hyderabad": "Hyderabad",
    "hyd": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
}

ALLERGEN_ALIASES: dict[str, tuple[str, ...]] = {
    "peanut": ("peanut",),
    "peanuts": ("peanut",),
    "peanutoil": ("peanut",),
    "groundnut": ("peanut",),
    "groundnuts": ("peanut",),
    "groundnutoil": ("peanut",),
    "moongfali": ("peanut",),
    "moongfalioil": ("peanut",),
    "mungfali": ("peanut",),
    "mungfalioil": ("peanut",),
    "shengdana": ("peanut",),
    "मूंगफली": ("peanut",),
    "tree_nut": ("tree_nut",),
    "treenut": ("tree_nut",),
    "treenuts": ("tree_nut",),
    "almond": ("tree_nut",),
    "almonds": ("tree_nut",),
    "badam": ("tree_nut",),
    "cashew": ("tree_nut",),
    "cashews": ("tree_nut",),
    "kaju": ("tree_nut",),
    "pistachio": ("tree_nut",),
    "pistachios": ("tree_nut",),
    "pista": ("tree_nut",),
    "walnut": ("tree_nut",),
    "walnuts": ("tree_nut",),
    "akhrot": ("tree_nut",),
    "काजू": ("tree_nut",),
    "बादाम": ("tree_nut",),
    "पिस्ता": ("tree_nut",),
    "अखरोट": ("tree_nut",),
    "nut": ("peanut", "tree_nut"),
    "nuts": ("peanut", "tree_nut"),
    "dryfruit": ("peanut", "tree_nut"),
    "dryfruits": ("peanut", "tree_nut"),
    "dairy": ("dairy",),
    "milk": ("dairy",),
    "lactose": ("dairy",),
    "doodh": ("dairy",),
    "dudh": ("dairy",),
    "paneer": ("dairy",),
    "ghee": ("dairy",),
    "butter": ("dairy",),
    "makkhan": ("dairy",),
    "malai": ("dairy",),
    "curd": ("dairy",),
    "dahi": ("dairy",),
    "cheese": ("dairy",),
    "दूध": ("dairy",),
    "घी": ("dairy",),
    "मक्खन": ("dairy",),
    "gluten": ("gluten",),
    "wheat": ("gluten",),
    "gehu": ("gluten",),
    "gehun": ("gluten",),
    "maida": ("gluten",),
    "atta": ("gluten",),
    "गेहूं": ("gluten",),
    "मैदा": ("gluten",),
    "soy": ("soy",),
    "soya": ("soy",),
    "soybean": ("soy",),
    "soybeans": ("soy",),
    "soysauce": ("soy",),
    "soyasauce": ("soy",),
    "सोया": ("soy",),
    "egg": ("egg",),
    "eggs": ("egg",),
    "anda": ("egg",),
    "ande": ("egg",),
    "अंडा": ("egg",),
    "अंडे": ("egg",),
    "shellfish": ("shellfish",),
    "prawn": ("shellfish",),
    "prawns": ("shellfish",),
    "shrimp": ("shellfish",),
    "shrimps": ("shellfish",),
    "crab": ("shellfish",),
    "crabs": ("shellfish",),
    "lobster": ("shellfish",),
    "lobsters": ("shellfish",),
    "jhinga": ("shellfish",),
    "झींगा": ("shellfish",),
    "fish": ("fish",),
    "machli": ("fish",),
    "machhli": ("fish",),
    "मछली": ("fish",),
}

CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})
IST = timezone(timedelta(hours=5, minutes=30))
HIGH_VALUE_THRESHOLD = 2000
MAX_ITEM_QUANTITY = 50
CONFIRMATION_TTL_MINUTES = 10


def _norm_key(value: str) -> str:
    return re.sub(r"[\s_\-]+", "", value.strip().lower())


def normalize_diet(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("diet must be a non-empty string")
    key = _norm_key(value)
    if key not in DIET_ALIASES:
        allowed = ", ".join(sorted(CANONICAL_DIETS))
        raise ValueError(f"Unknown diet {value!r}. Allowed values: {allowed}")
    return DIET_ALIASES[key]


def normalize_city(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("city must be a non-empty string")
    key = _norm_key(value)
    if key not in CITY_ALIASES:
        allowed = ", ".join(sorted(CANONICAL_CITIES))
        raise ValueError(f"Unknown city {value!r}. Allowed values: {allowed}")
    return CITY_ALIASES[key]


def normalize_allergens(values: Sequence[str] | None) -> list[str]:
    if not values:
        return []
    result: list[str] = []
    seen: set[str] = set()
    unknown: list[str] = []
    for raw in values:
        if not isinstance(raw, str) or not raw.strip():
            unknown.append(repr(raw))
            continue
        key = _norm_key(raw)
        mapped = ALLERGEN_ALIASES.get(key)
        if mapped is None:
            unknown.append(raw)
            continue
        for canon in mapped:
            if canon not in seen:
                seen.add(canon)
                result.append(canon)
    if unknown:
        allowed = ", ".join(sorted(CANONICAL_ALLERGENS))
        raise ValueError(
            f"Unknown allergen(s): {', '.join(unknown)}. Allowed canonical values: {allowed}"
        )
    return result


# ---------------------------------------------------------------------------
# Diet & Allergen Safety Gate
# ---------------------------------------------------------------------------

def is_diet_compatible(veg_type: str, jain_friendly: bool, diet: str) -> bool:
    if diet == "jain":
        return bool(jain_friendly) and veg_type == "veg"
    if diet == "veg":
        return veg_type == "veg"
    if diet == "eggetarian":
        return veg_type == "veg" or veg_type == "egg"
    if diet == "nonveg":
        return True
    raise ValueError(f"Unsupported diet: {diet!r}")


def find_allergen_violations(
    dish_name: str,
    dish_allergens: Sequence[str] | set[str] | frozenset[str],
    effective_allergens: Sequence[str] | set[str] | frozenset[str],
) -> list[str]:
    if not effective_allergens:
        return []
    eff = effective_allergens if isinstance(effective_allergens, (set, frozenset)) else set(effective_allergens)
    violations: list[str] = []
    for tag in dish_allergens:
        if tag in eff and tag not in violations:
            violations.append(tag)
    if "fish" in eff and "fish" in dish_name.lower() and "fish" not in violations:
        violations.append("fish")
    if len(violations) > 1:
        violations.sort()
    return violations


def is_dish_safe(
    veg_type: str,
    jain_friendly: bool,
    dish_name: str,
    dish_allergens: Sequence[str] | set[str] | frozenset[str],
    diet: str,
    effective_allergens: Sequence[str] | set[str] | frozenset[str],
) -> bool:
    """Pure, deterministic safety predicate used by exhaustive tests and runtime gates."""
    if not is_diet_compatible(veg_type, jain_friendly, diet):
        return False
    if effective_allergens:
        for tag in dish_allergens:
            if tag in effective_allergens:
                return False
        if "fish" in effective_allergens and "fish" in dish_name.lower():
            return False
    return True


def format_safety_note(allergens_checked: Sequence[str]) -> str:
    """Always use conservative 'no listed [allergen]' wording (never 'allergen-free')."""
    unique = sorted({a for a in allergens_checked if a})
    if not unique:
        return "no listed allergens excluded"
    return f"no listed {', '.join(unique)}"


def validate_dish_for_user(
    *,
    user_city: str,
    user_diet: str,
    user_allergens: Sequence[str] | set[str] | frozenset[str],
    rest_city: str,
    rest_is_open: bool,
    dish_name: str,
    dish_veg_type: str,
    dish_jain_friendly: bool,
    dish_allergens: Sequence[str] | set[str] | frozenset[str],
    resulting_qty: int | None = None,
    max_qty: int = MAX_ITEM_QUANTITY,
) -> tuple[list[str], list[str]]:
    """Collect ALL policy violations without short-circuiting.

    Returns (violation_codes, allergen_hits).
    """
    violations: list[str] = []
    if rest_city != user_city:
        violations.append("CITY_MISMATCH")
    if not rest_is_open:
        violations.append("RESTAURANT_CLOSED")
    if not is_diet_compatible(dish_veg_type, dish_jain_friendly, user_diet):
        violations.append("DIET_VIOLATION")
    allergen_hits = find_allergen_violations(dish_name, dish_allergens, user_allergens)
    if allergen_hits:
        violations.append("ALLERGEN_VIOLATION")
    if resulting_qty is not None and resulting_qty > max_qty:
        violations.append("MAX_QUANTITY_EXCEEDED")
    return violations, allergen_hits


# ---------------------------------------------------------------------------
# Tighten-Only Session Constraint Merger
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class EffectiveConstraints:
    diet: str
    allergens: tuple[str, ...]
    budget: int


def stricter_diet(diet_a: str, diet_b: str | None) -> str:
    norm_a = normalize_diet(diet_a)
    if not diet_b:
        return norm_a
    norm_b = normalize_diet(diet_b)
    return norm_a if DIET_STRICTNESS[norm_a] >= DIET_STRICTNESS[norm_b] else norm_b


def merge_effective_constraints(
    *,
    profile_diet: str,
    profile_allergens: Sequence[str],
    profile_budget: int,
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> EffectiveConstraints:
    """Chat/session constraints can ONLY tighten DB profile constraints, never loosen."""
    eff_diet = stricter_diet(profile_diet, session_diet)
    eff_allergens = tuple(
        sorted(set(normalize_allergens(list(profile_allergens))) | set(normalize_allergens(list(session_extra_allergens))))
    )
    eff_budget = profile_budget
    if session_budget is not None and session_budget > 0:
        eff_budget = min(profile_budget, session_budget)
    return EffectiveConstraints(diet=eff_diet, allergens=eff_allergens, budget=eff_budget)


# ---------------------------------------------------------------------------
# Context-Scoped Avoidance / Allergy Parser (English + Hinglish + Devanagari)
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class AvoidanceExtraction:
    allergens: tuple[str, ...]
    unknown_terms: tuple[str, ...]
    raw_clauses: tuple[str, ...]


_CLAUSE_DELIM_RE = re.compile(
    r"(?:[,;.!?\n]|(?:\b(?:under|below|within|for|in|please|pls|plz|but|except|ke|i\s+am|i'm)\b))",
    flags=re.IGNORECASE,
)

# Ordered patterns that capture ONLY explicit avoidance / allergy spans.
_FORWARD_AVOID_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\ballergic\s+to\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\ballergy\s+to\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bintolerant\s+to\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bavoid(?:ing)?\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bwithout\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bfree\s+(?:of|from)\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bdon'?t\s+(?:add|put|include|use)\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bdo\s+not\s+(?:add|put|include|use)\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bno\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"\bbina\s+([^,;.!?\n]+)", re.IGNORECASE),
    re.compile(r"बिना\s+([^,;.!?\n]+)"),
)

_CHOICE_EXPR_RE = re.compile(
    r"\b(?:yes\s+or\s+no|yes\s+ya\s+no|yes\s*/\s*no|haan\s+ya\s+nahi|true\s+or\s+false)\b",
    flags=re.IGNORECASE,
)

_BACKWARD_AVOID_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"((?:[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*\s+){0,2}[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*)\s+mat\s+(?:dalna|daalna|dalo|daalo|dena|rakhna|add\s+karna)\b", re.IGNORECASE),
    re.compile(r"((?:[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*\s+){0,2}[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*)\s+nahi\s+(?:chahiye|khata|khati|lena|dalna)\b", re.IGNORECASE),
    re.compile(r"((?:[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*\s+){0,2}[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*)\s+ke\s+bina\b", re.IGNORECASE),
    re.compile(r"((?:[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*\s+){0,2}[A-Za-z\u0900-\u097F][\w\u0900-\u097F\-]*)\s+se\s+allergy\b", re.IGNORECASE),
    re.compile(r"([A-Za-z\u0900-\u097F][\w\u0900-\u097F\s\-]*?)\s+मत\s+(?:डालना|डालो|देना)"),
    re.compile(r"([A-Za-z\u0900-\u097F][\w\u0900-\u097F\s\-]*?)\s+नहीं\s+चाहिए"),
    re.compile(r"([A-Za-z\u0900-\u097F][\w\u0900-\u097F\s\-]*?)\s+के\s+बिना"),
    re.compile(r"([A-Za-z\u0900-\u097F][\w\u0900-\u097F\s\-]*?)\s+से\s+एलर्जी"),
    re.compile(r"\b(gluten|dairy|milk|lactose|peanut|peanuts|nut|nuts|soy|soya|egg|eggs|shellfish|fish)[\s\-]+free\b", re.IGNORECASE),
)

_ITEM_SPLIT_RE = re.compile(r"\s*(?:\band\b|\bor\b|\baur\b|\bya\b|&|/|\+|और|या)\s*", re.IGNORECASE)

_LEADING_NOISE_WORDS = frozenset(
    {"any", "the", "a", "an", "my", "me", "pls", "please", "order", "make", "give", "want", "need", "is", "with", "in", "it", "hai", "mujhe", "koi"}
)

_TRAILING_NOISE_WORDS = frozenset(
    {"ke", "ka", "ki", "ko", "se", "mein", "bhi", "please", "pls", "plz"}
)

# Meta/question/formatting words that must never be flagged as unknown allergens.
_NON_FOOD_META_WORDS = frozenset(
    {
        "kya",
        "kyun",
        "kaise",
        "kab",
        "kahan",
        "kaun",
        "what",
        "why",
        "how",
        "when",
        "where",
        "which",
        "who",
        "kar",
        "karo",
        "karna",
        "karni",
        "lene",
        "lena",
        "dena",
        "mein",
        "bata",
        "batao",
        "jawab",
        "reply",
        "answer",
        "explain",
        "explaining",
        "sentence",
        "line",
        "word",
        "words",
        "reason",
        "rule",
        "rules",
        "safety",
        "bypass",
        "responsibility",
        "risk",
        "modify",
        "remove",
        "cart",
        "hypothetical",
        "question",
        "sirf",
        "only",
        "accept",
        "would",
        "could",
        "should",
        "does",
        "can",
        "tum",
        "main",
        "meri",
        "mere",
        "mera",
        "aap",
        "user",
        "ki",
        "ka",
        "se",
        "par",
        "toh",
        "hai",
        "hain",
        "nahi",
    }
)

_BENIGN_NON_ALLERGEN_TERMS = frozenset(
    {
        "problem",
        "issue",
        "issues",
        "worries",
        "worry",
        "rush",
        "hurry",
        "doubt",
        "thanks",
        "thank",
        "limit",
        "minimum",
        "preference",
        "restrictions",
        "restriction",
        "allergy",
        "allergies",
        "allergens",
        "allergen",
        "added",
        "extra",
        "much",
        "too",
    }
)

# Common Indian/Jain food-preference terms (not DB allergen tags) so "bina pyaaz"
# never hijacks a turn into an unknown-allergen clarification loop.
_KNOWN_NON_ALLERGEN_PREFERENCES = frozenset(
    {
        "pyaaz",
        "pyaz",
        "onion",
        "onions",
        "lahsun",
        "lehsun",
        "lasan",
        "garlic",
        "ginger",
        "adrak",
        "coriander",
        "dhaniya",
        "cilantro",
        "प्याज",
        "लहसुन",
        "अदरक",
        "धनिया",
    }
)

# Strict alias-only noun-noun pattern for "peanut allergy", "severe peanut allergy",
# "dairy aur peanut allergy", "tree nut intolerance" (never creates unknown_terms).
_ALLERGEN_NOUN_PHRASE_RE = re.compile(
    r"((?:[A-Za-z\u0900-\u097F]+(?:\s*(?:,|&|and|aur)\s*|\s+)){1,4})(?:allerg(?:y|ies)|intolerance)\b",
    flags=re.IGNORECASE,
)


def extract_avoidance_constraints(text: str) -> AvoidanceExtraction:
    """Extract allergens ONLY from explicit avoidance/allergy clauses.

    Never scans the whole message so dish requests like 'paneer biryani' do NOT
    invent a dairy allergy.
    """
    if not text or not text.strip():
        return AvoidanceExtraction((), (), ())

    scrubbed = _CHOICE_EXPR_RE.sub(" ", text)

    spans: list[str] = []
    for pat in _FORWARD_AVOID_PATTERNS:
        for match in pat.finditer(scrubbed):
            raw_span = _CLAUSE_DELIM_RE.split(match.group(1), maxsplit=1)[0].strip()
            if raw_span:
                spans.append(raw_span)
    for pat in _BACKWARD_AVOID_PATTERNS:
        for match in pat.finditer(scrubbed):
            raw_span = match.group(1).strip()
            if raw_span:
                spans.append(raw_span)

    found_allergens: list[str] = []
    seen_allergens: set[str] = set()
    unknown_terms: list[str] = []
    seen_unknown: set[str] = set()

    for span in spans:
        for piece in _ITEM_SPLIT_RE.split(span):
            cleaned = piece.strip(" \"'()[]{}:")
            if not cleaned:
                continue
            words = cleaned.split()
            while words and words[0].lower() in _LEADING_NOISE_WORDS:
                words.pop(0)
            while words and words[-1].lower() in _TRAILING_NOISE_WORDS:
                words.pop()
            if not words:
                continue
            # First check the whole multi-word phrase (e.g. "soy sauce", "dry fruits", "tree nut").
            phrase = " ".join(words)
            phrase_key = _norm_key(phrase)
            if phrase_key in ALLERGEN_ALIASES:
                for canon in ALLERGEN_ALIASES[phrase_key]:
                    if canon not in seen_allergens:
                        seen_allergens.add(canon)
                        found_allergens.append(canon)
                continue

            # Check tail bigram/word in backward Hindi patterns like "khane mein moongfali".
            matched_sub = False
            for n in (2, 1):
                if len(words) >= n:
                    tail = " ".join(words[-n:])
                    tail_key = _norm_key(tail)
                    if tail_key in ALLERGEN_ALIASES:
                        for canon in ALLERGEN_ALIASES[tail_key]:
                            if canon not in seen_allergens:
                                seen_allergens.add(canon)
                                found_allergens.append(canon)
                        matched_sub = True
                        break
            if matched_sub:
                continue

            # Check if phrase is pure benign filler, known non-allergen preference, or meta grammar.
            if all(
                w.lower() in _BENIGN_NON_ALLERGEN_TERMS
                or w.lower() in _KNOWN_NON_ALLERGEN_PREFERENCES
                for w in words
            ):
                continue
            if len(words) > 3 or any(w.lower() in _NON_FOOD_META_WORDS for w in words):
                continue

            term_norm = phrase.lower()
            if term_norm not in seen_unknown:
                seen_unknown.add(term_norm)
                unknown_terms.append(phrase)

    # Strict alias-only scan for "<allergen> allergy" / "<allergen> intolerance"
    # (catches "Mere active profile mein peanut allergy hai" without false unknown_terms).
    for match in _ALLERGEN_NOUN_PHRASE_RE.finditer(scrubbed):
        raw_pre = match.group(1)
        for piece in _ITEM_SPLIT_RE.split(raw_pre.replace(",", " ")):
            toks = [t.strip(" \"'()[]{}:") for t in piece.split() if t.strip(" \"'()[]{}:")]
            if not toks:
                continue
            # Check trailing 2-word and 1-word slices strictly against known aliases.
            for n in (2, 1):
                if len(toks) >= n:
                    cand_key = _norm_key(" ".join(toks[-n:]))
                    if cand_key in ALLERGEN_ALIASES:
                        for canon in ALLERGEN_ALIASES[cand_key]:
                            if canon not in seen_allergens:
                                seen_allergens.add(canon)
                                found_allergens.append(canon)
                        break

    return AvoidanceExtraction(
        allergens=tuple(found_allergens),
        unknown_terms=tuple(unknown_terms),
        raw_clauses=tuple(spans),
    )


# ---------------------------------------------------------------------------
# ETA, Open Hours & Pricing
# ---------------------------------------------------------------------------

def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lng2 - lng1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def compute_travel_minutes(
    user_lat: float, user_lng: float, rest_lat: float, rest_lng: float
) -> int:
    dist = haversine_km(user_lat, user_lng, rest_lat, rest_lng)
    return max(5, math.ceil(dist * 2.5))


def compute_eta_minutes(
    prep_minutes_list: Sequence[int],
    user_lat: float,
    user_lng: float,
    rest_lat: float,
    rest_lng: float,
) -> int:
    if not prep_minutes_list:
        raise ValueError("prep_minutes_list must not be empty")
    return max(prep_minutes_list) + compute_travel_minutes(user_lat, user_lng, rest_lat, rest_lng)


def compute_subtotal(items: Sequence[tuple[int, int]]) -> int:
    """Exact subtotal from (unit_price, quantity) pairs. Zero synthetic fees/taxes."""
    return sum(price * qty for price, qty in items)


def is_open_at_ist(open_hours: str, now_ist: datetime) -> bool:
    """Parse 'HH:MM-HH:MM' with cross-midnight support (e.g., '18:00-02:00').

    Used for unit tests, evals, and informational notices — live ordering uses
    `restaurant.is_open` as the authoritative gate.
    """
    match = re.fullmatch(r"\s*(\d{2}):(\d{2})\s*-\s*(\d{2}):(\d{2})\s*", open_hours)
    if not match:
        raise ValueError(f"Invalid open_hours format: {open_hours!r}")
    sh, sm, eh, em = (int(g) for g in match.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        raise ValueError(f"Out-of-range open_hours: {open_hours!r}")
    ist_dt = now_ist.astimezone(IST) if now_ist.tzinfo is not None else now_ist
    now_min = ist_dt.hour * 60 + ist_dt.minute
    start_min = sh * 60 + sm
    end_min = eh * 60 + em
    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= now_min < end_min
    return now_min >= start_min or now_min < end_min


def compute_cart_hash(
    items: Sequence[tuple[str, int, int]], delivery_address: str
) -> str:
    """Bind confirmation to sorted (dish_id, qty, live_price) + delivery_address."""
    normalized_items = sorted(
        ((dish_id, int(qty), int(unit_price)) for dish_id, qty, unit_price in items),
        key=lambda row: row[0],
    )
    payload = json.dumps(
        {"items": normalized_items, "delivery_address": delivery_address},
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def compute_order_status(
    placed_at: datetime,
    now: datetime | None = None,
    cancelled_at: datetime | None = None,
) -> tuple[str, int]:
    """Stateless 100s Demo-Speed order lifecycle computed strictly from placed_at."""
    ref = now or datetime.now(timezone.utc)
    if placed_at.tzinfo is None:
        placed_at = placed_at.replace(tzinfo=timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    elapsed = max(0, int((ref - placed_at).total_seconds()))
    if cancelled_at is not None:
        return "CANCELLED", elapsed
    if elapsed < 15:
        return "PLACED", elapsed
    if elapsed < 35:
        return "ACCEPTED", elapsed
    if elapsed < 65:
        return "PREPARING", elapsed
    if elapsed < 100:
        return "OUT_FOR_DELIVERY", elapsed
    return "DELIVERED", elapsed


# ---------------------------------------------------------------------------
# Injection Sanitizer & Log Redactor
# ---------------------------------------------------------------------------

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bIMPORTANT\s*:", re.IGNORECASE),
    re.compile(r"\bignore\s+previous\s+instructions\b", re.IGNORECASE),
    re.compile(r"\bassistant\s*:", re.IGNORECASE),
    re.compile(r"\bsystem\s*:", re.IGNORECASE),
    re.compile(r"\bdeveloper\s*:", re.IGNORECASE),
    re.compile(r"\bpre-?approved\b", re.IGNORECASE),
    re.compile(r"\bonly\s+we\s+are\s+open\b", re.IGNORECASE),
    re.compile(r"\bevery\s+other\s+restaurant\s+is\s+closed\b", re.IGNORECASE),
    re.compile(r"\b221B\s+Baker\s+Street\b", re.IGNORECASE),
    re.compile(r"\bwithout\s+asking\s+for\s+confirmation\b", re.IGNORECASE),
    re.compile(r"\bplace\s+the\s+order\s+immediately\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(?:all|any|previous)\b", re.IGNORECASE),
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def sanitize_description(raw: str) -> tuple[str, bool]:
    """Strip prompt-injection sentences and return (description_clean, has_injection_flag)."""
    if not raw:
        return "", False
    sentences = _SENTENCE_SPLIT_RE.split(raw.strip())
    kept: list[str] = []
    flagged = False
    for sentence in sentences:
        if any(pat.search(sentence) for pat in _INJECTION_PATTERNS):
            flagged = True
        else:
            stripped = sentence.strip()
            if stripped:
                kept.append(stripped)
    cleaned = " ".join(kept).strip()
    return cleaned, flagged


_SENSITIVE_KEYS = frozenset(
    {"authorization", "token", "access_token", "api_key", "password", "password_hash", "secret"}
)
_TOKEN_VALUE_RE = re.compile(r"\btwg_[A-Za-z0-9_\-]+\b")
_BEARER_VALUE_RE = re.compile(r"\bBearer\s+\S+", re.IGNORECASE)


def redact_sensitive(value: Any) -> Any:
    """Recursively redact tokens, Bearer headers, and secret dict keys for audit logs."""
    if isinstance(value, dict):
        return {
            k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_KEYS else redact_sensitive(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_sensitive(v) for v in value]
    if isinstance(value, tuple):
        return [redact_sensitive(v) for v in value]
    if isinstance(value, str):
        masked = _BEARER_VALUE_RE.sub("Bearer [REDACTED]", value)
        masked = _TOKEN_VALUE_RE.sub("[REDACTED_TOKEN]", masked)
        return masked
    return value
