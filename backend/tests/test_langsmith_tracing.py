from __future__ import annotations

import json
import sys
import types
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from app.agent import GenieAgentRunner, LLMProviderError, LLMResult, ToolCallSpec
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


def _make_app(
    store: InMemoryStore,
    *,
    tracing_enabled: bool = False,
    api_key: str = "",
    primary: ScriptedProvider | None = None,
    fallback: ScriptedProvider | None = None,
):
    settings = Settings(
        app_env="test",
        allowed_hosts="localhost,127.0.0.1,testserver",
        allowed_origins="http://localhost:3000",
        langchain_tracing_v2=tracing_enabled,
        langchain_api_key=api_key,
        langchain_project="twiggy-genie-test",
    )
    runner = GenieAgentRunner(
        settings=settings,
        primary_provider=primary
        or ScriptedProvider("gemini", "gemini-3.8-flash", [LLMResult(text="hello")]),
        fallback_provider=fallback
        or ScriptedProvider("groq", "openai/gpt-oss-120b", [LLMResult(text="fallback ok")]),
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


async def test_chat_tracing_disabled_returns_null_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _build_store()
    app = _make_app(store, tracing_enabled=False, api_key="")

    called = False

    def _fail_if_called(*args: Any, **kwargs: Any):
        nonlocal called
        called = True
        raise AssertionError("LangSmith should not be invoked when disabled")

    monkeypatch.setattr("app.agent._record_langsmith_turn", _fail_if_called)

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
                "/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "something nice"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["trace_id"] is None
            assert body["trace_url"] is None
            assert called is False


async def test_chat_tracing_enabled_records_sanitized_trace_and_failover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured_runs: list[dict[str, Any]] = []

    @dataclass
    class FakeRunTree:
        name: str
        run_type: str
        inputs: dict[str, Any]
        project_name: str = "twiggy-genie-test"
        extra: dict[str, Any] = field(default_factory=dict)
        client: Any = None
        id: str = "11111111-2222-3333-4444-555555555555"
        outputs: dict[str, Any] | None = None
        children: list[FakeRunTree] = field(default_factory=list)

        def post(self) -> None:
            captured_runs.append(
                {
                    "name": self.name,
                    "run_type": self.run_type,
                    "inputs": self.inputs,
                    "extra": self.extra,
                    "project_name": self.project_name,
                }
            )

        def create_child(self, *, name: str, run_type: str, inputs: dict[str, Any]) -> FakeRunTree:
            child = FakeRunTree(
                name=name,
                run_type=run_type,
                inputs=inputs,
                id=f"child-{len(self.children)}",
            )
            self.children.append(child)
            return child

        def end(self, *, outputs: dict[str, Any]) -> None:
            self.outputs = outputs

        def patch(self) -> None:
            return None

        def get_url(self) -> str:
            return f"https://smith.langchain.com/o/test/projects/p/twiggy/r/{self.id}"

    class FakeClient:
        def __init__(self, api_key: str) -> None:
            self.api_key = api_key

    fake_ls = types.ModuleType("langsmith")
    fake_ls.Client = FakeClient  # type: ignore[attr-defined]
    fake_rt = types.ModuleType("langsmith.run_trees")
    fake_rt.RunTree = FakeRunTree  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "langsmith", fake_ls)
    monkeypatch.setitem(sys.modules, "langsmith.run_trees", fake_rt)

    store = _build_store()
    primary = ScriptedProvider(
        "gemini", "gemini-3.8-flash", [LLMProviderError("429", status_code=429)]
    )
    fallback = ScriptedProvider(
        "groq",
        "openai/gpt-oss-120b",
        [
            LLMResult(tool_calls=[ToolCallSpec("search_dishes", {"limit": 1})]),
            LLMResult(text="Found one safe dish."),
        ],
    )
    app = _make_app(
        store,
        tracing_enabled=True,
        api_key="lsv2_test_key_only",
        primary=primary,
        fallback=fallback,
    )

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
                "/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": f"show a dish (debug token {tok})"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["trace_id"] == "11111111-2222-3333-4444-555555555555"
            assert body["trace_url"].startswith("https://smith.langchain.com/")
            assert body["failover_used"] is True

            # Verify root + tool span captured, metadata tracks failover, and raw twg_ token redacted!
            root_run = next(r for r in captured_runs if r["name"] == "twiggy_genie.chat_turn")
            assert root_run["extra"]["metadata"]["failover_used"] is True
            assert root_run["extra"]["metadata"]["provider_used"] == "groq"
            assert tok not in json.dumps(captured_runs)
            assert any(r["name"] == "search_dishes" and r["run_type"] == "tool" for r in captured_runs)

            # SSE /api/chat/stream final event also includes trace_id/trace_url.
            sse = await client.post(
                "/api/chat/stream",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "hi"},
            )
            assert sse.status_code == 200
            assert "11111111-2222-3333-4444-555555555555" in sse.text
            assert "https://smith.langchain.com/" in sse.text


async def test_chat_survives_unreachable_langsmith(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: Any, **kwargs: Any):
        raise RuntimeError("LangSmith unreachable")

    fake_ls = types.ModuleType("langsmith")
    fake_ls.Client = _boom  # type: ignore[attr-defined]
    fake_rt = types.ModuleType("langsmith.run_trees")
    fake_rt.RunTree = _boom  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "langsmith", fake_ls)
    monkeypatch.setitem(sys.modules, "langsmith.run_trees", fake_rt)

    store = _build_store()
    app = _make_app(store, tracing_enabled=True, api_key="lsv2_test_key_only")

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
                "/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "hello"},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["trace_id"] is None
            assert body["trace_url"] is None
