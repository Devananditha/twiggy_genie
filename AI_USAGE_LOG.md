# AI Usage Log — Twiggy Genie

Sanitized record of AI-assisted engineering sessions. No secrets, tokens, or database credentials are logged here.

## Session 1 — 2026-12-22 (~21:07 IST) — Phase 0 & Day 1 Foundation
- **Assistant:** Antigravity (AI coding assistant)
- **Turn 1 (Phase 0 — Inspect & Ground):**
  - Listed workspace files and captured exact spec filename (`database_schema_and_policy_specification.md`).
  - Read all 4 markdown specs, dataset `README.md`, and `intents.json`.
  - Ran independent Python audit on `restaurants.json` and `dishes.json` confirming 120 restaurants, 3,000 dishes, `spice_level` `0..5` (430 zeros), 7 JSON allergen tags, 9 `is_open: false` IDs, 12 `18:00-02:00` IDs, 8 prompt-injected open restaurants, and 16 non-literally-satisfiable intents.
  - Checked local environment: Python `3.11.4`, Node `v22.14.0`, npm `10.9.2`, Docker `29.2.1`, no local `psql`, not yet a git repo.
  - Flagged contradictions (Python 3.12 vs 3.11.4, dataset README `spice_level`/`price_band` ranges, internal doc cross-reference names, `fish` as 8th canonical allergen, Neon PgBouncer startup `server_settings`).
  - Paused for confirmation before modifying files.
- **Turn 2 (Phase 1 — Day 1 Foundation):**
  - User approved Phase 0 with: Python 3.11.4 in `.venv`, all 8 canonical allergens accepted in `POST /api/eval/token`, `command_timeout=10` in `asyncpg` `connect_args` instead of startup `server_settings`, and exact spec filenames retained under `docs/`.
  - Reorganized specs into `docs/` and dataset files into `data/`.
  - Added `.gitignore`, `.env.example`, `AI_USAGE_LOG.md`, and `backend/requirements.txt`.
  - Created `.venv` (Python 3.11.4) and installed `mcp==2.4.0` and all backend dependencies cleanly.
  - Empirically inspected `mcp==2.4.0` APIs (`MCPServer`, `streamable_http_app`, `session_manager`, `TransportSecuritySettings`, `TokenVerifier`, `AccessToken`, `AuthSettings`, `RequireAuthMiddleware`, `BearerAuthBackend`, `get_access_token`). Confirmed that `AuthSettings(issuer_url=..., resource_server_url=None)` enables Bearer auth via `TokenVerifier` with zero `.well-known` OAuth routes and zero `resource_metadata` header.
  - Implemented `backend/app/` (`config.py`, `db.py`, `models.py`, `schemas.py`, `auth.py`, `mcp_server.py`, `main.py`), Alembic init + `001_initial_schema.py`, and `backend/tests/test_smoke_mcp.py`.
  - Verified with `pytest -v`: **7 passed in 3.98s** (covering `/health`, `/ready`, `/api/eval/token` normalization/defaults/SHA-256 hashing/`422` validation, `/mcp` Bearer `401` & `200`, `json_response=True`, unknown-arg `-32602`, `Host` `421` / `Origin` `403`, and absence of `.well-known` OAuth routes).

## Session 2 — 2026-12-22 (~21:20 IST) — Day 2 Backend Domain, Seed & All 10 MCP Tools
- **Assistant:** Antigravity (AI coding assistant)
- **Changes:**
  - Silenced `pytest-asyncio` warning by setting `asyncio_default_fixture_loop_scope = function` in `backend/pytest.ini`.
  - Added pure deterministic policy module `backend/app/policy.py` (diet matrix, allergen normalization + English/Hinglish/Devanagari context-scoped avoidance parser with no dish-name leakage, untagged `fish` guard, `"no listed ..."` wording helper, tighten-only session constraint merger, haversine ETA math, cross-midnight `is_open_at_ist` helper, exact subtotal, cart hash, 100s Demo-Speed order status, injection sanitizer, and log redactor). Deduplicated `backend/app/schemas.py` to reuse `policy.py`.
  - Added idempotent seeder `scripts/seed.py` using PostgreSQL `INSERT ... ON CONFLICT (id) DO UPDATE` on `restaurants` and `dishes` only (never touching user/cart/order tables), computing `description_clean` and `has_injection_flag`. Verified `--dry-run`: 120 restaurants, 3,000 dishes, 8 flagged (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`).
  - Added transactional `backend/app/commerce_service.py` with per-user `FOR UPDATE` row locking, `guardrail_audit_logs` recording with token redaction, multi-violation reporting, safe `replace_cart=True` validation-before-delete, `idempotency_key` deduplication, single-active-confirmation voiding, `cart_hash` + TTL + `> ₹2,000` dual confirmation, idempotent `place_order` replay, `placed_at`-derived order status, and ownership/stage-guarded `cancel_order`.
  - Registered all 8 mandatory MCP tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) + 2 helpers (`search_dishes`, `update_cart_item`) alongside `ping` in `backend/app/mcp_server.py` with strict `Annotated[int, Field(strict=True, ...)]` types, required `add_to_cart` docstring, zero `user_id`/`delivery_address` overrides, and `UnknownArgsRejectionMiddleware` (`-32602`). Added `session_provider` hook in `backend/app/main.py`.
  - Added Day 2 tests: `backend/tests/test_policy_exhaustive.py` (1,536,000 pure policy cases + `fish` & `nonveg`+`egg` checks + cross-midnight + sanitizer/seed), `backend/tests/test_commerce_logic.py`, `backend/tests/test_concurrency.py` (offline async lock harness + live Postgres test gated on `DATABASE_URL`), and `backend/tests/_fake_db.py`.
  - Initial test run caught `_ORMJoin` and `True_`/`False_` handling gaps in `backend/tests/_fake_db.py`; fixed both and re-ran cleanly.
- **Verification:** `pytest -v` → **19 passed, 1 skipped** (`DATABASE_URL` not set for live Postgres concurrency test) **in 4.33s**, 0 warnings.

