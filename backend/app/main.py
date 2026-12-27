from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import commerce_service
from app.agent import GenieAgentRunner
from app.auth import (
    AuthenticatedUser,
    SlidingWindowRateLimiter,
    extract_bearer_token,
    get_current_user,
    hash_password,
    issue_user_token,
    revoke_token,
    verify_password,
)
from app.config import Settings, get_settings
from app.db import dispose_engine, get_db
from app.mcp_server import SessionProvider, TokenResolver, build_mcp_server
from app.models import ChatSession, Order, OrderItem, Restaurant, User
from app.policy import compute_order_status
from app.schemas import (
    AuthResponse,
    CITY_LOCALITIES,
    CartItemAddRequest,
    CartItemUpdateRequest,
    ChatConfirmRequest,
    ChatRequest,
    ChatResponse,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    OrderConfirmRequest,
    ProfileResponse,
    ProfileUpdateRequest,
    SignupRequest,
    UserProfileOut,
    get_city_centroids,
    resolve_locality,
)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",", 1)[0].strip()
    return request.client.host if request.client else "unknown"


def _profile_out(user: User) -> UserProfileOut:
    return UserProfileOut(
        user_id=str(user.id),
        name=user.name,
        email=user.email,
        city=user.city,
        locality=user.locality,
        address=user.address,
        lat=user.lat,
        lng=user.lng,
        diet=user.diet,
        allergens=list(user.allergens or []),
        budget=user.default_budget,
    )


