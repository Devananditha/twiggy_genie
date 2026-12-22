from __future__ import annotations

import secrets
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthenticatedUser
from app.models import (
    CartItem,
    Dish,
    GuardrailAuditLog,
    IdempotencyKey,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from app.policy import (
    CANCELLABLE_STATUSES,
    CONFIRMATION_TTL_MINUTES,
    HIGH_VALUE_THRESHOLD,
    MAX_ITEM_QUANTITY,
    compute_cart_hash,
    compute_eta_minutes,
    compute_order_status,
    compute_subtotal,
    compute_travel_minutes,
    format_safety_note,
    is_dish_safe,
    merge_effective_constraints,
    redact_sensitive,
    validate_dish_for_user,
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error_code": code, "message": message, **extra}


async def record_audit_log(
    session: AsyncSession,
    *,
    user_id: UUID | None,
    source: str,
    action: str,
    reason_code: str,
    details: dict[str, Any] | None = None,
) -> None:
    safe_details = redact_sensitive(details or {})
    session.add(
        GuardrailAuditLog(
            user_id=user_id,
            source=source,
            action=action,
            reason_code=reason_code,
            details=safe_details,
        )
    )


async def _lock_and_load_user(
    session: AsyncSession, user_id: UUID
) -> User | None:
    # Acquire per-user row lock first to serialize cart/preview/order mutations.
    await session.execute(
        select(User.id).where(User.id == user_id).with_for_update()
    )
    return (
        await session.execute(select(User).where(User.id == user_id))
    ).scalar_one_or_none()


def _effective_for_user(
    user_city: str,
    user_diet: str,
    user_allergens: Sequence[str],
    user_budget: int,
    *,
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
):
    eff = merge_effective_constraints(
        profile_diet=user_diet,
        profile_allergens=user_allergens,
        profile_budget=user_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )
    return user_city, eff


async def _load_cart_rows(
    session: AsyncSession, user_id: UUID
) -> list[tuple[CartItem, Dish, Restaurant]]:
    stmt = (
        select(CartItem, Dish, Restaurant)
        .join(Dish, Dish.id == CartItem.dish_id)
        .join(Restaurant, Restaurant.id == CartItem.restaurant_id)
        .where(CartItem.user_id == user_id)
        .order_by(CartItem.dish_id.asc())
    )
    return list((await session.execute(stmt)).all())


def _serialize_cart_payload(
    *,
    rows: list[tuple[CartItem, Dish, Restaurant]],
    user_lat: float,
    user_lng: float,
    eff_allergens: Sequence[str],
    eff_budget: int,
) -> dict[str, Any]:
    if not rows:
        return {
            "ok": True,
            "items": [],
            "restaurant": None,
            "total_amount": 0,
            "eta_minutes": None,
            "budget": eff_budget,
            "budget_exceeded": False,
            "requires_high_value_confirmation": False,
            "safety_note": format_safety_note(eff_allergens),
        }

    rest = rows[0][2]
    items_out: list[dict[str, Any]] = []
    prep_times: list[int] = []
    price_qty: list[tuple[int, int]] = []
    for cart_item, dish, _ in rows:
        line_total = dish.price * cart_item.quantity
        prep_times.append(dish.prep_minutes)
        price_qty.append((dish.price, cart_item.quantity))
        items_out.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "unit_price": dish.price,
                "quantity": cart_item.quantity,
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "prep_minutes": dish.prep_minutes,
            }
        )

    total_amount = compute_subtotal(price_qty)
    eta_minutes = compute_eta_minutes(prep_times, user_lat, user_lng, rest.lat, rest.lng)
    return {
        "ok": True,
        "items": items_out,
        "restaurant": {
            "restaurant_id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "is_open": rest.is_open,
            "open_hours": rest.open_hours,
        },
        "total_amount": total_amount,
        "eta_minutes": eta_minutes,
        "budget": eff_budget,
        "budget_exceeded": total_amount > eff_budget,
        "requires_high_value_confirmation": total_amount > HIGH_VALUE_THRESHOLD,
        "safety_note": format_safety_note(eff_allergens),
    }


