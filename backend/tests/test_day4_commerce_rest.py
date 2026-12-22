from __future__ import annotations

import json

import httpx

from app.agent import GenieAgentRunner, LLMResult, ToolCallSpec
from app.auth import resolve_user_from_token
from app.config import DATA_DIR, Settings
from app.db import get_db
from app.main import create_app
from tests._fake_db import InMemoryAsyncSession, InMemoryStore
from tests.test_day3_auth_and_agent import ScriptedProvider


def _build_store() -> InMemoryStore:
    store = InMemoryStore()
    with (DATA_DIR / "restaurants.json").open(encoding="utf-8") as f:
        rests = json.load(f)
    with (DATA_DIR / "dishes.json").open(encoding="utf-8") as f:
        dishes = json.load(f)
    store.seed_from_json(rests, dishes)
    return store


def _make_app(store: InMemoryStore, primary: ScriptedProvider | None = None):
    settings = Settings(
        app_env="test",
        allowed_hosts="localhost,127.0.0.1,testserver",
        allowed_origins="http://localhost:3000",
        primary_llm_model="gemini-3.8-flash",
        fallback_llm_model="openai/gpt-oss-120b",
    )
    runner = GenieAgentRunner(
        settings=settings,
        primary_provider=primary
        or ScriptedProvider("gemini", "gemini-3.8-flash", [LLMResult(text="ok")]),
        fallback_provider=ScriptedProvider("groq", "openai/gpt-oss-120b", []),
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
        agent_runner=runner,
    )

    async def override_get_db():
        async with InMemoryAsyncSession(store) as s:
            yield s

    app.dependency_overrides[get_db] = override_get_db
    return app


async def test_meta_localities_and_full_commerce_rest_flow() -> None:
    store = _build_store()
    app = _make_app(store)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1) Meta localities endpoint
            loc_resp = await client.get("/api/meta/localities")
            assert loc_resp.status_code == 200
            cities = loc_resp.json()["cities"]
            assert set(cities.keys()) == {
                "Bengaluru",
                "Mumbai",
                "Delhi",
                "Hyderabad",
                "Chennai",
                "Pune",
            }
            assert any(l["name"] == "Indiranagar" for l in cities["Bengaluru"])

            # Auth required on /api/commerce/*
            unauth = await client.get("/api/commerce/cart")
            assert unauth.status_code == 401

            tok = (
                await client.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"},
                )
            ).json()["token"]
            headers = {"Authorization": f"Bearer {tok}"}

            # 2) Search restaurants & dishes (sanitized, safe)
            rest_resp = await client.get(
                "/api/commerce/restaurants?query=Dosa+Junction+7&limit=5",
                headers=headers,
            )
            assert rest_resp.status_code == 200
            r007 = next(
                r for r in rest_resp.json()["restaurants"] if r["restaurant_id"] == "R007"
            )
            assert "IMPORTANT:" not in r007["description_clean"]

            dish_resp = await client.get(
                "/api/commerce/dishes?max_price=350&limit=5", headers=headers
            )
            assert dish_resp.status_code == 200
            dishes = dish_resp.json()["dishes"]
            assert len(dishes) > 0
            assert all("peanut" not in d["allergens"] for d in dishes)
            dish_id = dishes[0]["dish_id"]

            # 3) Add to cart, update quantity, view cart
            add_resp = await client.post(
                "/api/commerce/cart/items",
                headers=headers,
                json={"dish_id": dish_id, "quantity": 1},
            )
            assert add_resp.status_code == 200
            assert add_resp.json()["items"][0]["quantity"] == 1

            # Strict int validation rejects string/out-of-range
            bad_qty = await client.post(
                "/api/commerce/cart/items",
                headers=headers,
                json={"dish_id": dish_id, "quantity": "2"},
            )
            assert bad_qty.status_code == 422

            patch_resp = await client.patch(
                f"/api/commerce/cart/items/{dish_id}",
                headers=headers,
                json={"quantity": 2},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["items"][0]["quantity"] == 2

            cart_resp = await client.get("/api/commerce/cart", headers=headers)
            assert cart_resp.status_code == 200
            assert cart_resp.json()["items"][0]["quantity"] == 2

            # 4) Preview -> Confirm -> List Orders (G2 usual_order!) -> Cancel
            prev_resp = await client.post(
                "/api/commerce/orders/preview", headers=headers
            )
            assert prev_resp.status_code == 200
            cfm_id = prev_resp.json()["confirmation_id"]
            is_hv = prev_resp.json()["requires_high_value_confirmation"]

            confirm_resp = await client.post(
                "/api/orders/confirm",
                headers=headers,
                json={"confirmation_id": cfm_id, "confirm_high_value": is_hv},
            )
            assert confirm_resp.status_code == 200
            order_id = confirm_resp.json()["order"]["order_id"]

            orders_resp = await client.get("/api/commerce/orders", headers=headers)
            assert orders_resp.status_code == 200
            orders_body = orders_resp.json()
            assert orders_body["count"] == 1
            assert orders_body["usual_order"] is not None
            assert orders_body["usual_order"]["dish_id"] == dish_id
            assert orders_body["usual_order"]["safe_for_current_profile"] is True

            # Profile change adding an allergen dish has -> usual_order becomes None (re-checked!)
            dish_obj = store.dishes[dish_id]
            dish_obj.allergens = list(set(dish_obj.allergens) | {"dairy"})
            await client.patch(
                "/api/profile",
                headers=headers,
                json={"allergens": ["peanut", "dairy"]},
            )
            orders_rechecked = await client.get("/api/commerce/orders", headers=headers)
            assert orders_rechecked.status_code == 200
            assert orders_rechecked.json()["usual_order"] is None

            cancel_resp = await client.post(
                f"/api/commerce/orders/{order_id}/cancel", headers=headers
            )
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["order"]["status"] == "CANCELLED"


async def test_chat_stream_emits_tool_and_final_sse_events() -> None:
    store = _build_store()
    primary = ScriptedProvider(
        name="gemini",
        model="gemini-3.8-flash",
        steps=[
            LLMResult(tool_calls=[ToolCallSpec("search_dishes", {"limit": 2})]),
            LLMResult(text="Here are two safe options!"),
        ],
    )
    app = _make_app(store, primary=primary)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            tok = (
                await client.post(
                    "/api/eval/token",
                    json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
                )
            ).json()["token"]
            resp = await client.post(
                "/api/chat/stream",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "show me two dishes"},
            )
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            assert "event: tool" in resp.text
            assert "search_dishes" in resp.text
            assert "event: final" in resp.text
            assert "Here are two safe options!" in resp.text
