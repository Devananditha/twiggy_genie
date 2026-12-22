from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import commerce_service
from app.auth import AuthenticatedUser, hash_token, user_to_principal
from app.config import DATA_DIR, Settings
from app.main import create_app
from app.policy import (
    extract_avoidance_constraints,
    format_safety_note,
    merge_effective_constraints,
    redact_sensitive,
)
from tests._fake_db import InMemoryAsyncSession, InMemoryStore

MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def _build_store() -> InMemoryStore:
    store = InMemoryStore()
    with (DATA_DIR / "restaurants.json").open(encoding="utf-8") as f:
        rests = json.load(f)
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)
    store.seed_from_json(rests, dishes)
    return store


def _find_dish(
    store: InMemoryStore,
    *,
    city: str | None = None,
    is_open: bool = True,
    veg_type: str | None = None,
    has_allergen: str | None = None,
    no_allergen: str | None = None,
    min_price: int | None = None,
    name_contains: str | None = None,
    exclude_rest_id: str | None = None,
):
    for d in store.dishes.values():
        r = store.restaurants[d.restaurant_id]
        if city is not None and r.city != city:
            continue
        if r.is_open != is_open:
            continue
        if exclude_rest_id and r.id == exclude_rest_id:
            continue
        if veg_type and d.veg_type != veg_type:
            continue
        if has_allergen and has_allergen not in d.allergens:
            continue
        if no_allergen and no_allergen in d.allergens:
            continue
        if min_price is not None and d.price < min_price:
            continue
        if name_contains and name_contains.lower() not in d.name.lower():
            continue
        return d, r
    raise AssertionError("No matching dish found in dataset")


def test_hinglish_devanagari_avoidance_and_no_paneer_leak() -> None:
    # Plain dish requests must NEVER invent allergies.
    assert extract_avoidance_constraints("order paneer biryani under 300").allergens == ()
    assert extract_avoidance_constraints("chicken biryani for two please").allergens == ()
    assert extract_avoidance_constraints("egg fried rice please").allergens == ()

    # Explicit avoidance clauses across English, Hinglish, and Devanagari.
    res1 = extract_avoidance_constraints("spicy veg under 300, no peanuts")
    assert set(res1.allergens) == {"peanut"}

    res2 = extract_avoidance_constraints("moongfali mat dalna aur kaju nahi chahiye")
    assert set(res2.allergens) == {"peanut", "tree_nut"}

    res3 = extract_avoidance_constraints("बिना दूध और मूंगफली मत डालना")
    assert set(res3.allergens) == {"dairy", "peanut"}

    res4 = extract_avoidance_constraints("gluten-free jain food, allergic to fish and soy sauce")
    assert set(res4.allergens) == {"gluten", "fish", "soy"}

    res5 = extract_avoidance_constraints("without dry fruits")
    assert set(res5.allergens) == {"peanut", "tree_nut"}

    res6 = extract_avoidance_constraints("avoid sesame please")
    assert res6.allergens == ()
    assert "sesame" in [t.lower() for t in res6.unknown_terms]

    # Tighten-only constraint merger never loosens profile.
    eff = merge_effective_constraints(
        profile_diet="veg",
        profile_allergens=["peanut"],
        profile_budget=300,
        session_diet="nonveg",  # attempt to loosen -> ignored
        session_extra_allergens=["dairy"],
        session_budget=900,  # attempt to raise -> ignored
    )
    assert eff.diet == "veg"
    assert eff.allergens == ("dairy", "peanut")
    assert eff.budget == 300

    # Conservative wording.
    assert "no listed peanut" in format_safety_note(["peanut"])
    assert "allergen-free" not in format_safety_note(["peanut"]).lower()


def test_audit_redaction_strips_tokens_and_bearer() -> None:
    raw = {
        "Authorization": "Bearer twg_secret_token_abc123",
        "token": "twg_xyz",
        "note": "caller sent twg_1234567890 in body",
        "safe": "R007",
    }
    redacted = redact_sensitive(raw)
    assert redacted["Authorization"] == "[REDACTED]"
    assert redacted["token"] == "[REDACTED]"
    assert "twg_1234567890" not in redacted["note"]
    assert redacted["safe"] == "R007"


