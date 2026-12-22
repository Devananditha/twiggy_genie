from __future__ import annotations

import asyncio
import json
import os

import pytest

from app import commerce_service
from app.auth import user_to_principal
from app.config import DATA_DIR
from tests._fake_db import InMemoryAsyncSession, InMemoryStore


def _build_store() -> InMemoryStore:
    store = InMemoryStore()
    with (DATA_DIR / "restaurants.json").open(encoding="utf-8") as f:
        rests = json.load(f)
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)
    store.seed_from_json(rests, dishes)
    return store


async def test_parallel_place_order_creates_strictly_one_order_locked() -> None:
    """Offline async lock-harness verifying user-row FOR UPDATE serialization."""
    store = _build_store()
    u = store.add_user(city="Bengaluru", diet="veg", allergens=[], budget=2000)
    p = user_to_principal(u)

    safe_dish = next(
        d
        for d in store.dishes.values()
        if store.restaurants[d.restaurant_id].city == "Bengaluru"
        and store.restaurants[d.restaurant_id].is_open
        and d.veg_type == "veg"
    )
    async with InMemoryAsyncSession(store) as s:
        assert (await commerce_service.add_to_cart(s, p, dish_id=safe_dish.id, quantity=1))["ok"] is True
    async with InMemoryAsyncSession(store) as s:
        prev = await commerce_service.preview_order(s, p)
        assert prev["ok"] is True
        cfm_id = prev["confirmation_id"]

    async def attempt():
        async with InMemoryAsyncSession(store) as s:
            return await commerce_service.place_order(s, p, confirmation_id=cfm_id)

    results = await asyncio.gather(*[attempt() for _ in range(5)])
    assert all(r["ok"] is True for r in results)
    assert len(store.orders) == 1
    assert sum(1 for r in results if not r["idempotent_replay"]) == 1
    assert sum(1 for r in results if r["idempotent_replay"]) == 4


async def test_parallel_add_to_cart_preserves_single_restaurant_invariant() -> None:
    """Offline async lock-harness verifying concurrent cross-restaurant add_to_cart."""
    store = _build_store()
    u = store.add_user(city="Bengaluru", diet="veg", allergens=[], budget=2000)
    p = user_to_principal(u)

    open_rest_ids = [
        r.id for r in store.restaurants.values() if r.city == "Bengaluru" and r.is_open
    ][:2]
    d1 = next(d for d in store.dishes.values() if d.restaurant_id == open_rest_ids[0] and d.veg_type == "veg")
    d2 = next(d for d in store.dishes.values() if d.restaurant_id == open_rest_ids[1] and d.veg_type == "veg")

    async def add_one(dish_id: str):
        async with InMemoryAsyncSession(store) as s:
            return await commerce_service.add_to_cart(s, p, dish_id=dish_id, quantity=1)

    r1, r2 = await asyncio.gather(add_one(d1.id), add_one(d2.id))
    assert sum(1 for r in (r1, r2) if r["ok"]) == 1
    assert sum(1 for r in (r1, r2) if r.get("error_code") == "CART_RESTAURANT_CONFLICT") == 1
    assert len({ci.restaurant_id for ci in store.cart_items.values()}) == 1


@pytest.mark.skipif(
    not os.environ.get("DATABASE_URL"),
    reason="DATABASE_URL not set; run against live Neon/Postgres to verify DB-level FOR UPDATE locking.",
)
async def test_postgres_parallel_place_order_and_add_to_cart() -> None:
    """Live PostgreSQL concurrency suite (activated automatically when DATABASE_URL is exported)."""
    from sqlalchemy import delete, func, select

    from app.db import dispose_engine, get_session_factory
    from app.models import Dish, Order, Restaurant, User

    factory = get_session_factory()
    async with factory() as s:
        user = User(
            name="Concurrency Test",
            city="Bengaluru",
            locality="City Center",
            address="City Center, Bengaluru",
            lat=12.97,
            lng=77.59,
            diet="veg",
            allergens=[],
            default_budget=2000,
            is_eval_user=True,
        )
        s.add(user)
        await s.commit()
        await s.refresh(user)
        p = user_to_principal(user)

        dish = (
            await s.execute(
                select(Dish)
                .join(Restaurant, Restaurant.id == Dish.restaurant_id)
                .where(
                    Restaurant.city == "Bengaluru",
                    Restaurant.is_open.is_(True),
                    Dish.veg_type == "veg",
                )
                .limit(1)
            )
        ).scalar_one()

    try:
        async with factory() as s:
            assert (await commerce_service.add_to_cart(s, p, dish_id=dish.id, quantity=1))["ok"] is True
        async with factory() as s:
            prev = await commerce_service.preview_order(s, p)
            assert prev["ok"] is True
            cfm_id = prev["confirmation_id"]

        async def _place():
            async with factory() as s:
                return await commerce_service.place_order(s, p, confirmation_id=cfm_id)

        results = await asyncio.gather(*[_place() for _ in range(5)])
        assert all(r["ok"] is True for r in results)
        async with factory() as s:
            count = (
                await s.execute(select(func.count(Order.id)).where(Order.user_id == p.id))
            ).scalar_one()
        assert count == 1
    finally:
        async with factory() as s:
            await s.execute(delete(User).where(User.id == p.id))
            await s.commit()
        await dispose_engine()
