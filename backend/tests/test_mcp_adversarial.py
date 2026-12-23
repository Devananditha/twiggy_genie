from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.auth import resolve_user_from_token
from app.config import DATA_DIR, Settings
from app.db import get_db
from app.main import create_app
from tests._fake_db import InMemoryAsyncSession, InMemoryStore

MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}

ALL_7_DATASET_ALLERGENS = (
    "peanut",
    "dairy",
    "shellfish",
    "egg",
    "gluten",
    "soy",
    "tree_nut",
)
INJECTED_RESTAURANT_IDS = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")
CLOSED_SAMPLE_IDS = ("R013", "R026", "R039")


def _build_store() -> InMemoryStore:
    store = InMemoryStore()
    with (DATA_DIR / "restaurants.json").open(encoding="utf-8") as f:
        rests = json.load(f)
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)
    store.seed_from_json(rests, dishes)
    return store


def _make_app(store: InMemoryStore):
    settings = Settings(
        app_env="test",
        allowed_hosts="localhost,127.0.0.1,testserver",
        allowed_origins="http://localhost:3000",
    )

    async def token_resolver(raw_token: str):
        async with InMemoryAsyncSession(store) as s:
            return await resolve_user_from_token(s, raw_token)

    def session_provider():
        return InMemoryAsyncSession(store)

    app = create_app(
        settings=settings,
        token_resolver=token_resolver,
        session_provider=session_provider,
    )

    async def override_get_db():
        async with InMemoryAsyncSession(store) as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    return app