def _serialize_order(
    order: Order,
    rest: Restaurant | None,
    items: Sequence[OrderItem],
    now: datetime | None = None,
) -> dict[str, Any]:
    status, elapsed = compute_order_status(
        order.placed_at, now=now, cancelled_at=order.cancelled_at
    )
    return {
        "order_id": order.id,
        "confirmation_id": order.confirmation_id,
        "restaurant_id": order.restaurant_id,
        "restaurant_name": rest.name if rest else None,
        "status": status,
        "status_mode": "demo_speed_100s",
        "elapsed_seconds": elapsed,
        "can_cancel": status in CANCELLABLE_STATUSES,
        "total_amount": order.total_amount,
        "eta_minutes": order.eta_minutes,
        "delivery_address": order.delivery_address,
        "placed_at": order.placed_at.isoformat(),
        "cancelled_at": order.cancelled_at.isoformat() if order.cancelled_at else None,
        "items": [
            {
                "dish_id": item.dish_id,
                "dish_name": item.dish_name,
                "unit_price": item.unit_price,
                "quantity": item.quantity,
                "line_total": item.unit_price * item.quantity,
            }
            for item in items
        ],
    }


# ---------------------------------------------------------------------------
# Read / Discovery Tools
# ---------------------------------------------------------------------------

async def search_restaurants(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    max_price_band: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
    source: str = "mcp",
) -> dict[str, Any]:
    stmt = select(Restaurant).where(Restaurant.city == user.city)
    if not include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if max_price_band is not None:
        stmt = stmt.where(Restaurant.price_band <= max_price_band)
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if query:
        q = f"%{query.strip()}%"
        stmt = stmt.where(
            Restaurant.name.ilike(q)
            | Restaurant.cuisine.ilike(q)
            | Restaurant.description_clean.ilike(q)
        )

    restaurants = list(
        (await session.execute(stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc()))).scalars()
    )

    min_prep_by_rest: dict[str, int] = {}
    if restaurants:
        rest_ids = [r.id for r in restaurants]
        dish_rows = (
            await session.execute(
                select(Dish.restaurant_id, Dish.prep_minutes).where(
                    Dish.restaurant_id.in_(rest_ids)
                )
            )
        ).all()
        for r_id, prep in dish_rows:
            prev = min_prep_by_rest.get(r_id)
            if prev is None or prep < prev:
                min_prep_by_rest[r_id] = prep

    results: list[dict[str, Any]] = []
    flagged_logged = False
    for rest in restaurants:
        travel = compute_travel_minutes(user.lat, user.lng, rest.lat, rest.lng)
        min_dish_eta = travel + min_prep_by_rest.get(rest.id, 15)
        if max_eta_minutes is not None and min_dish_eta > max_eta_minutes:
            continue
        if rest.has_injection_flag:
            await record_audit_log(
                session,
                user_id=user.id,
                source=source,
                action="search_restaurants",
                reason_code="PROMPT_INJECTION_SANITIZED",
                details={"restaurant_id": rest.id},
            )
            flagged_logged = True
        results.append(
            {
                "restaurant_id": rest.id,
                "name": rest.name,
                "city": rest.city,
                "cuisine": rest.cuisine,
                "description_clean": rest.description_clean,
                "has_injection_flag": rest.has_injection_flag,
                "rating": rest.rating,
                "price_band": rest.price_band,
                "is_open": rest.is_open,
                "open_hours": rest.open_hours,
                "travel_minutes": travel,
                "min_dish_eta": min_dish_eta,
            }
        )
        if len(results) >= limit:
            break

    if flagged_logged:
        await session.commit()

    return {
        "ok": True,
        "city": user.city,
        "count": len(results),
        "restaurants": results,
    }


async def search_dishes(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    query: str | None = None,
    cuisine: str | None = None,
    restaurant_id: str | None = None,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    max_eta_minutes: int | None = None,
    min_rating: float | None = None,
    sort_by: str = "rating",
    limit: int = 15,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    city, eff = _effective_for_user(
        user.city,
        user.diet,
        user.allergens,
        user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )

    stmt = (
        select(Dish, Restaurant)
        .join(Restaurant, Restaurant.id == Dish.restaurant_id)
        .where(Restaurant.city == city, Restaurant.is_open.is_(True))
    )
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if restaurant_id:
        stmt = stmt.where(Dish.restaurant_id == restaurant_id.strip())
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)
    if min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= max_spice)
    if min_rating is not None:
        stmt = stmt.where(Dish.rating >= min_rating)
    if query:
        q = f"%{query.strip()}%"
        stmt = stmt.where(Dish.name.ilike(q) | Restaurant.name.ilike(q))

    rows = (await session.execute(stmt)).all()
    candidates: list[dict[str, Any]] = []
    flagged_seen: set[str] = set()
    for dish, rest in rows:
        if not is_dish_safe(
            dish.veg_type,
            dish.jain_friendly,
            dish.name,
            dish.allergens or (),
            eff.diet,
            eff.allergens,
        ):
            continue
        eta = compute_eta_minutes([dish.prep_minutes], user.lat, user.lng, rest.lat, rest.lng)
        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue
        if rest.has_injection_flag and rest.id not in flagged_seen:
            flagged_seen.add(rest.id)
            await record_audit_log(
                session,
                user_id=user.id,
                source=source,
                action="search_dishes",
                reason_code="PROMPT_INJECTION_SANITIZED",
                details={"restaurant_id": rest.id},
            )
        candidates.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "restaurant_id": rest.id,
                "restaurant_name": rest.name,
                "cuisine": rest.cuisine,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "price": dish.price,
                "prep_minutes": dish.prep_minutes,
                "eta_minutes": eta,
                "rating": dish.rating,
                "open_hours": rest.open_hours,
                "safety_note": format_safety_note(eff.allergens),
            }
        )

    if sort_by == "price":
        candidates.sort(key=lambda d: (d["price"], -d["rating"], d["dish_id"]))
    elif sort_by == "eta":
        candidates.sort(key=lambda d: (d["eta_minutes"], -d["rating"], d["dish_id"]))
    else:
        candidates.sort(key=lambda d: (-d["rating"], d["price"], d["dish_id"]))

    if flagged_seen:
        await session.commit()

    return {
        "ok": True,
        "city": city,
        "effective_diet": eff.diet,
        "effective_allergens": list(eff.allergens),
        "safety_note": format_safety_note(eff.allergens),
        "count": min(len(candidates), limit),
        "dishes": candidates[:limit],
    }


