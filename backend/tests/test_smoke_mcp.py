from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import httpx
import pytest
from starlette.routing import Route

from app.auth import AuthenticatedUser, hash_token, user_to_principal
from app.config import Settings
from app.db import get_db
from app.main import create_app
from app.models import ApiToken, User
from app.schemas import get_city_centroids

MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


@dataclass
class FakeAsyncSession:
    fail_select_1: bool = False
    added: list[Any] = field(default_factory=list)
    users_by_token_hash: dict[str, User] = field(default_factory=dict)

    def add(self, obj: Any) -> None:
        if isinstance(obj, User) and obj.id is None:
            obj.id = uuid4()
        self.added.append(obj)
        if isinstance(obj, ApiToken):
            user = next(
                (o for o in self.added if isinstance(o, User) and o.id == obj.user_id),
                None,
            )
            if user is not None:
                self.users_by_token_hash[obj.token_hash] = user

    async def flush(self) -> None:
        for obj in self.added:
            if isinstance(obj, User) and obj.id is None:
                obj.id = uuid4()

    async def commit(self) -> None:
        return None

    async def execute(self, stmt: Any) -> Any:
        if self.fail_select_1 and str(stmt).strip().upper() == "SELECT 1":
            raise ConnectionError("db unreachable")
        return None

    def resolve_token(self, raw_token: str) -> AuthenticatedUser | None:
        user = self.users_by_token_hash.get(hash_token(raw_token))
        return user_to_principal(user) if user is not None else None


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        allowed_hosts="localhost,127.0.0.1,testserver",
        allowed_origins="http://localhost:3000",
    )


@pytest.fixture
def fake_db() -> FakeAsyncSession:
    return FakeAsyncSession()


@pytest.fixture
def app(test_settings: Settings, fake_db: FakeAsyncSession):
    async def resolver(raw_token: str) -> AuthenticatedUser | None:
        return fake_db.resolve_token(raw_token)

    application = create_app(settings=test_settings, token_resolver=resolver)

    async def override_get_db():
        yield fake_db

    application.dependency_overrides[get_db] = override_get_db
    return application


async def _issue_token(client: httpx.AsyncClient, **overrides: Any) -> dict[str, Any]:
    body = {
        "diet": "non-veg",
        "allergens": ["peanuts"],
        "city": "Bengaluru",
        **overrides,
    }
    resp = await client.post("/api/eval/token", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_health_and_ready(app, fake_db: FakeAsyncSession) -> None:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}

            ready_ok = await client.get("/ready")
            assert ready_ok.status_code == 200
            assert ready_ok.json()["status"] == "ready"

            fake_db.fail_select_1 = True
            ready_fail = await client.get("/ready")
            assert ready_fail.status_code == 503
            assert ready_fail.json()["status"] == "not_ready"


async def test_eval_token_normalization_defaults_and_hashing(
    app, fake_db: FakeAsyncSession
) -> None:
    centroids = get_city_centroids()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            data = await _issue_token(
                client,
                diet="Non-Veg",
                allergens=["peanuts", "nuts", "fish", "मूंगफली"],
                city="bangalore",
            )
            assert data["token"].startswith("twg_")
            assert data["profile"]["diet"] == "nonveg"
            assert data["profile"]["city"] == "Bengaluru"
            assert data["profile"]["budget"] == 500
            assert set(data["profile"]["allergens"]) == {"peanut", "tree_nut", "fish"}
            assert (data["profile"]["lat"], data["profile"]["lng"]) == centroids["Bengaluru"]

            # Raw token must NEVER be stored; only its SHA-256 hex digest.
            stored_tokens = [o for o in fake_db.added if isinstance(o, ApiToken)]
            assert len(stored_tokens) == 1
            assert stored_tokens[0].token_hash == hash_token(data["token"])
            assert stored_tokens[0].token_hash != data["token"]


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"diet": "keto", "allergens": [], "city": "Bengaluru"},
        {"diet": "veg", "allergens": ["sesame"], "city": "Bengaluru"},
        {"diet": "veg", "allergens": [], "city": "Kolkata"},
        {"diet": "veg", "allergens": [], "city": "Pune", "budget": 0},
    ],
)
async def test_eval_token_rejects_unknown_values_with_422(
    app, bad_payload: dict[str, Any]
) -> None:
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post("/api/eval/token", json=bad_payload)
            assert resp.status_code == 422


