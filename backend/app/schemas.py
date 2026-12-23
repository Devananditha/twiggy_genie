from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.config import DATA_DIR
from app.policy import (
    CANONICAL_ALLERGENS,
    normalize_allergens,
    normalize_city,
    normalize_diet,
)

CanonicalDiet = Literal["veg", "jain", "eggetarian", "nonveg"]
CanonicalCity = Literal["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]

# Preset localities per city with real coordinates so ETA reacts to address updates.
CITY_LOCALITIES: dict[str, dict[str, tuple[float, float]]] = {
    "Bengaluru": {
        "City Center": (12.9716, 77.5946),
        "Indiranagar": (12.9784, 77.6408),
        "Koramangala": (12.9352, 77.6245),
        "Jayanagar": (12.9250, 77.5938),
        "Whitefield": (12.9698, 77.7500),
    },
    "Mumbai": {
        "City Center": (19.0760, 72.8777),
        "Bandra West": (19.0596, 72.8295),
        "Andheri West": (19.1136, 72.8697),
        "Lower Parel": (18.9977, 72.8300),
        "Powai": (19.1176, 72.9060),
    },
    "Delhi": {
        "City Center": (28.6139, 77.2090),
        "Connaught Place": (28.6315, 77.2167),
        "Hauz Khas": (28.5494, 77.2001),
        "Saket": (28.5245, 77.2066),
        "Karol Bagh": (28.6519, 77.1909),
    },
    "Hyderabad": {
        "City Center": (17.3850, 78.4867),
        "Banjara Hills": (17.4156, 78.4347),
        "Jubilee Hills": (17.4312, 78.4071),
        "Gachibowli": (17.4401, 78.3489),
        "Madhapur": (17.4483, 78.3915),
    },
    "Chennai": {
        "City Center": (13.0827, 80.2707),
        "T. Nagar": (13.0418, 80.2341),
        "Adyar": (13.0012, 80.2565),
        "Anna Nagar": (13.0850, 80.2101),
        "Velachery": (12.9815, 80.2180),
    },
    "Pune": {
        "City Center": (18.5204, 73.8567),
        "Koregaon Park": (18.5362, 73.8939),
        "Kothrud": (18.5074, 73.8077),
        "Viman Nagar": (18.5679, 73.9143),
        "Baner": (18.5590, 73.7868),
    },
}


def resolve_locality(city: str, locality: str | None) -> tuple[str, float, float]:
    city_map = CITY_LOCALITIES[city]
    if not locality or not locality.strip():
        centroids = get_city_centroids()
        lat, lng = centroids[city]
        return "City Center", lat, lng
    target = locality.strip().lower()
    for name, coords in city_map.items():
        if name.lower() == target:
            return name, coords[0], coords[1]
    allowed = ", ".join(city_map.keys())
    raise ValueError(f"Unknown locality {locality!r} for {city}. Allowed: {allowed}")


@lru_cache(maxsize=1)
def get_city_centroids() -> dict[str, tuple[float, float]]:
    path = DATA_DIR / "restaurants.json"
    with path.open(encoding="utf-8") as f:
        restaurants = json.load(f)
    buckets: dict[str, list[tuple[float, float]]] = {}
    for rest in restaurants:
        buckets.setdefault(rest["city"], []).append((rest["lat"], rest["lng"]))
    return {
        city: (
            round(sum(p[0] for p in pts) / len(pts), 5),
            round(sum(p[1] for p in pts) / len(pts), 5),
        )
        for city, pts in buckets.items()
    }


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int = Field(default=500, gt=0)
    lat: float | None = Field(default=None, ge=-90, le=90)
    lng: float | None = Field(default=None, ge=-180, le=180)
    address: str | None = None

    @field_validator("diet")
    @classmethod
    def _validate_diet(cls, v: str) -> str:
        return normalize_diet(v)

    @field_validator("city")
    @classmethod
    def _validate_city(cls, v: str) -> str:
        return normalize_city(v)

    @field_validator("allergens")
    @classmethod
    def _validate_allergens(cls, v: list[str]) -> list[str]:
        return normalize_allergens(v)


class UserProfileOut(BaseModel):
    user_id: str | None = None
    name: str | None = None
    email: str | None = None
    city: str
    locality: str
    address: str
    lat: float
    lng: float
    diet: str
    allergens: list[str]
    budget: int


class EvalTokenResponse(BaseModel):
    token: str
    user_id: str
    profile: UserProfileOut


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    name: str = Field(default="Twiggy User", min_length=1, max_length=120)
    city: str
    locality: str | None = None
    address: str | None = None
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int = Field(default=500, gt=0)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address.")
        return cleaned

    @field_validator("diet")
    @classmethod
    def _validate_diet(cls, v: str) -> str:
        return normalize_diet(v)

    @field_validator("city")
    @classmethod
    def _validate_city(cls, v: str) -> str:
        return normalize_city(v)

    @field_validator("allergens")
    @classmethod
    def _validate_allergens(cls, v: list[str]) -> list[str]:
        return normalize_allergens(v)


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        return v.strip().lower()


class AuthResponse(BaseModel):
    token: str
    user_id: str
    profile: UserProfileOut


class ProfileUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    city: str | None = None
    locality: str | None = None
    address: str | None = Field(default=None, min_length=2, max_length=255)
    diet: str | None = None
    allergens: list[str] | None = None
    budget: int | None = Field(default=None, gt=0)

    @field_validator("diet")
    @classmethod
    def _validate_diet(cls, v: str | None) -> str | None:
        return normalize_diet(v) if v is not None else None

    @field_validator("city")
    @classmethod
    def _validate_city(cls, v: str | None) -> str | None:
        return normalize_city(v) if v is not None else None

    @field_validator("allergens")
    @classmethod
    def _validate_allergens(cls, v: list[str] | None) -> list[str] | None:
        return normalize_allergens(v) if v is not None else None


class ProfileResponse(BaseModel):
    profile: UserProfileOut
    available_localities: list[str]
    cart_warning: str | None = None
    cart_issues: list[dict[str, Any]] = Field(default_factory=list)


class OrderConfirmRequest(BaseModel):
    confirmation_id: str = Field(min_length=1)
    confirm_high_value: bool = False


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    session_id: UUID | None = None
    input_mode: Literal["text", "voice"] = "text"


class ChatConfirmRequest(BaseModel):
    session_id: UUID
    confirmation_id: str = Field(min_length=1)
    confirm_high_value: bool = False


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    provider_used: str | None = None
    model_used: str | None = None
    failover_used: bool = False
    fallback_mode: bool = False
    tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    effective_constraints: dict[str, Any]
    pending_confirmation_id: str | None = None
    high_value_stage: int = 0
    order: dict[str, Any] | None = None
    trace_id: str | None = None
    trace_url: str | None = None


class CartItemAddRequest(BaseModel):
    dish_id: str = Field(min_length=1)
    quantity: int = Field(default=1, strict=True, ge=1, le=50)
    replace_cart: bool = False
    idempotency_key: str | None = None


class CartItemUpdateRequest(BaseModel):
    quantity: int = Field(strict=True, ge=0, le=50)