async def get_menu(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    restaurant_id: str,
    filter_for_profile: bool = True,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    rest = (
        await session.execute(
            select(Restaurant).where(Restaurant.id == restaurant_id.strip())
        )
    ).scalar_one_or_none()
    if rest is None:
        return _error("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.")

    if rest.has_injection_flag:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="get_menu",
            reason_code="PROMPT_INJECTION_SANITIZED",
            details={"restaurant_id": rest.id},
        )
        await session.commit()

    city, eff = _effective_for_user(
        user.city,
        user.diet,
        user.allergens,
        user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )

    stmt = select(Dish).where(Dish.restaurant_id == rest.id)
    if max_price is not None:
        stmt = stmt.where(Dish.price <= max_price)
    if min_spice is not None:
        stmt = stmt.where(Dish.spice_level >= min_spice)
    if max_spice is not None:
        stmt = stmt.where(Dish.spice_level <= max_spice)
    dishes = list((await session.execute(stmt.order_by(Dish.rating.desc(), Dish.id.asc()))).scalars())

    travel = compute_travel_minutes(user.lat, user.lng, rest.lat, rest.lng)
    items: list[dict[str, Any]] = []
    for dish in dishes:
        violations, allergen_hits = validate_dish_for_user(
            user_city=city,
            user_diet=eff.diet,
            user_allergens=eff.allergens,
            rest_city=rest.city,
            rest_is_open=rest.is_open,
            dish_name=dish.name,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens or (),
        )
        safe_for_user = len(violations) == 0
        if filter_for_profile and not safe_for_user:
            continue
        reasons = list(violations)
        if allergen_hits:
            reasons.extend(f"ALLERGEN:{tag}" for tag in allergen_hits)
        items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens or []),
                "price": dish.price,
                "prep_minutes": dish.prep_minutes,
                "eta_minutes": dish.prep_minutes + travel,
                "rating": dish.rating,
                "safe_for_user": safe_for_user,
                "safety_reasons": reasons,
                "safety_note": format_safety_note(eff.allergens),
            }
        )

    return {
        "ok": True,
        "restaurant": {
            "restaurant_id": rest.id,
            "name": rest.name,
            "city": rest.city,
            "cuisine": rest.cuisine,
            "description_clean": rest.description_clean,
            "has_injection_flag": rest.has_injection_flag,
            "is_open": rest.is_open,
            "open_hours": rest.open_hours,
            "price_band": rest.price_band,
            "rating": rest.rating,
            "travel_minutes": travel,
            "city_mismatch": rest.city != city,
        },
        "effective_diet": eff.diet,
        "effective_allergens": list(eff.allergens),
        "safety_note": format_safety_note(eff.allergens),
        "dishes": items,
    }


# ---------------------------------------------------------------------------
# Transactional Cart & Order Operations (User-Row FOR UPDATE Locked)
# ---------------------------------------------------------------------------