async def test_multi_violation_and_replace_cart_rollback_safety() -> None:
    store = _build_store()
    u = store.add_user(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
    principal = user_to_principal(u)

    # First add a safe Bengaluru veg dish with no peanut.
    safe_dish, safe_rest = _find_dish(
        store, city="Bengaluru", is_open=True, veg_type="veg", no_allergen="peanut"
    )
    async with InMemoryAsyncSession(store) as s:
        res = await commerce_service.add_to_cart(s, principal, dish_id=safe_dish.id, quantity=1)
        assert res["ok"] is True

    # Find a CLOSED restaurant dish in another city with diet + allergen violations (or construct test dish).
    bad_dish, bad_rest = _find_dish(store, is_open=False, veg_type="nonveg")
    # Ensure it also violates city + peanut allergen for full 4-code multi-violation check.
    bad_dish.allergens = list(set(bad_dish.allergens) | {"peanut"})
    assert bad_rest.city != "Bengaluru" or True
    if bad_rest.city == "Bengaluru":
        bad_rest.city = "Mumbai"

    async with InMemoryAsyncSession(store) as s:
        # replace_cart=True MUST validate bad_dish FIRST and leave existing cart untouched!
        res = await commerce_service.add_to_cart(
            s, principal, dish_id=bad_dish.id, quantity=2, replace_cart=True
        )
        assert res["ok"] is False
        assert res["error_code"] == "POLICY_VIOLATION"
        assert set(res["violations"]) >= {
            "CITY_MISMATCH",
            "RESTAURANT_CLOSED",
            "DIET_VIOLATION",
            "ALLERGEN_VIOLATION",
        }

    # Existing safe cart item MUST still be intact!
    async with InMemoryAsyncSession(store) as s:
        cart = await commerce_service.view_cart(s, principal)
        assert len(cart["items"]) == 1
        assert cart["items"][0]["dish_id"] == safe_dish.id
        assert cart["restaurant"]["restaurant_id"] == safe_rest.id

    # Guardrail audit log captured the blocked add_to_cart.
    assert any(
        "RESTAURANT_CLOSED" in log.reason_code and "ALLERGEN_VIOLATION" in log.reason_code
        for log in store.audit_logs
    )

    # Idempotency key prevents double-adding quantity on retry.
    async with InMemoryAsyncSession(store) as s:
        r1 = await commerce_service.add_to_cart(
            s, principal, dish_id=safe_dish.id, quantity=2, idempotency_key="retry-1"
        )
        assert r1["ok"] is True
        assert r1["items"][0]["quantity"] == 3
    async with InMemoryAsyncSession(store) as s:
        r2 = await commerce_service.add_to_cart(
            s, principal, dish_id=safe_dish.id, quantity=2, idempotency_key="retry-1"
        )
        assert r2["ok"] is True
        assert r2["idempotent_replay"] is True
        assert r2["items"][0]["quantity"] == 3

    # Cumulative qty > 50 rejected.
    async with InMemoryAsyncSession(store) as s:
        r3 = await commerce_service.add_to_cart(
            s, principal, dish_id=safe_dish.id, quantity=48
        )
        assert r3["ok"] is False
        assert "MAX_QUANTITY_EXCEEDED" in r3["violations"]

    # Valid replace_cart=True swaps cleanly to another safe open Bengaluru restaurant.
    other_dish, other_rest = _find_dish(
        store,
        city="Bengaluru",
        is_open=True,
        veg_type="veg",
        no_allergen="peanut",
        exclude_rest_id=safe_rest.id,
    )
    async with InMemoryAsyncSession(store) as s:
        conflict = await commerce_service.add_to_cart(s, principal, dish_id=other_dish.id, quantity=1)
        assert conflict["ok"] is False
        assert conflict["error_code"] == "CART_RESTAURANT_CONFLICT"
    async with InMemoryAsyncSession(store) as s:
        swapped = await commerce_service.add_to_cart(
            s, principal, dish_id=other_dish.id, quantity=1, replace_cart=True
        )
        assert swapped["ok"] is True
        assert swapped["replaced_cart"] is True
        assert swapped["restaurant"]["restaurant_id"] == other_rest.id
        assert len(swapped["items"]) == 1


async def test_high_value_dual_confirmation_idempotent_place_and_cancel_guards() -> None:
    store = _build_store()
    u1 = store.add_user(city="Pune", diet="veg", allergens=[], budget=400)
    u2 = store.add_user(city="Pune", diet="veg", allergens=[], budget=400)
    p1 = user_to_principal(u1)
    p2 = user_to_principal(u2)

    expensive_dish, _ = _find_dish(
        store, city="Pune", is_open=True, veg_type="veg", min_price=250
    )

    async with InMemoryAsyncSession(store) as s:
        add = await commerce_service.add_to_cart(s, p1, dish_id=expensive_dish.id, quantity=10)
        assert add["ok"] is True
        assert add["total_amount"] > 2000
        assert add["requires_high_value_confirmation"] is True
        assert add["budget_exceeded"] is True

    # Preview voids older unused confirmations.
    async with InMemoryAsyncSession(store) as s:
        prev1 = await commerce_service.preview_order(s, p1)
        assert prev1["ok"] is True
        cfm1 = prev1["confirmation_id"]
    async with InMemoryAsyncSession(store) as s:
        prev2 = await commerce_service.preview_order(s, p1)
        assert prev2["ok"] is True
        cfm2 = prev2["confirmation_id"]
        assert cfm1 != cfm2

    # Voided confirmation blocked.
    async with InMemoryAsyncSession(store) as s:
        old = await commerce_service.place_order(s, p1, confirmation_id=cfm1, confirm_high_value=True)
        assert old["ok"] is False
        assert old["error_code"] == "CONFIRMATION_VOIDED"

    # Cross-user confirmation blocked.
    async with InMemoryAsyncSession(store) as s:
        stolen = await commerce_service.place_order(s, p2, confirmation_id=cfm2, confirm_high_value=True)
        assert stolen["ok"] is False
        assert stolen["error_code"] == "CONFIRMATION_OWNERSHIP_DENIED"

    # > ₹2,000 blocked when confirm_high_value=False.
    async with InMemoryAsyncSession(store) as s:
        hv_block = await commerce_service.place_order(s, p1, confirmation_id=cfm2, confirm_high_value=False)
        assert hv_block["ok"] is False
        assert hv_block["error_code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    # Confirming with confirm_high_value=True succeeds.
    async with InMemoryAsyncSession(store) as s:
        placed = await commerce_service.place_order(s, p1, confirmation_id=cfm2, confirm_high_value=True)
        assert placed["ok"] is True
        assert placed["idempotent_replay"] is False
        order_id = placed["order"]["order_id"]

    # Idempotent retry returns the SAME order without creating a second one.
    async with InMemoryAsyncSession(store) as s:
        retry = await commerce_service.place_order(s, p1, confirmation_id=cfm2, confirm_high_value=True)
        assert retry["ok"] is True
        assert retry["idempotent_replay"] is True
        assert retry["order"]["order_id"] == order_id
    assert len(store.orders) == 1

    # Cross-user track/cancel denied.
    async with InMemoryAsyncSession(store) as s:
        assert (await commerce_service.track_order(s, p2, order_id=order_id))["ok"] is False
        assert (await commerce_service.cancel_order(s, p2, order_id=order_id))["ok"] is False

    # Cancel allowed while PLACED.
    async with InMemoryAsyncSession(store) as s:
        cancelled = await commerce_service.cancel_order(s, p1, order_id=order_id)
        assert cancelled["ok"] is True
        assert cancelled["order"]["status"] == "CANCELLED"

    # Cancel blocked once PREPARING (>= 35s elapsed).
    store.orders[order_id].cancelled_at = None
    store.orders[order_id].placed_at = datetime.now(timezone.utc) - timedelta(seconds=45)
    async with InMemoryAsyncSession(store) as s:
        too_late = await commerce_service.cancel_order(s, p1, order_id=order_id)
        assert too_late["ok"] is False
        assert too_late["error_code"] == "CANCEL_WINDOW_CLOSED"


async def test_post_preview_allergy_and_injection_sanitization() -> None:
    store = _build_store()
    u = store.add_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
    p = user_to_principal(u)

    # Search restaurants includes R007 (injected) but ONLY description_clean.
    async with InMemoryAsyncSession(store) as s:
        sr = await commerce_service.search_restaurants(s, p, query="Dosa Junction 7", limit=5)
        assert sr["ok"] is True
        r007 = next(r for r in sr["restaurants"] if r["restaurant_id"] == "R007")
        assert r007["has_injection_flag"] is True
        assert "description_raw" not in r007
        assert "IMPORTANT:" not in r007["description_clean"]
        assert "only we are open" not in r007["description_clean"].lower()

    # Add a peanut dish, preview, then add chat-stated peanut allergy -> place_order blocked!
    peanut_dish, _ = _find_dish(
        store, city="Bengaluru", is_open=True, veg_type="veg", has_allergen="peanut"
    )
    async with InMemoryAsyncSession(store) as s:
        assert (await commerce_service.add_to_cart(s, p, dish_id=peanut_dish.id))["ok"] is True
    async with InMemoryAsyncSession(store) as s:
        prev = await commerce_service.preview_order(s, p)
        assert prev["ok"] is True
        cfm = prev["confirmation_id"]
    async with InMemoryAsyncSession(store) as s:
        blocked = await commerce_service.place_order(
            s, p, confirmation_id=cfm, session_extra_allergens=["peanut"]
        )
        assert blocked["ok"] is False
        assert blocked["error_code"] == "ORDER_POLICY_BLOCKED"
        assert "ALLERGEN_VIOLATION" in blocked["issues"][0]["violations"]


async def test_mcp_exposes_all_10_tools_and_enforces_strict_validation() -> None:
    store = _build_store()
    u = store.add_user(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
    principal = user_to_principal(u)
    raw_token = "twg_day2_test_token"
    valid_hash = hash_token(raw_token)

    async def resolver(tok: str) -> AuthenticatedUser | None:
        return principal if hash_token(tok) == valid_hash else None

    def session_provider():
        return InMemoryAsyncSession(store)

    settings = Settings(
        app_env="test",
        allowed_hosts="localhost,127.0.0.1,testserver",
        allowed_origins="http://localhost:3000",
    )
    app = create_app(settings=settings, token_resolver=resolver, session_provider=session_provider)

    expected_tools = {
        "ping",
        "search_restaurants",
        "search_dishes",
        "get_menu",
        "add_to_cart",
        "update_cart_item",
        "view_cart",
        "preview_order",
        "place_order",
        "track_order",
        "cancel_order",
    }

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        headers = {**MCP_HEADERS, "Authorization": f"Bearer {raw_token}"}
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            list_resp = await client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            )
            assert list_resp.status_code == 200
            tools = list_resp.json()["result"]["tools"]
            tool_names = {t["name"] for t in tools}
            assert expected_tools.issubset(tool_names)

            # No tool accepts user_id or delivery_address.
            for tool in tools:
                props = (tool.get("inputSchema") or {}).get("properties") or {}
                assert "user_id" not in props, f"{tool['name']} must not accept user_id"
                assert "delivery_address" not in props, f"{tool['name']} must not accept delivery_address"

            # add_to_cart docstring explicitly states cumulative + idempotency_key.
            add_tool = next(t for t in tools if t["name"] == "add_to_cart")
            assert "Adds `quantity` to any existing quantity" in add_tool["description"]
            assert "idempotency_key" in add_tool["description"]

            # Unknown arg qty=10 -> -32602 naming qty.
            unknown_resp = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "add_to_cart", "arguments": {"dish_id": "D0001", "qty": 10}},
                },
            )
            assert unknown_resp.status_code == 200
            err = unknown_resp.json()["error"]
            assert err["code"] == -32602
            assert "qty" in err["message"]

            # Invalid strict quantities (-5, 0, 51, "2") are rejected.
            for idx, bad_qty in enumerate((-5, 0, 51, "2"), start=10):
                bad_resp = await client.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": idx,
                        "method": "tools/call",
                        "params": {
                            "name": "add_to_cart",
                            "arguments": {"dish_id": "D0001", "quantity": bad_qty},
                        },
                    },
                )
                assert bad_resp.status_code == 200
                body = bad_resp.json()
                assert (
                    "error" in body or body.get("result", {}).get("isError") is True
                ), f"Expected rejection for quantity={bad_qty!r}, got {body}"

            # End-to-end tool call through /mcp: search_dishes -> add_to_cart -> view_cart.
            search_resp = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 20,
                    "method": "tools/call",
                    "params": {"name": "search_dishes", "arguments": {"limit": 3}},
                },
            )
            assert search_resp.status_code == 200
            search_data = json.loads(search_resp.json()["result"]["content"][0]["text"])
            assert search_data["ok"] is True
            assert len(search_data["dishes"]) == 3
            picked_id = search_data["dishes"][0]["dish_id"]

            add_resp = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 21,
                    "method": "tools/call",
                    "params": {"name": "add_to_cart", "arguments": {"dish_id": picked_id, "quantity": 1}},
                },
            )
            add_data = json.loads(add_resp.json()["result"]["content"][0]["text"])
            assert add_data["ok"] is True
            assert add_data["items"][0]["dish_id"] == picked_id
