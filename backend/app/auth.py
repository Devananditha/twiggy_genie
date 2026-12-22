from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

import bcrypt
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import get_db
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


def hash_password(plain_password: str) -> str:
    if not plain_password or len(plain_password) < 6:
        raise ValueError("Password must be at least 6 characters long.")
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str | None) -> bool:
    if not plain_password or not password_hash:
        return False
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except ValueError:
        return False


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


async def issue_user_token(
    session: AsyncSession,
    user_id: UUID,
    *,
    prefix: str | None = None,
    ttl_days: int | None = None,
) -> str:
    raw_token = generate_token(prefix)
    session.add(
        ApiToken(
            token_hash=hash_token(raw_token),
            user_id=user_id,
            expires_at=token_expiry(ttl_days),
        )
    )
    return raw_token


async def revoke_token(session: AsyncSession, raw_token: str) -> bool:
    if not raw_token:
        return False
    digest = hash_token(raw_token)
    now = datetime.now(timezone.utc)
    existing = (
        await session.execute(select(ApiToken).where(ApiToken.token_hash == digest))
    ).scalar_one_or_none()
    if existing is None:
        return False
    if existing.revoked_at is None:
        await session.execute(
            update(ApiToken)
            .where(ApiToken.token_hash == digest)
            .values(revoked_at=now)
        )
        await session.commit()
    return True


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


async def get_current_user(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthenticatedUser:
    raw_token = extract_bearer_token(request.headers.get("authorization"))
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Bearer token.",
            headers={"WWW-Authenticate": 'Bearer realm="twiggy"'},
        )
    principal = await resolve_user_from_token(db, raw_token)
    if principal is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid, expired, or revoked token.",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        )
    return principal


class SlidingWindowRateLimiter:
    """Thread-safe in-memory per-key sliding-window rate limiter (60s window)."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str, limit: int) -> bool:
        if limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - self._window
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                return False
            bucket.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