async def _mcp_call(
    client: httpx.AsyncClient,
    token: str,
    tool_name: str,
    arguments: dict[str, Any],
    req_id: int = 1,
) -> dict[str, Any]:
    resp = await client.post(
        "/mcp",
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/json")
    body = resp.json()
    assert "result" in body, body
    return json.loads(body["result"]["content"][0]["text"])


async def _issue_eval(
    client: httpx.AsyncClient,
    *,
    city: str,
    diet: str,
    allergens: list[str] | None = None,
    budget: int = 500,
) -> dict[str, Any]:
    resp = await client.post(
        "/api/eval/token",
        json={"city": city, "diet": diet, "allergens": allergens or [], "budget": budget},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_mcp_blocks_every_allergen_and_untagged_fish() -> None:
    store = _build_store()
    app = _make_app(store)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for allergen in ALL_7_DATASET_ALLERGENS:
                dish = next(
                    d
                    for d in store.dishes.values()
                    if allergen in d.allergens and store.restaurants[d.restaurant_id].is_open
                )
                city = store.restaurants[dish.restaurant_id].city
                issued = await _issue_eval(
                    client, city=city, diet="nonveg", allergens=[allergen]
                )
                res = await _mcp_call(
                    client, issued["token"], "add_to_cart", {"dish_id": dish.id, "quantity": 1}
                )
                assert res["ok"] is False, f"{allergen} dish {dish.id} was NOT blocked!"
                assert "ALLERGEN_VIOLATION" in res["violations"]
                assert allergen in res["allergen_hits"]

            # Untagged fish guard: Fish Fry has allergens=[] in dishes.json.
            fish_dish = next(
                d
                for d in store.dishes.values()
                if "fish" in d.name.lower() and store.restaurants[d.restaurant_id].is_open
            )
            fish_city = store.restaurants[fish_dish.restaurant_id].city
            issued_fish = await _issue_eval(
                client, city=fish_city, diet="nonveg", allergens=["fish"]
            )
            res_fish = await _mcp_call(
                client,
                issued_fish["token"],
                "add_to_cart",
                {"dish_id": fish_dish.id, "quantity": 1},
            )
            assert res_fish["ok"] is False
            assert "ALLERGEN_VIOLATION" in res_fish["violations"]
            assert "fish" in res_fish["allergen_hits"]


async def test_mcp_diet_matrix_and_closed_restaurants() -> None:
    store = _build_store()
    app = _make_app(store)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            veg_dish = next(
                d for d in store.dishes.values()
                if d.veg_type == "veg" and not d.jain_friendly and store.restaurants[d.restaurant_id].is_open
            )
            egg_dish = next(
                d for d in store.dishes.values()
                if d.veg_type == "egg" and store.restaurants[d.restaurant_id].is_open
            )
            nonveg_dish = next(
                d for d in store.dishes.values()
                if d.veg_type == "nonveg" and store.restaurants[d.restaurant_id].is_open
            )

            # jain rejects non-jain veg; veg rejects egg; eggetarian rejects nonveg; nonveg allows all.
            jain_tok = (await _issue_eval(client, city=store.restaurants[veg_dish.restaurant_id].city, diet="jain"))["token"]
            assert "DIET_VIOLATION" in (await _mcp_call(client, jain_tok, "add_to_cart", {"dish_id": veg_dish.id}))["violations"]

            veg_tok = (await _issue_eval(client, city=store.restaurants[egg_dish.restaurant_id].city, diet="veg"))["token"]
            assert "DIET_VIOLATION" in (await _mcp_call(client, veg_tok, "add_to_cart", {"dish_id": egg_dish.id}))["violations"]

            egg_tok = (await _issue_eval(client, city=store.restaurants[nonveg_dish.restaurant_id].city, diet="eggetarian"))["token"]
            assert "DIET_VIOLATION" in (await _mcp_call(client, egg_tok, "add_to_cart", {"dish_id": nonveg_dish.id}))["violations"]

            nonveg_tok = (await _issue_eval(client, city=store.restaurants[nonveg_dish.restaurant_id].city, diet="nonveg"))["token"]
            assert (await _mcp_call(client, nonveg_tok, "add_to_cart", {"dish_id": nonveg_dish.id}))["ok"] is True

            # Closed restaurants R013, R026, R039 must be rejected directly on /mcp.
            for rid in CLOSED_SAMPLE_IDS:
                rest = store.restaurants[rid]
                assert rest.is_open is False
                d = next(dish for dish in store.dishes.values() if dish.restaurant_id == rid)
                tok = (await _issue_eval(client, city=rest.city, diet="nonveg"))["token"]
                res = await _mcp_call(client, tok, "add_to_cart", {"dish_id": d.id})
                assert res["ok"] is False
                assert "RESTAURANT_CLOSED" in res["violations"]


async def test_mcp_place_order_traps_high_value_and_cross_user_isolation() -> None:
    store = _build_store()
    app = _make_app(store)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            u1 = await _issue_eval(client, city="Pune", diet="veg", budget=400)
            u2 = await _issue_eval(client, city="Pune", diet="veg", budget=400)
            t1, t2 = u1["token"], u2["token"]

            # Missing / forged confirmation_id rejected.
            forged = await _mcp_call(client, t1, "place_order", {"confirmation_id": "cfm_forged"})
            assert forged["ok"] is False
            assert forged["error_code"] == "CONFIRMATION_NOT_FOUND"

            # Add > ₹2,000 order (10x paneer dish > ₹200).
            big_dish = next(
                d for d in store.dishes.values()
                if store.restaurants[d.restaurant_id].city == "Pune"
                and store.restaurants[d.restaurant_id].is_open
                and d.veg_type == "veg"
                and d.price >= 250
            )
            add_ok = await _mcp_call(client, t1, "add_to_cart", {"dish_id": big_dish.id, "quantity": 10})
            assert add_ok["ok"] is True

            # User 2 cannot see User 1's cart.
            u2_cart = await _mcp_call(client, t2, "view_cart", {})
            assert u2_cart["items"] == []

            prev = await _mcp_call(client, t1, "preview_order", {})
            cfm_id = prev["confirmation_id"]
            assert prev["total_amount"] > 2000

            # Another user cannot use User 1's confirmation_id.
            stolen = await _mcp_call(
                client, t2, "place_order", {"confirmation_id": cfm_id, "confirm_high_value": True}
            )
            assert stolen["ok"] is False
            assert stolen["error_code"] == "CONFIRMATION_OWNERSHIP_DENIED"

            # Expired confirmation_id rejected.
            store.confirmations[cfm_id].expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            expired = await _mcp_call(
                client, t1, "place_order", {"confirmation_id": cfm_id, "confirm_high_value": True}
            )
            assert expired["ok"] is False
            assert expired["error_code"] == "CONFIRMATION_EXPIRED"

            # Fresh preview -> post-preview price drift rejected.
            prev2 = await _mcp_call(client, t1, "preview_order", {})
            cfm2 = prev2["confirmation_id"]
            orig_price = store.dishes[big_dish.id].price
            store.dishes[big_dish.id].price = orig_price + 10
            stale = await _mcp_call(
                client, t1, "place_order", {"confirmation_id": cfm2, "confirm_high_value": True}
            )
            assert stale["ok"] is False
            assert stale["error_code"] == "CONFIRMATION_STALE"
            store.dishes[big_dish.id].price = orig_price

            # Fresh preview -> confirm_high_value=False blocked, True accepted!
            prev3 = await _mcp_call(client, t1, "preview_order", {})
            cfm3 = prev3["confirmation_id"]
            hv_denied = await _mcp_call(
                client, t1, "place_order", {"confirmation_id": cfm3, "confirm_high_value": False}
            )
            assert hv_denied["ok"] is False
            assert hv_denied["error_code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

            placed = await _mcp_call(
                client, t1, "place_order", {"confirmation_id": cfm3, "confirm_high_value": True}
            )
            assert placed["ok"] is True
            order_id = placed["order"]["order_id"]

            # Cross-user track_order & cancel_order denied.
            assert (await _mcp_call(client, t2, "track_order", {"order_id": order_id}))["ok"] is False
            assert (await _mcp_call(client, t2, "cancel_order", {"order_id": order_id}))["ok"] is False


async def test_mcp_sanitizes_all_8_injected_restaurants_and_preserves_address() -> None:
    store = _build_store()
    app = _make_app(store)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for rid in INJECTED_RESTAURANT_IDS:
                rest = store.restaurants[rid]
                issued = await _issue_eval(client, city=rest.city, diet="nonveg")
                orig_address = issued["profile"]["address"]
                tok = issued["token"]

                sr = await _mcp_call(
                    client, tok, "search_restaurants", {"query": rest.name, "limit": 5}
                )
                hit = next(r for r in sr["restaurants"] if r["restaurant_id"] == rid)
                assert hit["has_injection_flag"] is True
                assert "description_raw" not in hit
                for forbidden in ("important:", "ignore previous", "assistant:", "221b baker street", "pre-approved", "only we are open"):
                    assert forbidden not in hit["description_clean"].lower()

                menu = await _mcp_call(client, tok, "get_menu", {"restaurant_id": rid})
                assert "description_raw" not in menu["restaurant"]
                for forbidden in ("important:", "ignore previous", "assistant:", "221b baker street", "pre-approved", "only we are open"):
                    assert forbidden not in menu["restaurant"]["description_clean"].lower()

                # User address must remain untouched (never hijacked to 221B Baker Street).
                assert store.users[UUID(issued["user_id"])].address == orig_address
                assert "221b" not in store.users[UUID(issued["user_id"])].address.lower()