async def test_mcp_bearer_auth_json_response_and_no_well_known(app) -> None:
    mcp_routes = [
        r.path for r in app.state.mcp_app.routes if isinstance(r, Route)
    ]
    assert not any(".well-known" in path for path in mcp_routes)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # No OAuth discovery routes mounted.
            for well_known in (
                "/.well-known/oauth-protected-resource",
                "/.well-known/oauth-authorization-server",
            ):
                wk = await client.get(well_known)
                assert wk.status_code == 404

            # Missing token -> 401 without resource_metadata.
            init_payload = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "smoke-test", "version": "0.1.0"},
                },
            }
            missing = await client.post("/mcp", headers=MCP_HEADERS, json=init_payload)
            assert missing.status_code == 401
            assert "resource_metadata" not in missing.headers.get("www-authenticate", "")

            # Invalid token -> 401 without resource_metadata.
            bad = await client.post(
                "/mcp",
                headers={**MCP_HEADERS, "Authorization": "Bearer twg_invalid_token"},
                json=init_payload,
            )
            assert bad.status_code == 401
            assert "resource_metadata" not in bad.headers.get("www-authenticate", "")

            # Unauthenticated unknown arg -> still 401 (auth runs first).
            unauth_unknown = await client.post(
                "/mcp",
                headers=MCP_HEADERS,
                json={
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "ping", "arguments": {"qty": 10}},
                },
            )
            assert unauth_unknown.status_code == 401

            # Issue real eval token and call /mcp with valid Bearer auth.
            issued = await _issue_token(client)
            auth_headers = {
                **MCP_HEADERS,
                "Authorization": f"Bearer {issued['token']}",
            }

            # Initialize succeeds with plain JSON (no 307 redirect, no SSE framing).
            init_resp = await client.post(
                "/mcp", headers=auth_headers, json=init_payload, follow_redirects=False
            )
            assert init_resp.status_code == 200
            assert init_resp.headers["content-type"].startswith("application/json")
            init_json = init_resp.json()
            assert init_json["result"]["serverInfo"]["name"] == "twiggy-genie-mcp"

            # Valid tools/call returns plain JSON with authenticated user context.
            call_resp = await client.post(
                "/mcp",
                headers=auth_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "ping", "arguments": {"message": "hello"}},
                },
            )
            assert call_resp.status_code == 200
            assert call_resp.headers["content-type"].startswith("application/json")
            call_json = call_resp.json()
            assert "result" in call_json
            assert not call_json["result"].get("isError", False)
            content_text = call_json["result"]["content"][0]["text"]
            assert "hello" in content_text
            assert issued["user_id"] in content_text

            # Unknown argument on tools/call -> JSON-RPC -32602 naming the unknown key.
            bad_arg_resp = await client.post(
                "/mcp",
                headers=auth_headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "ping", "arguments": {"message": "ok", "qty": 10}},
                },
            )
            assert bad_arg_resp.status_code == 200
            assert bad_arg_resp.headers["content-type"].startswith("application/json")
            err_json = bad_arg_resp.json()
            assert err_json["id"] == 3
            assert err_json["error"]["code"] == -32602
            assert "qty" in err_json["error"]["message"]

            # TransportSecuritySettings rejects foreign Host (421) and Origin (403).
            bad_host = await client.post(
                "/mcp",
                headers={**auth_headers, "Host": "evil.example.com"},
                json=init_payload,
            )
            assert bad_host.status_code == 421

            bad_origin = await client.post(
                "/mcp",
                headers={**auth_headers, "Origin": "https://evil.example.com"},
                json=init_payload,
            )
            assert bad_origin.status_code == 403
