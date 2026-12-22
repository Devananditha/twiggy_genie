from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import generate_token, hash_token, token_expiry
from app.config import Settings, get_settings
from app.db import dispose_engine, get_db
from app.mcp_server import SessionProvider, TokenResolver, build_mcp_server
from app.models import ApiToken, User
from app.schemas import (
    EvalTokenRequest,
    EvalTokenResponse,
    UserProfileOut,
    get_city_centroids,
)


def create_app(
    settings: Settings | None = None,
    token_resolver: TokenResolver | None = None,
    session_provider: SessionProvider | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    mcp_server, mcp_app = build_mcp_server(
        cfg,
        token_resolver=token_resolver,
        session_provider=session_provider,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        async with mcp_server.session_manager.run():
            yield
        await dispose_engine()

    app = FastAPI(
        title=cfg.app_name,
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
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
                content={"status": "not_ready", "database": "error", "detail": type(exc).__name__},
            )

    @app.post(
        "/api/eval/token",
        response_model=EvalTokenResponse,
        status_code=status.HTTP_200_OK,
        tags=["eval"],
    )
    async def create_eval_token(
        payload: EvalTokenRequest,
        db: AsyncSession = Depends(get_db),
    ) -> EvalTokenResponse:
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

        raw_token = generate_token(cfg.token_prefix)
        db.add(
            ApiToken(
                token_hash=hash_token(raw_token),
                user_id=user.id,
                expires_at=token_expiry(cfg.token_ttl_days),
            )
        )
        await db.commit()

        return EvalTokenResponse(
            token=raw_token,
            user_id=str(user.id),
            profile=UserProfileOut(
                city=user.city,
                locality=user.locality,
                address=user.address,
                lat=user.lat,
                lng=user.lng,
                diet=user.diet,
                allergens=list(user.allergens or []),
                budget=user.default_budget,
            ),
        )

    # Expose references for tests/diagnostics without leaking secrets.
    app.state.mcp_server = mcp_server
    app.state.mcp_app = mcp_app

    # Mount MCP Streamable HTTP app LAST at "/" so /mcp serves cleanly with no redirects.
    app.mount("/", mcp_app)
    return app


app = create_app()
