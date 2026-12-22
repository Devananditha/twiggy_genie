from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import ApiToken, User


@dataclass(frozen=True, slots=True)
class AuthenticatedUser:
    id: UUID
    name: str
    city: str
    locality: str
    address: str
    lat: float
    lng: float
    diet: str
    allergens: tuple[str, ...]
    default_budget: int
    is_eval_user: bool


def generate_token(prefix: str | None = None) -> str:
    pfx = prefix if prefix is not None else get_settings().token_prefix
    return f"{pfx}{secrets.token_urlsafe(32)}"


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def token_expiry(days: int | None = None) -> datetime:
    ttl = days if days is not None else get_settings().token_ttl_days
    return datetime.now(timezone.utc) + timedelta(days=ttl)


def extract_bearer_token(authorization_header: str | None) -> str | None:
    if not authorization_header:
        return None
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def user_to_principal(user: User) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=user.id,
        name=user.name,
        city=user.city,
        locality=user.locality,
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        diet=user.diet,
        allergens=tuple(user.allergens or ()),
        default_budget=user.default_budget,
        is_eval_user=user.is_eval_user,
    )


async def resolve_user_from_token(
    session: AsyncSession, raw_token: str
) -> AuthenticatedUser | None:
    if not raw_token:
        return None
    digest = hash_token(raw_token)
    now = datetime.now(timezone.utc)
    stmt = (
        select(User)
        .join(ApiToken, ApiToken.user_id == User.id)
        .where(
            ApiToken.token_hash == digest,
            ApiToken.revoked_at.is_(None),
            or_(ApiToken.expires_at.is_(None), ApiToken.expires_at > now),
        )
    )
    user = (await session.execute(stmt)).scalar_one_or_none()
    if user is None:
        return None
    return user_to_principal(user)
