from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.middleware.bearer_auth import RequireAuthMiddleware
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import (
    TransportSecurityMiddleware,
    TransportSecuritySettings,
)
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import commerce_service
from app.auth import AuthenticatedUser, resolve_user_from_token
from app.config import Settings
from app.db import get_session_factory

TokenResolver = Callable[[str], Awaitable[AuthenticatedUser | None]]
SessionProvider = Callable[[], AbstractAsyncContextManager[AsyncSession]]


async def default_token_resolver(raw_token: str) -> AuthenticatedUser | None:
    factory = get_session_factory()
    async with factory() as session:
        return await resolve_user_from_token(session, raw_token)


def default_session_provider() -> AbstractAsyncContextManager[AsyncSession]:
    factory = get_session_factory()
    return factory()


class TwiggyTokenVerifier(TokenVerifier):
    """Verify opaque Bearer tokens against PostgreSQL api_tokens (SHA-256)."""

    def __init__(self, resolver: TokenResolver | None = None) -> None:
        self._resolver = resolver or default_token_resolver

    async def verify_token(self, token: str) -> AccessToken | None:
        principal = await self._resolver(token)
        if principal is None:
            return None
        return AccessToken(
            token=token,
            client_id=str(principal.id),
            subject=str(principal.id),
            scopes=["mcp"],
            claims={
                "user_id": str(principal.id),
                "name": principal.name,
                "city": principal.city,
                "locality": principal.locality,
                "address": principal.address,
                "lat": principal.lat,
                "lng": principal.lng,
                "diet": principal.diet,
                "allergens": list(principal.allergens),
                "default_budget": principal.default_budget,
                "is_eval_user": principal.is_eval_user,
            },
        )


def _current_user_from_context() -> AuthenticatedUser:
    token = get_access_token()
    if token is None or not token.claims or not token.claims.get("user_id"):
        raise PermissionError("Authentication required")
    c = token.claims
    return AuthenticatedUser(
        id=UUID(c["user_id"]),
        name=c.get("name", "Twiggy User"),
        city=c["city"],
        locality=c.get("locality", "City Center"),
        address=c.get("address", f"City Center, {c['city']}"),
        lat=float(c.get("lat", 0.0)),
        lng=float(c.get("lng", 0.0)),
        diet=c["diet"],
        allergens=tuple(c.get("allergens") or ()),
        default_budget=int(c.get("default_budget", 500)),
        is_eval_user=bool(c.get("is_eval_user", False)),
    )


def _get_registered_tool_params(mcp_server: MCPServer) -> dict[str, frozenset[str]]:
    tool_map: dict[str, frozenset[str]] = {}
    for tool in mcp_server._tool_manager.list_tools():
        props = (tool.parameters or {}).get("properties") or {}
        tool_map[tool.name] = frozenset(props.keys())
    return tool_map


def _jsonrpc_invalid_params(req_id: Any, message: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": -32602,
            "message": message,
        },
    }


def _find_unknown_args_error(
    payload: Any, tool_params: dict[str, frozenset[str]]
) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("method") != "tools/call":
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    tool_name = params.get("name")
    if not isinstance(tool_name, str) or tool_name not in tool_params:
        return None
    arguments = params.get("arguments")
    if arguments is None:
        return None
    if not isinstance(arguments, dict):
        return _jsonrpc_invalid_params(
            payload.get("id"),
            f"Invalid params: arguments for tool '{tool_name}' must be an object",
        )
    allowed = tool_params[tool_name]
    unknown = sorted(set(arguments.keys()) - allowed)
    if unknown:
        return _jsonrpc_invalid_params(
            payload.get("id"),
            f"Invalid params: unknown argument(s) for tool '{tool_name}': {', '.join(unknown)}",
        )
    return None