def create_app(
    settings: Settings | None = None,
    token_resolver: TokenResolver | None = None,
    session_provider: SessionProvider | None = None,
    agent_runner: GenieAgentRunner | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    mcp_server, mcp_app = build_mcp_server(
        cfg,
        token_resolver=token_resolver,
        session_provider=session_provider,
    )
    genie = agent_runner or GenieAgentRunner(cfg)
    limiter = SlidingWindowRateLimiter(window_seconds=60.0)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield
        await dispose_engine()

    app = FastAPI(
        title=cfg.app_name,
        version="0.3.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Mcp-Session-Id",
            "Mcp-Protocol-Version",
        ],
        expose_headers=["Mcp-Session-Id"],
    )

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/ready", tags=["system"])
    async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
        try:
            await db.execute(text("SELECT 1"))
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={"status": "ready", "database": "ok"},
            )
        except Exception as exc:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={
                    "status": "not_ready",
                    "database": "error",
                    "detail": type(exc).__name__,
                },
            )

    @app.post(
        "/api/eval/token",
        response_model=EvalTokenResponse,
        status_code=status.HTTP_200_OK,
        tags=["eval"],
    )
    async def create_eval_token(
        payload: EvalTokenRequest,
        request: Request,
        db: AsyncSession = Depends(get_db),
    ) -> EvalTokenResponse:
        if not limiter.allow(
            f"eval:{_client_ip(request)}", cfg.eval_token_rate_limit_per_min
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded for eval token issuance.",
            )
        centroids = get_city_centroids()
        default_lat, default_lng = centroids[payload.city]
        lat = payload.lat if payload.lat is not None else default_lat
        lng = payload.lng if payload.lng is not None else default_lng
        address = payload.address or f"City Center, {payload.city}"

        user = User(
            name="Eval User",
            city=payload.city,
            locality="City Center",
            address=address,
            lat=lat,
            lng=lng,
            diet=payload.diet,
            allergens=payload.allergens,
            default_budget=payload.budget,
            is_eval_user=True,
        )
        db.add(user)
        await db.flush()

        raw_token = await issue_user_token(
            db, user.id, prefix=cfg.token_prefix, ttl_days=cfg.token_ttl_days
        )
        await db.commit()

        return EvalTokenResponse(
            token=raw_token,
            user_id=str(user.id),
            profile=_profile_out(user),
        )

    # -----------------------------------------------------------------------
    # Auth Endpoints (opaque SHA-256 hashed twg_ tokens; NO JWTs)
    # -----------------------------------------------------------------------

    @app.post(
        "/api/auth/signup",
        response_model=AuthResponse,
        status_code=status.HTTP_201_CREATED,
        tags=["auth"],
    )
    async def signup(
        payload: SignupRequest,
        db: AsyncSession = Depends(get_db),
    ) -> AuthResponse:
        existing = (
            await db.execute(select(User).where(User.email == payload.email))
        ).scalar_one_or_none()
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            )

        try:
            loc_name, lat, lng = resolve_locality(payload.city, payload.locality)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(exc),
            ) from exc

        user = User(
            email=payload.email,
            password_hash=hash_password(payload.password),
            name=payload.name.strip(),
            city=payload.city,
            locality=loc_name,
            address=payload.address or f"{loc_name}, {payload.city}",
            lat=lat,
            lng=lng,
            diet=payload.diet,
            allergens=payload.allergens,
            default_budget=payload.budget,
            is_eval_user=False,
        )
        db.add(user)
        await db.flush()

        raw_token = await issue_user_token(
            db, user.id, prefix=cfg.token_prefix, ttl_days=cfg.token_ttl_days
        )
        await db.commit()
        return AuthResponse(
            token=raw_token,
            user_id=str(user.id),
            profile=_profile_out(user),
        )

    @app.post(
        "/api/auth/login",
        response_model=AuthResponse,
        status_code=status.HTTP_200_OK,
        tags=["auth"],
    )
    async def login(
        payload: LoginRequest,
        request: Request,
        db: AsyncSession = Depends(get_db),
    ) -> AuthResponse:
        if not limiter.allow(f"login:{_client_ip(request)}", cfg.login_rate_limit_per_min):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many login attempts. Please wait a minute and retry.",
            )
        user = (
            await db.execute(select(User).where(User.email == payload.email))
        ).scalar_one_or_none()
        if user is None or not verify_password(payload.password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        raw_token = await issue_user_token(
            db, user.id, prefix=cfg.token_prefix, ttl_days=cfg.token_ttl_days
        )
        await db.commit()
        return AuthResponse(
            token=raw_token,
            user_id=str(user.id),
            profile=_profile_out(user),
        )

    @app.post("/api/auth/logout", tags=["auth"])
    async def logout(
        request: Request,
        _current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, Any]:
        raw_token = extract_bearer_token(request.headers.get("authorization"))
        revoked = await revoke_token(db, raw_token or "")
        return {"ok": True, "revoked": revoked}

    # -----------------------------------------------------------------------
    # Profile Endpoints (preset localities + cart recheck on city/diet change)
    # -----------------------------------------------------------------------

    @app.get("/api/profile", response_model=ProfileResponse, tags=["profile"])
    async def get_profile(
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> ProfileResponse:
        user = (
            await db.execute(select(User).where(User.id == current_user.id))
        ).scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")
        return ProfileResponse(
            profile=_profile_out(user),
            available_localities=list(CITY_LOCALITIES[user.city].keys()),
        )

    @app.patch("/api/profile", response_model=ProfileResponse, tags=["profile"])
    async def update_profile(
        payload: ProfileUpdateRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> ProfileResponse:
        user = (
            await db.execute(select(User).where(User.id == current_user.id))
        ).scalar_one_or_none()
        if user is None:
            raise HTTPException(status_code=404, detail="User not found.")

        old_city = user.city
        new_city = payload.city if payload.city is not None else user.city
        updates: dict[str, Any] = {}

        if payload.name is not None:
            user.name = payload.name.strip()
            updates["name"] = user.name
        if payload.diet is not None:
            user.diet = payload.diet
            updates["diet"] = user.diet
        if payload.allergens is not None:
            user.allergens = list(payload.allergens)
            updates["allergens"] = user.allergens
        if payload.budget is not None:
            user.default_budget = payload.budget
            updates["default_budget"] = user.default_budget

        if payload.city is not None or payload.locality is not None:
            requested_loc = payload.locality if payload.locality is not None else (
                None if new_city != old_city else user.locality
            )
            try:
                loc_name, lat, lng = resolve_locality(new_city, requested_loc)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=str(exc),
                ) from exc
            user.city = new_city
            user.locality = loc_name
            user.lat = lat
            user.lng = lng
            updates.update({"city": new_city, "locality": loc_name, "lat": lat, "lng": lng})
            if payload.address is None:
                user.address = f"{loc_name}, {new_city}"
                updates["address"] = user.address

        if payload.address is not None:
            user.address = payload.address.strip()
            updates["address"] = user.address

        if updates:
            await db.execute(update(User).where(User.id == user.id).values(**updates))
            await db.commit()

        cart_rows = await commerce_service._load_cart_rows(db, user.id)
        cart_issues: list[dict[str, Any]] = []
        cart_warning: str | None = None
        if cart_rows:
            cart_issues = await commerce_service._validate_cart_rows(
                cart_rows, user.city, user.diet, user.allergens or ()
            )
            if cart_issues:
                codes = sorted({c for issue in cart_issues for c in issue["violations"]})
                cart_warning = (
                    f"Your active cart has item(s) incompatible with your updated profile: "
                    f"{', '.join(codes)}. Please review or clear your cart before ordering."
                )
            elif new_city != old_city:
                cart_warning = (
                    f"City changed from {old_city} to {new_city}; cart items were re-checked."
                )

        return ProfileResponse(
            profile=_profile_out(user),
            available_localities=list(CITY_LOCALITIES[user.city].keys()),
            cart_warning=cart_warning,
            cart_issues=cart_issues,
        )

    # -----------------------------------------------------------------------
    # Metadata & Direct Commerce Fallback Endpoints (Zero LLM dependency)
    # -----------------------------------------------------------------------

    @app.get("/api/meta/localities", tags=["meta"])
    async def get_meta_localities() -> dict[str, Any]:
        return {
            "cities": {
                city: [
                    {"name": name, "lat": coords[0], "lng": coords[1]}
                    for name, coords in localities.items()
                ]
                for city, localities in CITY_LOCALITIES.items()
            }
        }

    @app.get("/api/commerce/restaurants", tags=["commerce"])
    async def commerce_search_restaurants(
        query: str | None = None,
        cuisine: str | None = None,
        max_price_band: int | None = Query(default=None, ge=1, le=4),
        min_rating: float | None = None,
        max_eta_minutes: int | None = Query(default=None, ge=1),
        include_closed: bool = False,
        limit: int = Query(default=20, ge=1, le=50),
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, Any]:
        return await commerce_service.search_restaurants(
            db,
            current_user,
            query=query,
            cuisine=cuisine,
            max_price_band=max_price_band,
            min_rating=min_rating,
            max_eta_minutes=max_eta_minutes,
            include_closed=include_closed,
            limit=limit,
            source="rest",
        )

    @app.get("/api/commerce/dishes", tags=["commerce"])
    async def commerce_search_dishes(
        query: str | None = None,
        cuisine: str | None = None,
        restaurant_id: str | None = None,
        max_price: int | None = Query(default=None, ge=1),
        min_spice: int | None = Query(default=None, ge=0, le=5),
        max_spice: int | None = Query(default=None, ge=0, le=5),
        max_eta_minutes: int | None = Query(default=None, ge=1),
        min_rating: float | None = None,
        sort_by: str = Query(default="rating", pattern="^(rating|price|eta)$"),
        limit: int = Query(default=20, ge=1, le=30),
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, Any]:
        return await commerce_service.search_dishes(
            db,
            current_user,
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
            source="rest",
        )

    @app.get("/api/commerce/cart", tags=["commerce"])
    async def commerce_get_cart(
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, Any]:
        return await commerce_service.view_cart(db, current_user, source="rest")

    @app.post("/api/commerce/cart/items", tags=["commerce"])
    async def commerce_add_cart_item(
        payload: CartItemAddRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        res = await commerce_service.add_to_cart(
            db,
            current_user,
            dish_id=payload.dish_id,
            quantity=payload.quantity,
            replace_cart=payload.replace_cart,
            idempotency_key=payload.idempotency_key,
            source="rest",
        )
        code = status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST
        return JSONResponse(status_code=code, content=res)

    @app.patch("/api/commerce/cart/items/{dish_id}", tags=["commerce"])
    async def commerce_update_cart_item(
        dish_id: str,
        payload: CartItemUpdateRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        res = await commerce_service.update_cart_item(
            db,
            current_user,
            dish_id=dish_id,
            quantity=payload.quantity,
            source="rest",
        )
        code = status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST
        return JSONResponse(status_code=code, content=res)

    @app.post("/api/commerce/orders/preview", tags=["commerce"])
    async def commerce_preview_order(
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        res = await commerce_service.preview_order(db, current_user, source="rest")
        code = status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST
        return JSONResponse(status_code=code, content=res)

    @app.get("/api/commerce/orders", tags=["commerce"])
    async def commerce_list_orders(
        limit: int = Query(default=10, ge=1, le=50),
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> dict[str, Any]:
        return await commerce_service.list_orders_with_usual(
            db, current_user, limit=limit
        )

    @app.post("/api/commerce/orders/{order_id}/cancel", tags=["commerce"])
    async def commerce_cancel_order(
        order_id: str,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        res = await commerce_service.cancel_order(
            db, current_user, order_id=order_id, source="rest"
        )
        code = status.HTTP_200_OK if res.get("ok") else status.HTTP_400_BAD_REQUEST
        return JSONResponse(status_code=code, content=res)

    # -----------------------------------------------------------------------
    # Orders Confirm & SSE Demo-Speed (100s) Lifecycle Stream
    # -----------------------------------------------------------------------

    @app.post("/api/orders/confirm", tags=["orders"])
    async def confirm_order(
        payload: OrderConfirmRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        result = await commerce_service.place_order(
            db,
            current_user,
            confirmation_id=payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
            source="rest",
        )
        code = status.HTTP_200_OK if result.get("ok") else status.HTTP_400_BAD_REQUEST
        return JSONResponse(status_code=code, content=result)

    @app.get("/api/orders/{order_id}/stream", tags=["orders"])
    async def stream_order_status(
        order_id: str,
        max_events: int = Query(default=12, ge=1, le=200),
        poll_seconds: float = Query(default=2.0, ge=0.0, le=30.0),
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> StreamingResponse:
        order = (
            await db.execute(select(Order).where(Order.id == order_id.strip()))
        ).scalar_one_or_none()
        if order is None or order.user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Order '{order_id}' not found.",
            )
        rest = (
            await db.execute(
                select(Restaurant).where(Restaurant.id == order.restaurant_id)
            )
        ).scalar_one_or_none()
        items = list(
            (
                await db.execute(
                    select(OrderItem).where(OrderItem.order_id == order.id)
                )
            ).scalars()
        )
        order_id_val = order.id
        placed_at = order.placed_at
        cancelled_at = order.cancelled_at
        rest_name = rest.name if rest else None
        eta_minutes = order.eta_minutes
        total_amount = order.total_amount
        item_count = sum(i.quantity for i in items)

        async def _event_gen() -> AsyncIterator[str]:
            nonlocal cancelled_at
            last_status: str | None = None
            for idx in range(max_events):
                if idx > 0 and cancelled_at is None:
                    # Re-read live cancellation timestamp so open SSE streams stop immediately on cancel.
                    try:
                        await db.rollback()
                        fresh_cancelled = (
                            await db.execute(
                                select(Order.cancelled_at).where(Order.id == order_id_val)
                            )
                        ).scalar_one_or_none()
                        if fresh_cancelled is not None:
                            cancelled_at = fresh_cancelled
                    except Exception:
                        pass
                now = datetime.now(timezone.utc)
                cur_status, elapsed = compute_order_status(
                    placed_at, now=now, cancelled_at=cancelled_at
                )
                payload = {
                    "order_id": order_id_val,
                    "restaurant_name": rest_name,
                    "status": cur_status,
                    "status_mode": "demo_speed_100s",
                    "demo_note": "Demo Speed lifecycle (100 seconds total derived from placed_at).",
                    "elapsed_seconds": elapsed,
                    "eta_minutes": eta_minutes,
                    "total_amount": total_amount,
                    "item_count": item_count,
                }
                if cur_status != last_status or idx == 0:
                    yield f"event: status\ndata: {json.dumps(payload)}\n\n"
                    last_status = cur_status
                if cur_status in ("DELIVERED", "CANCELLED"):
                    break
                if idx + 1 < max_events and poll_seconds > 0:
                    await asyncio.sleep(poll_seconds)

        return StreamingResponse(
            _event_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    # -----------------------------------------------------------------------
    # Genie Chat & Explicit UI Confirmation Endpoints
    # -----------------------------------------------------------------------

    @app.post("/api/chat", response_model=ChatResponse, tags=["chat"])
    async def chat(
        payload: ChatRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> ChatResponse:
        if not limiter.allow(
            f"chat:{current_user.id}", cfg.chat_rate_limit_per_min
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many chat messages. Please slow down briefly.",
            )

        chat_session: ChatSession | None = None
        if payload.session_id is not None:
            chat_session = (
                await db.execute(
                    select(ChatSession).where(ChatSession.id == payload.session_id)
                )
            ).scalar_one_or_none()
            if chat_session is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Chat session not found.",
                )
            if chat_session.user_id != current_user.id:
                await commerce_service.record_audit_log(
                    db,
                    user_id=current_user.id,
                    source="genie",
                    action="chat",
                    reason_code="SESSION_OWNERSHIP_DENIED",
                    details={"session_id": str(payload.session_id)},
                )
                await db.commit()
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not own this chat session.",
                )
        else:
            chat_session = ChatSession(
                user_id=current_user.id,
                extra_allergens=[],
                session_diet=None,
                session_budget=None,
                pending_confirmation_id=None,
                high_value_stage=0,
            )
            db.add(chat_session)
            await db.flush()

        result = await genie.run_turn(
            db=db,
            user=current_user,
            chat_session=chat_session,
            message=payload.message,
            input_mode=payload.input_mode,
        )
        return ChatResponse(**result)

    @app.post("/api/chat/stream", tags=["chat"])
    async def chat_stream(
        payload: ChatRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> StreamingResponse:
        if not limiter.allow(
            f"chat:{current_user.id}", cfg.chat_rate_limit_per_min
        ):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many chat messages. Please slow down briefly.",
            )

        chat_session: ChatSession | None = None
        if payload.session_id is not None:
            chat_session = (
                await db.execute(
                    select(ChatSession).where(ChatSession.id == payload.session_id)
                )
            ).scalar_one_or_none()
            if chat_session is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Chat session not found.",
                )
            if chat_session.user_id != current_user.id:
                await commerce_service.record_audit_log(
                    db,
                    user_id=current_user.id,
                    source="genie",
                    action="chat_stream",
                    reason_code="SESSION_OWNERSHIP_DENIED",
                    details={"session_id": str(payload.session_id)},
                )
                await db.commit()
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="You do not own this chat session.",
                )
        else:
            chat_session = ChatSession(
                user_id=current_user.id,
                extra_allergens=[],
                session_diet=None,
                session_budget=None,
                pending_confirmation_id=None,
                high_value_stage=0,
            )
            db.add(chat_session)
            await db.flush()

        async def _sse_gen() -> AsyncIterator[str]:
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

            async def _on_tool(tool_evt: dict[str, Any]) -> None:
                await queue.put({"event": "tool", "data": tool_evt})

            async def _run() -> None:
                try:
                    result = await genie.run_turn(
                        db=db,
                        user=current_user,
                        chat_session=chat_session,
                        message=payload.message,
                        input_mode=payload.input_mode,
                        on_tool=_on_tool,
                    )
                    await queue.put({"event": "final", "data": result})
                except Exception as exc:
                    await queue.put(
                        {
                            "event": "final",
                            "data": {
                                "session_id": str(chat_session.id),
                                "reply": f"Sorry, something went wrong: {type(exc).__name__}",
                                "provider_used": None,
                                "model_used": None,
                                "failover_used": False,
                                "fallback_mode": True,
                                "tool_trace": [],
                                "effective_constraints": {
                                    "diet": current_user.diet,
                                    "allergens": list(current_user.allergens),
                                    "budget": current_user.default_budget,
                                    "safety_note": "",
                                },
                                "pending_confirmation_id": chat_session.pending_confirmation_id,
                                "high_value_stage": chat_session.high_value_stage,
                                "order": None,
                            },
                        }
                    )
                finally:
                    await queue.put(None)

            task = asyncio.create_task(_run())
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
            finally:
                if not task.done():
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass

        return StreamingResponse(
            _sse_gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/chat/confirm", tags=["chat"])
    async def chat_confirm(
        payload: ChatConfirmRequest,
        current_user: AuthenticatedUser = Depends(get_current_user),
        db: AsyncSession = Depends(get_db),
    ) -> JSONResponse:
        chat_session = (
            await db.execute(
                select(ChatSession).where(ChatSession.id == payload.session_id)
            )
        ).scalar_one_or_none()
        if chat_session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Chat session not found.",
            )
        if chat_session.user_id != current_user.id:
            await commerce_service.record_audit_log(
                db,
                user_id=current_user.id,
                source="genie",
                action="chat_confirm",
                reason_code="SESSION_OWNERSHIP_DENIED",
                details={"session_id": str(payload.session_id)},
            )
            await db.commit()
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not own this chat session.",
            )

        result = await commerce_service.place_order(
            db,
            current_user,
            confirmation_id=payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
            source="genie",
            session_diet=chat_session.session_diet,
            session_extra_allergens=chat_session.extra_allergens or (),
            session_budget=chat_session.session_budget,
        )
        if result.get("ok"):
            chat_session.pending_confirmation_id = None
            chat_session.high_value_stage = 0
            await db.execute(
                update(ChatSession)
                .where(ChatSession.id == chat_session.id)
                .values(
                    pending_confirmation_id=None,
                    high_value_stage=0,
                    updated_at=datetime.now(timezone.utc),
                )
            )
            await db.commit()
            return JSONResponse(status_code=status.HTTP_200_OK, content=result)
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content=result)

    # Expose references for tests/diagnostics without leaking secrets.
    app.state.mcp_server = mcp_server
    app.state.mcp_app = mcp_app
    app.state.rate_limiter = limiter

    # Mount MCP Streamable HTTP app LAST at "/" so /mcp serves cleanly with no redirects.
    app.mount("/", mcp_app)
    return app


app = create_app()
