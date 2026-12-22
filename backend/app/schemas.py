from __future__ import annotations

import json
from functools import lru_cache
from typing import Literal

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