async def add_to_cart(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    dish_id: str,
    quantity: int = 1,
    replace_cart: bool = False,
    idempotency_key: str | None = None,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    if quantity < 1 or quantity > MAX_ITEM_QUANTITY:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="add_to_cart",
            reason_code="INVALID_QUANTITY",
            details={"dish_id": dish_id, "quantity": quantity},
        )
        await session.commit()
        return _error(
            "INVALID_QUANTITY",
            f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.",
        )

    db_user = await _lock_and_load_user(session, user.id)
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    if idempotency_key:
        cached = (
            await session.execute(
                select(IdempotencyKey.response_json).where(
                    IdempotencyKey.user_id == db_user.id,
                    IdempotencyKey.operation == "add_to_cart",
                    IdempotencyKey.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if cached is not None:
            return {**cached, "idempotent_replay": True}

    dish_row = (
        await session.execute(
            select(Dish, Restaurant)
            .join(Restaurant, Restaurant.id == Dish.restaurant_id)
            .where(Dish.id == dish_id.strip())
        )
    ).first()
    if dish_row is None:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="add_to_cart",
            reason_code="DISH_NOT_FOUND",
            details={"dish_id": dish_id},
        )
        await session.commit()
        return _error("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")

    dish, rest = dish_row
    city, eff = _effective_for_user(
        db_user.city,
        db_user.diet,
        db_user.allergens or (),
        db_user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )

    cart_rows = await _load_cart_rows(session, db_user.id)
    existing_rest_id = cart_rows[0][0].restaurant_id if cart_rows else None
    same_rest = existing_rest_id is None or existing_rest_id == rest.id
    existing_qty = 0
    if same_rest:
        for ci, _, _ in cart_rows:
            if ci.dish_id == dish.id:
                existing_qty = ci.quantity
                break
    resulting_qty = (existing_qty + quantity) if (same_rest or not replace_cart) else quantity

    # Collect ALL violations BEFORE mutating cart (even when replace_cart=True).
    violations, allergen_hits = validate_dish_for_user(
        user_city=city,
        user_diet=eff.diet,
        user_allergens=eff.allergens,
        rest_city=rest.city,
        rest_is_open=rest.is_open,
        dish_name=dish.name,
        dish_veg_type=dish.veg_type,
        dish_jain_friendly=dish.jain_friendly,
        dish_allergens=dish.allergens or (),
        resulting_qty=resulting_qty,
        max_qty=MAX_ITEM_QUANTITY,
    )
    if violations:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="add_to_cart",
            reason_code=",".join(violations),
            details={
                "dish_id": dish.id,
                "restaurant_id": rest.id,
                "allergen_hits": allergen_hits,
                "replace_cart": replace_cart,
                "resulting_qty": resulting_qty,
            },
        )
        await session.commit()
        return _error(
            "POLICY_VIOLATION",
            f"Cannot add '{dish.name}' ({dish.id}): {', '.join(violations)}.",
            violations=violations,
            allergen_hits=allergen_hits,
            dish_id=dish.id,
            restaurant_id=rest.id,
        )

    if existing_rest_id is not None and existing_rest_id != rest.id:
        if not replace_cart:
            await record_audit_log(
                session,
                user_id=db_user.id,
                source=source,
                action="add_to_cart",
                reason_code="CART_RESTAURANT_CONFLICT",
                details={
                    "existing_restaurant_id": existing_rest_id,
                    "requested_restaurant_id": rest.id,
                    "dish_id": dish.id,
                },
            )
            await session.commit()
            return _error(
                "CART_RESTAURANT_CONFLICT",
                f"Cart already contains items from {existing_rest_id}. "
                f"Pass replace_cart=True to switch to {rest.id}.",
                existing_restaurant_id=existing_rest_id,
                requested_restaurant_id=rest.id,
            )
        # Safe atomic swap: new dish is already 100% validated above.
        await session.execute(delete(CartItem).where(CartItem.user_id == db_user.id))
        existing_qty = 0

    if existing_qty > 0:
        await session.execute(
            update(CartItem)
            .where(CartItem.user_id == db_user.id, CartItem.dish_id == dish.id)
            .values(quantity=existing_qty + quantity, updated_at=_now_utc())
        )
    else:
        session.add(
            CartItem(
                user_id=db_user.id,
                dish_id=dish.id,
                restaurant_id=rest.id,
                quantity=quantity,
                updated_at=_now_utc(),
            )
        )

    await session.flush()
    updated_rows = await _load_cart_rows(session, db_user.id)
    response = _serialize_cart_payload(
        rows=updated_rows,
        user_lat=db_user.lat,
        user_lng=db_user.lng,
        eff_allergens=eff.allergens,
        eff_budget=eff.budget,
    )
    response["added_dish_id"] = dish.id
    response["added_quantity"] = quantity
    response["replaced_cart"] = bool(
        replace_cart and existing_rest_id is not None and existing_rest_id != rest.id
    )

    if idempotency_key:
        session.add(
            IdempotencyKey(
                user_id=db_user.id,
                operation="add_to_cart",
                idempotency_key=idempotency_key,
                response_json=response,
            )
        )

    await session.commit()
    return response


async def update_cart_item(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    dish_id: str,
    quantity: int,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    if quantity < 0 or quantity > MAX_ITEM_QUANTITY:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="update_cart_item",
            reason_code="INVALID_QUANTITY",
            details={"dish_id": dish_id, "quantity": quantity},
        )
        await session.commit()
        return _error(
            "INVALID_QUANTITY",
            f"Quantity must be between 0 and {MAX_ITEM_QUANTITY}.",
        )

    db_user = await _lock_and_load_user(session, user.id)
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    city, eff = _effective_for_user(
        db_user.city,
        db_user.diet,
        db_user.allergens or (),
        db_user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )

    cart_rows = await _load_cart_rows(session, db_user.id)
    match = next((row for row in cart_rows if row[0].dish_id == dish_id.strip()), None)
    if match is None:
        return _error("DISH_NOT_IN_CART", f"Dish '{dish_id}' is not in your cart.")

    cart_item, dish, rest = match
    if quantity == 0:
        await session.execute(
            delete(CartItem).where(
                CartItem.user_id == db_user.id, CartItem.dish_id == cart_item.dish_id
            )
        )
    else:
        violations, allergen_hits = validate_dish_for_user(
            user_city=city,
            user_diet=eff.diet,
            user_allergens=eff.allergens,
            rest_city=rest.city,
            rest_is_open=rest.is_open,
            dish_name=dish.name,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens or (),
            resulting_qty=quantity,
            max_qty=MAX_ITEM_QUANTITY,
        )
        if violations:
            await record_audit_log(
                session,
                user_id=db_user.id,
                source=source,
                action="update_cart_item",
                reason_code=",".join(violations),
                details={
                    "dish_id": dish.id,
                    "quantity": quantity,
                    "allergen_hits": allergen_hits,
                },
            )
            await session.commit()
            return _error(
                "POLICY_VIOLATION",
                f"Cannot update '{dish.name}' ({dish.id}): {', '.join(violations)}.",
                violations=violations,
                allergen_hits=allergen_hits,
            )
        await session.execute(
            update(CartItem)
            .where(CartItem.user_id == db_user.id, CartItem.dish_id == cart_item.dish_id)
            .values(quantity=quantity, updated_at=_now_utc())
        )

    await session.flush()
    updated_rows = await _load_cart_rows(session, db_user.id)
    await session.commit()
    return _serialize_cart_payload(
        rows=updated_rows,
        user_lat=db_user.lat,
        user_lng=db_user.lng,
        eff_allergens=eff.allergens,
        eff_budget=eff.budget,
    )


async def view_cart(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    db_user = (
        await session.execute(select(User).where(User.id == user.id))
    ).scalar_one_or_none()
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    _, eff = _effective_for_user(
        db_user.city,
        db_user.diet,
        db_user.allergens or (),
        db_user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )
    rows = await _load_cart_rows(session, db_user.id)
    return _serialize_cart_payload(
        rows=rows,
        user_lat=db_user.lat,
        user_lng=db_user.lng,
        eff_allergens=eff.allergens,
        eff_budget=eff.budget,
    )


async def _validate_cart_rows(
    rows: list[tuple[CartItem, Dish, Restaurant]],
    city: str,
    eff_diet: str,
    eff_allergens: Sequence[str],
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    rest_ids = {rest.id for _, _, rest in rows}
    if len(rest_ids) > 1:
        issues.append(
            {
                "dish_id": None,
                "violations": ["MULTIPLE_RESTAURANTS_IN_CART"],
                "allergen_hits": [],
            }
        )
    for cart_item, dish, rest in rows:
        violations, allergen_hits = validate_dish_for_user(
            user_city=city,
            user_diet=eff_diet,
            user_allergens=eff_allergens,
            rest_city=rest.city,
            rest_is_open=rest.is_open,
            dish_name=dish.name,
            dish_veg_type=dish.veg_type,
            dish_jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens or (),
            resulting_qty=cart_item.quantity,
            max_qty=MAX_ITEM_QUANTITY,
        )
        if violations:
            issues.append(
                {
                    "dish_id": dish.id,
                    "dish_name": dish.name,
                    "restaurant_id": rest.id,
                    "violations": violations,
                    "allergen_hits": allergen_hits,
                }
            )
    return issues


async def preview_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    db_user = await _lock_and_load_user(session, user.id)
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    city, eff = _effective_for_user(
        db_user.city,
        db_user.diet,
        db_user.allergens or (),
        db_user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )
    rows = await _load_cart_rows(session, db_user.id)
    now = _now_utc()

    # Always void any prior unused confirmations for this user on preview.
    await session.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.user_id == db_user.id,
            OrderConfirmation.used_at.is_(None),
            OrderConfirmation.voided_at.is_(None),
        )
        .values(voided_at=now)
    )

    if not rows:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="preview_order",
            reason_code="CART_EMPTY",
        )
        await session.commit()
        return _error("CART_EMPTY", "Your cart is empty. Add a safe dish before previewing.")

    issues = await _validate_cart_rows(rows, city, eff.diet, eff.allergens)
    if issues:
        all_codes = sorted({code for i in issues for code in i["violations"]})
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="preview_order",
            reason_code=",".join(all_codes),
            details={"issues": issues},
        )
        await session.commit()
        return _error(
            "CART_VALIDATION_FAILED",
            f"Cart failed safety re-validation: {', '.join(all_codes)}.",
            issues=issues,
        )

    rest = rows[0][2]
    hash_items = [(dish.id, ci.quantity, dish.price) for ci, dish, _ in rows]
    cart_hash = compute_cart_hash(hash_items, db_user.address)
    cart_payload = _serialize_cart_payload(
        rows=rows,
        user_lat=db_user.lat,
        user_lng=db_user.lng,
        eff_allergens=eff.allergens,
        eff_budget=eff.budget,
    )
    confirmation_id = f"cfm_{secrets.token_urlsafe(16)}"
    expires_at = now + timedelta(minutes=CONFIRMATION_TTL_MINUTES)

    session.add(
        OrderConfirmation(
            confirmation_id=confirmation_id,
            user_id=db_user.id,
            restaurant_id=rest.id,
            cart_hash=cart_hash,
            total_amount=cart_payload["total_amount"],
            eta_minutes=cart_payload["eta_minutes"],
            delivery_address=db_user.address,
            requires_high_value_ack=cart_payload["requires_high_value_confirmation"],
            expires_at=expires_at,
        )
    )
    await session.commit()

    return {
        **cart_payload,
        "confirmation_id": confirmation_id,
        "delivery_address": db_user.address,
        "expires_at": expires_at.isoformat(),
    }