class UnknownArgsRejectionMiddleware:
    """Reject unknown tools/call arguments with JSON-RPC -32602 before mcp==2.4.0 strips them."""

    def __init__(
        self,
        app: ASGIApp,
        mcp_server: MCPServer,
        transport_security: TransportSecuritySettings,
    ) -> None:
        self.app = app
        self._mcp_server = mcp_server
        self._security = TransportSecurityMiddleware(transport_security)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") != "POST":
            await self.app(scope, receive, send)
            return

        # Enforce transport security (Content-Type / Host / Origin) before parsing body.
        request = Request(scope, receive)
        sec_error = await self._security.validate_request(request, is_post=True)
        if sec_error is not None:
            await sec_error(scope, receive, send)
            return

        body = await self._read_body(receive)
        if body:
            try:
                parsed = json.loads(body)
            except (UnicodeDecodeError, json.JSONDecodeError):
                parsed = None

            if parsed is not None:
                tool_params = _get_registered_tool_params(self._mcp_server)
                error_response = self._check_payload(parsed, tool_params)
                if error_response is not None:
                    await self._send_json(send, 200, error_response)
                    return

        await self.app(scope, self._replay_body(body), send)

    def _check_payload(
        self, parsed: Any, tool_params: dict[str, frozenset[str]]
    ) -> dict[str, Any] | list[dict[str, Any]] | None:
        if isinstance(parsed, dict):
            return _find_unknown_args_error(parsed, tool_params)
        if isinstance(parsed, list):
            errors = [
                err
                for item in parsed
                if (err := _find_unknown_args_error(item, tool_params)) is not None
            ]
            if errors:
                return errors[0] if len(errors) == 1 else errors
        return None

    @staticmethod
    async def _read_body(receive: Receive) -> bytes:
        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                break
            chunk = message.get("body", b"")
            if chunk:
                chunks.append(chunk)
            if not message.get("more_body", False):
                break
        return b"".join(chunks)

    @staticmethod
    def _replay_body(body: bytes) -> Receive:
        sent = False

        async def _receive() -> Message:
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return {"type": "http.disconnect"}

        return _receive

    @staticmethod
    async def _send_json(send: Send, status: int, payload: Any) -> None:
        data = json.dumps(payload).encode("utf-8")
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(data)).encode("ascii")),
                ],
            }
        )
        await send({"type": "http.response.body", "body": data})