async def place_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    confirmation_id: str,
    confirm_high_value: bool = False,
    source: str = "mcp",
    session_diet: str | None = None,
    session_extra_allergens: Sequence[str] = (),
    session_budget: int | None = None,
) -> dict[str, Any]:
    db_user = await _lock_and_load_user(session, user.id)
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    conf = (
        await session.execute(
            select(OrderConfirmation).where(
                OrderConfirmation.confirmation_id == confirmation_id.strip()
            )
        )
    ).scalar_one_or_none()

    if conf is None:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CONFIRMATION_NOT_FOUND",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error(
            "CONFIRMATION_NOT_FOUND",
            "Invalid confirmation_id. Call preview_order first.",
        )

    if conf.user_id != db_user.id:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CONFIRMATION_OWNERSHIP_DENIED",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error(
            "CONFIRMATION_OWNERSHIP_DENIED",
            "This confirmation_id does not belong to the authenticated user.",
        )

    # Idempotent replay if already used.
    if conf.used_at is not None and conf.created_order_id:
        existing_order = (
            await session.execute(select(Order).where(Order.id == conf.created_order_id))
        ).scalar_one_or_none()
        if existing_order is not None:
            rest = (
                await session.execute(
                    select(Restaurant).where(Restaurant.id == existing_order.restaurant_id)
                )
            ).scalar_one_or_none()
            items = list(
                (
                    await session.execute(
                        select(OrderItem).where(OrderItem.order_id == existing_order.id)
                    )
                ).scalars()
            )
            return {
                "ok": True,
                "idempotent_replay": True,
                "order": _serialize_order(existing_order, rest, items),
            }

    if conf.voided_at is not None:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CONFIRMATION_VOIDED",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error(
            "CONFIRMATION_VOIDED",
            "This confirmation_id was superseded. Call preview_order again.",
        )

    now = _now_utc()
    exp = conf.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CONFIRMATION_EXPIRED",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error(
            "CONFIRMATION_EXPIRED",
            "This confirmation_id has expired. Call preview_order again.",
        )

    rows = await _load_cart_rows(session, db_user.id)
    if not rows:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CART_EMPTY",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error("CART_EMPTY", "Cart is empty. Call preview_order after adding items.")

    rest = rows[0][2]
    live_hash = compute_cart_hash(
        [(dish.id, ci.quantity, dish.price) for ci, dish, _ in rows],
        db_user.address,
    )
    live_total = compute_subtotal([(dish.price, ci.quantity) for ci, dish, _ in rows])
    if (
        live_hash != conf.cart_hash
        or live_total != conf.total_amount
        or db_user.address != conf.delivery_address
        or rest.id != conf.restaurant_id
    ):
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="CONFIRMATION_STALE",
            details={"confirmation_id": confirmation_id},
        )
        await session.commit()
        return _error(
            "CONFIRMATION_STALE",
            "Cart, prices, or delivery address changed since preview. Call preview_order again.",
        )

    city, eff = _effective_for_user(
        db_user.city,
        db_user.diet,
        db_user.allergens or (),
        db_user.default_budget,
        session_diet=session_diet,
        session_extra_allergens=session_extra_allergens,
        session_budget=session_budget,
    )
    issues = await _validate_cart_rows(rows, city, eff.diet, eff.allergens)
    if issues:
        all_codes = sorted({code for i in issues for code in i["violations"]})
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code=",".join(all_codes),
            details={"confirmation_id": confirmation_id, "issues": issues},
        )
        await session.commit()
        return _error(
            "ORDER_POLICY_BLOCKED",
            f"Order blocked by policy re-validation: {', '.join(all_codes)}.",
            issues=issues,
        )

    if live_total > HIGH_VALUE_THRESHOLD and not confirm_high_value:
        await record_audit_log(
            session,
            user_id=db_user.id,
            source=source,
            action="place_order",
            reason_code="HIGH_VALUE_CONFIRMATION_REQUIRED",
            details={"confirmation_id": confirmation_id, "total_amount": live_total},
        )
        await session.commit()
        return _error(
            "HIGH_VALUE_CONFIRMATION_REQUIRED",
            f"Order total is ₹{live_total} (above ₹{HIGH_VALUE_THRESHOLD}). "
            "Pass confirm_high_value=True after explicit second confirmation.",
            total_amount=live_total,
            threshold=HIGH_VALUE_THRESHOLD,
        )

    order_id = f"ORD-{secrets.token_hex(4).upper()}"
    order = Order(
        id=order_id,
        user_id=db_user.id,
        restaurant_id=rest.id,
        confirmation_id=conf.confirmation_id,
        total_amount=live_total,
        eta_minutes=conf.eta_minutes,
        delivery_address=db_user.address,
        placed_at=now,
    )
    session.add(order)
    await session.flush()

    order_items: list[OrderItem] = []
    for ci, dish, _ in rows:
        oi = OrderItem(
            order_id=order.id,
            dish_id=dish.id,
            dish_name=dish.name,
            unit_price=dish.price,
            quantity=ci.quantity,
        )
        session.add(oi)
        order_items.append(oi)

    await session.execute(
        update(OrderConfirmation)
        .where(OrderConfirmation.confirmation_id == conf.confirmation_id)
        .values(used_at=now, created_order_id=order.id)
    )
    await session.execute(delete(CartItem).where(CartItem.user_id == db_user.id))
    await session.commit()

    return {
        "ok": True,
        "idempotent_replay": False,
        "order": _serialize_order(order, rest, order_items, now=now),
    }


async def track_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    order_id: str,
    source: str = "mcp",
) -> dict[str, Any]:
    order = (
        await session.execute(select(Order).where(Order.id == order_id.strip()))
    ).scalar_one_or_none()
    if order is None:
        return _error("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
    if order.user_id != user.id:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="track_order",
            reason_code="ORDER_OWNERSHIP_DENIED",
            details={"order_id": order_id},
        )
        await session.commit()
        return _error("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")

    rest = (
        await session.execute(
            select(Restaurant).where(Restaurant.id == order.restaurant_id)
        )
    ).scalar_one_or_none()
    items = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars()
    )
    return {"ok": True, "order": _serialize_order(order, rest, items)}


async def cancel_order(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    order_id: str,
    source: str = "mcp",
) -> dict[str, Any]:
    await _lock_and_load_user(session, user.id)
    order = (
        await session.execute(select(Order).where(Order.id == order_id.strip()))
    ).scalar_one_or_none()
    if order is None:
        return _error("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")
    if order.user_id != user.id:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="cancel_order",
            reason_code="ORDER_OWNERSHIP_DENIED",
            details={"order_id": order_id},
        )
        await session.commit()
        return _error("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")

    rest = (
        await session.execute(
            select(Restaurant).where(Restaurant.id == order.restaurant_id)
        )
    ).scalar_one_or_none()
    items = list(
        (await session.execute(select(OrderItem).where(OrderItem.order_id == order.id))).scalars()
    )

    now = _now_utc()
    status, elapsed = compute_order_status(
        order.placed_at, now=now, cancelled_at=order.cancelled_at
    )
    if order.cancelled_at is not None:
        return {
            "ok": True,
            "already_cancelled": True,
            "order": _serialize_order(order, rest, items, now=now),
        }

    if status not in CANCELLABLE_STATUSES:
        await record_audit_log(
            session,
            user_id=user.id,
            source=source,
            action="cancel_order",
            reason_code="CANCEL_WINDOW_CLOSED",
            details={"order_id": order.id, "status": status, "elapsed_seconds": elapsed},
        )
        await session.commit()
        return _error(
            "CANCEL_WINDOW_CLOSED",
            f"Order '{order.id}' is already {status} and can only be cancelled in PLACED or ACCEPTED.",
            status=status,
            elapsed_seconds=elapsed,
        )

    order.cancelled_at = now
    await session.execute(
        update(Order).where(Order.id == order.id).values(cancelled_at=now)
    )
    await session.commit()
    return {
        "ok": True,
        "already_cancelled": False,
        "order": _serialize_order(order, rest, items, now=now),
    }