def build_mcp_server(
    settings: Settings,
    token_resolver: TokenResolver | None = None,
    session_provider: SessionProvider | None = None,
) -> tuple[MCPServer, Starlette]:
    """Create the Bearer-authenticated stateless Streamable HTTP MCP server."""
    verifier = TwiggyTokenVerifier(resolver=token_resolver)
    issuer_url = (settings.mcp_issuer_url or "").strip() or "http://localhost:8000"
    auth_settings = AuthSettings(
        issuer_url=issuer_url,
        resource_server_url=None,
    )
    get_session = session_provider or default_session_provider

    mcp_server = MCPServer(
        name="twiggy-genie-mcp",
        title="Twiggy Genie MCP Server",
        description="Remote Streamable HTTP MCP server for Twiggy Genie.",
        token_verifier=verifier,
        auth=auth_settings,
    )

    @mcp_server.tool()
    def ping(message: str = "pong") -> dict[str, Any]:
        """Verify MCP transport connectivity and authenticated user context."""
        token = get_access_token()
        claims = (token.claims if token else None) or {}
        return {
            "ok": True,
            "echo": message,
            "user_id": claims.get("user_id"),
            "city": claims.get("city"),
        }

    @mcp_server.tool()
    async def search_restaurants(
        query: str | None = None,
        cuisine: str | None = None,
        max_price_band: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None,
        min_rating: float | None = None,
        max_eta_minutes: Annotated[int, Field(strict=True, ge=1)] | None = None,
        include_closed: bool = False,
        limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 10,
    ) -> dict[str, Any]:
        """Search restaurants in the authenticated user's city. Returns sanitized descriptions only."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.search_restaurants(
                session,
                user,
                query=query,
                cuisine=cuisine,
                max_price_band=max_price_band,
                min_rating=min_rating,
                max_eta_minutes=max_eta_minutes,
                include_closed=include_closed,
                limit=limit,
                source="mcp",
            )

    @mcp_server.tool()
    async def search_dishes(
        query: str | None = None,
        cuisine: str | None = None,
        restaurant_id: str | None = None,
        max_price: Annotated[int, Field(strict=True, ge=1)] | None = None,
        min_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None,
        max_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None,
        max_eta_minutes: Annotated[int, Field(strict=True, ge=1)] | None = None,
        min_rating: float | None = None,
        sort_by: Literal["rating", "price", "eta"] = "rating",
        limit: Annotated[int, Field(strict=True, ge=1, le=30)] = 15,
    ) -> dict[str, Any]:
        """Search safe dishes in the authenticated user's city from open restaurants matching diet and allergen rules."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.search_dishes(
                session,
                user,
                query=query,
                cuisine=cuisine,
                restaurant_id=restaurant_id,
                max_price=max_price,
                min_spice=min_spice,
                max_spice=max_spice,
                max_eta_minutes=max_eta_minutes,
                min_rating=min_rating,
                sort_by=sort_by,
                limit=limit,
                source="mcp",
            )

    @mcp_server.tool()
    async def get_menu(
        restaurant_id: str,
        filter_for_profile: bool = True,
        max_price: Annotated[int, Field(strict=True, ge=1)] | None = None,
        min_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None,
        max_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None,
    ) -> dict[str, Any]:
        """Fetch sanitized restaurant metadata and menu dishes with per-user safety flags and ETAs."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.get_menu(
                session,
                user,
                restaurant_id=restaurant_id,
                filter_for_profile=filter_for_profile,
                max_price=max_price,
                min_spice=min_spice,
                max_spice=max_spice,
                source="mcp",
            )

    @mcp_server.tool()
    async def add_to_cart(
        dish_id: str,
        quantity: Annotated[int, Field(strict=True, ge=1, le=50)] = 1,
        replace_cart: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """Adds `quantity` to any existing quantity of `dish_id` in the cart (up to 50 total). Pass `idempotency_key` to make retries safe."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.add_to_cart(
                session,
                user,
                dish_id=dish_id,
                quantity=quantity,
                replace_cart=replace_cart,
                idempotency_key=idempotency_key,
                source="mcp",
            )

    @mcp_server.tool()
    async def update_cart_item(
        dish_id: str,
        quantity: Annotated[int, Field(strict=True, ge=0, le=50)],
    ) -> dict[str, Any]:
        """Set exact quantity for a dish already in the cart (0 removes the item)."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.update_cart_item(
                session,
                user,
                dish_id=dish_id,
                quantity=quantity,
                source="mcp",
            )

    @mcp_server.tool()
    async def view_cart() -> dict[str, Any]:
        """View the authenticated user's cart, subtotal, ETA, budget status, and high-value confirmation flag."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.view_cart(session, user, source="mcp")

    @mcp_server.tool()
    async def preview_order() -> dict[str, Any]:
        """Re-validate the cart against live policy and mint a single-use 10-minute confirmation_id."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.preview_order(session, user, source="mcp")

    @mcp_server.tool()
    async def place_order(
        confirmation_id: str,
        confirm_high_value: bool = False,
    ) -> dict[str, Any]:
        """Place an order using a valid confirmation_id from preview_order. Orders above ₹2,000 require confirm_high_value=True."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.place_order(
                session,
                user,
                confirmation_id=confirmation_id,
                confirm_high_value=confirm_high_value,
                source="mcp",
            )

    @mcp_server.tool()
    async def track_order(order_id: str) -> dict[str, Any]:
        """Track an order belonging to the authenticated user using Demo Speed (100s) status derived from placed_at."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.track_order(
                session, user, order_id=order_id, source="mcp"
            )

    @mcp_server.tool()
    async def cancel_order(order_id: str) -> dict[str, Any]:
        """Cancel an order belonging to the authenticated user while it is still PLACED or ACCEPTED."""
        user = _current_user_from_context()
        async with get_session() as session:
            return await commerce_service.cancel_order(
                session, user, order_id=order_id, source="mcp"
            )

    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=settings.allowed_hosts_list,
        allowed_origins=settings.allowed_origins_list,
        validate_host=True,
        validate_origin=True,
    )

    mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=transport_security,
    )

    # Wrap inner endpoint AFTER RequireAuthMiddleware so unauthenticated calls always get 401 first.
    for route in mcp_app.routes:
        if isinstance(route, Route) and route.path == "/mcp":
            if isinstance(route.endpoint, RequireAuthMiddleware):
                route.endpoint.app = UnknownArgsRejectionMiddleware(
                    route.endpoint.app,
                    mcp_server=mcp_server,
                    transport_security=transport_security,
                )

    return mcp_server, mcp_app