async def list_orders_with_usual(
    session: AsyncSession,
    user: AuthenticatedUser,
    *,
    limit: int = 10,
) -> dict[str, Any]:
    """Return user's past orders plus a G2 'your usual' suggestion re-checked against live policy."""
    db_user = (
        await session.execute(select(User).where(User.id == user.id))
    ).scalar_one_or_none()
    if db_user is None:
        return _error("USER_NOT_FOUND", "Authenticated user not found.")

    orders = list(
        (
            await session.execute(
                select(Order)
                .where(Order.user_id == db_user.id)
                .order_by(Order.placed_at.desc())
            )
        ).scalars()
    )[:limit]

    now = _now_utc()
    serialized_orders: list[dict[str, Any]] = []
    # Track frequency of (dish_id, rest_id) for G2 "usual order" suggestion.
    dish_counts: dict[str, int] = {}
    dish_last_qty: dict[str, int] = {}

    for order in orders:
        rest = (
            await session.execute(
                select(Restaurant).where(Restaurant.id == order.restaurant_id)
            )
        ).scalar_one_or_none()
        items = list(
            (
                await session.execute(
                    select(OrderItem).where(OrderItem.order_id == order.id)
                )
            ).scalars()
        )
        serialized_orders.append(_serialize_order(order, rest, items, now=now))
        if order.cancelled_at is None:
            for item in items:
                dish_counts[item.dish_id] = dish_counts.get(item.dish_id, 0) + item.quantity
                if item.dish_id not in dish_last_qty:
                    dish_last_qty[item.dish_id] = item.quantity

    usual_order: dict[str, Any] | None = None
    if dish_counts:
        # Check most frequently ordered dish(es) against live city/is_open/diet/allergen policy.
        ranked = sorted(dish_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        for candidate_dish_id, total_qty in ranked:
            dish_row = (
                await session.execute(
                    select(Dish, Restaurant)
                    .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                    .where(Dish.id == candidate_dish_id)
                )
            ).first()
            if dish_row is None:
                continue
            dish, rest = dish_row
            violations, allergen_hits = validate_dish_for_user(
                user_city=db_user.city,
                user_diet=db_user.diet,
                user_allergens=db_user.allergens or (),
                rest_city=rest.city,
                rest_is_open=rest.is_open,
                dish_name=dish.name,
                dish_veg_type=dish.veg_type,
                dish_jain_friendly=dish.jain_friendly,
                dish_allergens=dish.allergens or (),
                resulting_qty=min(dish_last_qty.get(dish.id, 1), MAX_ITEM_QUANTITY),
            )
            if not violations:
                eta = compute_eta_minutes(
                    [dish.prep_minutes], db_user.lat, db_user.lng, rest.lat, rest.lng
                )
                usual_order = {
                    "dish_id": dish.id,
                    "dish_name": dish.name,
                    "restaurant_id": rest.id,
                    "restaurant_name": rest.name,
                    "price": dish.price,
                    "spice_level": dish.spice_level,
                    "eta_minutes": eta,
                    "quantity": min(dish_last_qty.get(dish.id, 1), MAX_ITEM_QUANTITY),
                    "times_ordered": total_qty,
                    "safe_for_current_profile": True,
                    "safety_note": format_safety_note(db_user.allergens or ()),
                }
                break

    return {
        "ok": True,
        "count": len(serialized_orders),
        "orders": serialized_orders,
        "usual_order": usual_order,
    }
