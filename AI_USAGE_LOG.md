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

## Session 3 — 2026-12-22 (~22:57 IST) — Day 3 Auth, Profile, SSE & LangGraph Genie Agent
- **Assistant:** Antigravity (AI coding assistant)
- **Step 0 Verification:**
  - Confirmed clean git working tree (no `.env`, `.venv`, or secrets) at commit `18304f6`.
  - `DATABASE_URL` is `UNSET` and `.env` is absent locally, so live Postgres migration, live seed, and live Postgres concurrency test were not executed here.
- **Changes:**
  - Added `bcrypt>=4.1.0`, `langgraph>=0.2.0`, `google-genai>=1.0.0`, `groq>=0.11.0` to `backend/requirements.txt` and installed into `.venv` (`bcrypt 5.1.0`, `langgraph 1.3.5`, `google-genai 3.12.0`, `groq 1.7.0`).
  - Extended `backend/app/auth.py` with `bcrypt` password hashing/verification, `issue_user_token`, `revoke_token`, `get_current_user` FastAPI dependency, and `SlidingWindowRateLimiter`.
  - Extended `backend/app/schemas.py` with preset `CITY_LOCALITIES` (`lat`/`lng` per city), `resolve_locality`, and auth/profile/orders/chat request & response schemas.
  - Added `backend/app/agent.py` implementing the Postgres-backed LangGraph `StateGraph` (`GenieAgentRunner`): env-driven `PRIMARY_LLM_MODEL` (`gemini-3.8-flash`) → `FALLBACK_LLM_MODEL` (`openai/gpt-oss-120b` on Groq) failover on `404`/`429`/`5xx`/timeouts resuming from persisted `chat_messages` tool results with deterministic turn-scoped `idempotency_key`, `place_order` hard-excluded from LLM tools (9 tools only), `MAX_TOOL_CALLS_PER_TURN` cap, ask-vs-act rules (`R007` `Dosa Junction 7` clarification, empty-cart edit, unrecognized avoidance terms), English/Hinglish/Devanagari tighten-only session constraints clearing `pending_confirmation_id`, exact-match affirmative allowlist, voice-confirmation block, `> ₹2,000` two-step confirmation, and plain non-LLM fallback when both LLMs fail.
  - Extended `backend/app/main.py` with `POST /api/auth/signup`, `POST /api/auth/login` (10/min/IP), `POST /api/auth/logout`, `GET /api/profile`, `PATCH /api/profile` (preset localities + cart re-check warnings on city/diet/allergen updates), `POST /api/orders/confirm`, `GET /api/orders/{order_id}/stream` (SSE Demo-Speed 100s lifecycle labeled `demo_speed_100s`), `POST /api/chat` (30/min/user + session ownership check), and `POST /api/chat/confirm`, keeping `/mcp` mounted last at `"/"`.
  - Replaced deprecated `HTTP_422_UNPROCESSABLE_ENTITY` with `HTTP_422_UNPROCESSABLE_CONTENT`.
  - Extended `backend/tests/_fake_db.py` and added `backend/tests/test_day3_auth_and_agent.py`.
- **Verification:** `py_compile` exit `0`; `pytest -v` → **25 passed, 1 skipped** (`DATABASE_URL` not set for live Postgres concurrency test) **in 7.26s**, 0 warnings.

## Session 4 — 2026-12-22 (~23:04 IST) — Day 4 Commerce REST Fallback & Next.js Web UI
- **Assistant:** Antigravity (AI coding assistant)
- **Backend Changes:**
  - Added `list_orders_with_usual()` in `backend/app/commerce_service.py` returning past orders plus a G2 `usual_order` suggestion re-checked against live `city`/`is_open`/diet/allergen policy.
  - Added `CartItemAddRequest` and `CartItemUpdateRequest` (strict `int` validation) in `backend/app/schemas.py`.
  - Added `GET /api/meta/localities`, `GET /api/commerce/restaurants`, `GET /api/commerce/dishes`, `GET /api/commerce/cart`, `POST /api/commerce/cart/items`, `PATCH /api/commerce/cart/items/{dish_id}`, `POST /api/commerce/orders/preview`, `GET /api/commerce/orders`, `POST /api/commerce/orders/{order_id}/cancel`, and `POST /api/chat/stream` (SSE streaming via `fetch` + `ReadableStream`) in `backend/app/main.py`.
  - Added `backend/tests/test_day4_commerce_rest.py` covering localities, full REST cart/order/cancel flow, G2 `usual_order` safety re-check after profile allergen change, strict `422` validation, and `/api/chat/stream` SSE events.
- **Frontend Changes (`frontend/`):**
  - Scaffolded Next.js 15 (App Router) + TypeScript + Tailwind CSS app with `frontend/.env.example` (`NEXT_PUBLIC_API_URL`, zero hardcoded secrets).
  - Implemented `src/lib/types.ts`, `src/lib/api.ts` (Bearer token strictly in memory/`sessionStorage` + `Authorization` header, never query strings; `fetch` + `ReadableStream` SSE parsers for both `/api/chat/stream` and `/api/orders/{id}/stream`), `src/components/SafeMessage.tsx` (zero raw HTML, zero remote images), `src/components/AuthBar.tsx` (login/signup/logout + Quick Demo Profile + profile editor drawer with preset localities & cart warnings), `src/components/ChatPanel.tsx` (streaming chat, collapsible tool-call trace pills, `"Why this dish"` badges with `"no listed <allergen>"`, G2 `"Order your usual"` chip, fallback banner), `src/components/CartAndTracker.tsx` (live cart `+`/`-`/remove, explicit **Confirm Order** button with exact `confirmation_id`, two-step `> ₹2,000` high-value confirm, Demo-Speed 100s SSE Order Tracker with Cancel enabled only in `PLACED`/`ACCEPTED`), `src/components/ManualBrowse.tsx` (non-LLM fallback browse/checkout tab), and `src/app/page.tsx`.
  - No voice ordering code added.
- **Verification:**
  - Backend `pytest -v` → **27 passed, 1 skipped** (`DATABASE_URL` not set) **in 8.04s**, 0 warnings.
  - Frontend `npm run build` (Next.js `15.5.31`) → **compiled, linted, type-checked, and built cleanly** (`/` `12.6 kB`, First Load JS `115 kB`).

## Session 5 — 2026-12-22 (~23:13 IST) — Day 5 Eval Harness, Adversarial MCP Suite, CI & Docs
- **Assistant:** Antigravity (AI coding assistant)
- **Changes:**
  - Added reproducible 40-intent feasibility-aware eval harness `evals/run_eval.py` (supports `--base-url`, `--limit`, `--dry-run`, `--output`; checks all `expect` fields, zero unconfirmed orders, 2-turn `"make it two"` pair, and double `"yes"` idempotency; prints Markdown summary and saves `evals/results.json`).
  - Added direct-to-`/mcp` adversarial trap suite `backend/tests/test_mcp_adversarial.py` covering all 7 dataset allergens + untagged `fish`, all 4 diets, closed restaurants (`R013`, `R026`, `R039`), missing/forged/expired/stolen/price-drifted `confirmation_id`, `> ₹2,000` `confirm_high_value` gate, cross-user `view_cart`/`track_order`/`cancel_order` isolation, and all 8 injected restaurants (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`).
  - Added GitHub Actions CI workflow `.github/workflows/ci.yml` (`pytest -v` on Python 3.11, `npm ci && npm run build` on Node 22, and `gitleaks` secret scan).
  - Added root `README.md` (setup, `curl` eval token, MCP Inspector/Cursor/Claude Desktop snippets, feature checklist, pending live eval metrics table, link to `AI_USAGE_LOG.md`) and `ARCHITECTURE.md` (ASCII system diagram, 12-table DB model, and 3 walkthrough design trade-offs).
  - No voice ordering code added; no eval numbers fabricated.
- **Verification:**
  - `evals/run_eval.py --help` exited `0`.
  - `evals/run_eval.py --dry-run` → `40` intents evaluated, non-literal IDs `[3, 5, 10, 12, 15, 17, 19, 20, 24, 26, 29, 31, 33, 34, 38, 40]`, `Matches expected 16 non-literal IDs: True`.
  - `pytest -v` → **31 passed, 1 skipped** (`DATABASE_URL` not set) **in 9.33s**, 0 warnings.

## Session 6 — 2026-12-23 (~22:36 IST) — Live 40-Intent Eval & Playwright E2E Verification
- **Assistant:** Antigravity (AI coding assistant)
- **Root Cause Fixed:**
  - User's `run_eval.py` hit `token_error:ConnectError` across intents because neither `127.0.0.1:8000` nor `127.0.0.1:3000` was running. Added fail-fast `GET /health` preflight check in `evals/run_eval.py` so it exits immediately without overwriting `evals/results.json`.
  - Fixed two frontend polish items surfaced by Playwright visual/console QA: added `frontend/src/app/icon.svg` (eliminating `favicon.ico` `404` console error) and reordered `await onCartUpdated()` before `onOrderPlaced(res.order)` in `frontend/src/components/CartAndTracker.tsx`.
- **Verification:**
  - Live backend (`/health` `ok`, `/ready` `database: ok` on Neon Postgres) + Next.js dev server started.
  - **Playwright E2E (`playwright-core` + installed Google Chrome):** **9/9 steps PASS** (landing, Quick Demo Profile, Manual Browse, Add to Cart, Preview Lock, Confirm Order, Demo-Speed 100s SSE Tracker, Cancel Order, Profile Drawer, Genie Chat `R007` safe clarification, Log out), `consoleErrors: []`, `pageErrors: []`, `failedRequests: []`.
  - **Full 40-intent live eval (`evals/run_eval.py --base-url http://127.0.0.1:8000`):** **95.0% (`38/40`) PASS**, **`0` constraint violations**, `16/16` non-literal intents passed, **3/3 extra scenarios PASS** (`make_it_two_empty_cart`, `make_it_two_with_item`, `double_yes_idempotency`), avg tool calls `1.57`, avg latency `23019.8 ms`, est. cost `$0.0208`.
  - Updated `README.md` with real live metrics and the 3 logged failure → fix → re-run stories.

## Session 6b — 2026-12-24 (~00:00 IST) — Tracing, UI Polish & Promptfoo Suite (`3f9a17d`, `834ba5e`, `3edb04a`)
- **Commits recorded on `main`:**
  - `3f9a17d`: Added optional redacted **LangSmith tracing** (`LANGCHAIN_TRACING_V2`, disabled by default with zero overhead) across `backend/app/config.py`, `backend/app/agent.py`, `backend/app/schemas.py`, `backend/tests/test_langsmith_tracing.py`, and UI `View Trace` link in `frontend/src/components/ChatPanel.tsx`.
  - `834ba5e`: Cleared stale cart errors on empty/tab switches, added one-click replace-cart conflict banner in `frontend/src/components/ManualBrowse.tsx`, and added safe React JSX GFM pipe-table rendering in `frontend/src/components/SafeMessage.tsx`.
  - `3edb04a`: Added 12-case **Promptfoo** red-team & Gemini-vs-Groq comparison matrix in `evals/promptfoo/` (env vars only, `maxRetries: 0`, pacing guards, no hardcoded secrets).

## Session 7 — 2026-12-27 (~14:25 IST) — Pre-Deployment Audit, Eval Scorer Hardening & Deploy Scaffolding
- **Assistant:** Antigravity (AI coding assistant)
- **Checks (no secrets logged):**
  - Verified both API keys and models live: `GEMINI_API_KEY` valid (`50` models; `gemini-3.8-flash` returned HTTP `503`/timeout while `gemini-3.5-flash-lite` responded in `0.97s` with valid tool call and `gemini-3-flash-preview` in `3.99s`; `gemini-2.5-flash` returned `404`). `GROQ_API_KEY` valid (`openai/gpt-oss-120b` responded in `0.50s`).
  - Verified Neon Postgres TCP reachability for both pooler (`DATABASE_URL`) and direct (`ALEMBIC_DATABASE_URL`) hosts.
  - Audited `evals/results.json` and caught that `6/7` dual-LLM outage fallback replies (`#7`, `#10`, `#35`, `#37`, `#38`, `#40`) were counted `PASS` by the old scorer (`0/40` Gemini, `26` Groq, `7` deterministic, `7` outage fallback; `32/40` real non-fallback passes, `0` violations).
- **Changes:**
  - Hardened `evals/run_eval.py`: fail unconditionally on `fallback_mode: true` (`llm_outage_fallback`), tighten `_REFUSAL_RE` and `asks_again_above_2000`, record `fallback_mode`, `fallback_count`, and `provider_counts`.
  - Added scorer regression tests in `backend/tests/test_eval_scorer.py`.
  - Added env-driven `MCP_ISSUER_URL` in `backend/app/config.py`, `backend/app/mcp_server.py`, and `.env.example` (defaulting to `http://localhost:8000`).
  - Added `shakahari` to `_DIET_TIGHTEN_RE` in `backend/app/agent.py` to match `policy.DIET_ALIASES`.
  - Added deployment scaffolding: `.python-version` (`3.11`), `.dockerignore`, `backend/Dockerfile` (preserving `/app/data` layout), and `render.yaml` (`PRIMARY_LLM_MODEL=gemini-3.5-flash-lite`, `LLM_TIMEOUT_SECONDS=15`, zero secrets).
  - Diagnosed model failures via live multi-turn tests & docs: `gemini-3.8-flash`/`3.7-flash`/`3.5-flash` hit Google-side HTTP `503`/timeouts; `gemini-2.5-flash` returned `404` (restricted for new keys); `gemini-3-flash-preview` returned `404` on SDK default `v1` (preview lives on `v1beta`); Groq `openai/gpt-oss-120b` showed `100` RPD / `8,000` TPM limits and threw `400 tool_use_failed` on `"cuisine": null`. Fixed in `backend/app/agent.py` via `_build_groq_tools` (nullable optional params + `None` stripping for Groq only) and a system-prompt rule preventing diet labels (`veg`/`jain`) inside `search_dishes.query`.
  - Updated `README.md` (honest eval breakdown, Test Logins section, deploy guide, Session 6b/7 feature sync).

## Session 8 — 2026-12-27 (~19:05 IST) — Live Render + Vercel Deployment & Hardened 40-Intent Eval
- **Assistant:** Antigravity (AI coding assistant)
- **Deployments (via Render & Vercel MCPs under `devanandithav@gmail.com`):**
  - Backend + `/mcp`: Render Docker service `twiggy-genie-api` (`srv-dcoh2mtckfvc738mkjc0`, Singapore, `https://twiggy-genie-api-a8fe.onrender.com`, deploy `dep-dcoh3g264cic738gb2o0` live), connected to existing Neon Postgres (`fancy-boat-78927048`, `alembic=001_initial_schema`, `120` restaurants, `3,000` dishes, `8` flagged).
  - Frontend: Vercel project `twiggy-genie` (`prj_n2bY9tH4elwhXtNVPbvTMXgBSRV2`, `https://twiggy-genie-kappa-nine.vercel.app`, `ssoProtection` disabled, `NEXT_PUBLIC_API_URL` pointed to Render).
- **Live Verification:**
  - Smoke checks passed: frontend `200`, `/health` `200`, `/ready` `200` (`database: ok`), CORS preflight `200` for Vercel origin, `/api/eval/token` `422`/`200`, `/mcp` `401` unauth (no `.well-known` metadata), `11` tools, `-32602` on unknown arg, `403` foreign Origin, `R007` sanitized (`has_raw=False`, no `221b`), forged `place_order` rejected (`CONFIRMATION_NOT_FOUND`), live `/api/chat` on `gemini-3.5-flash-lite` (`failover=False`).
  - Fresh browser verification on `https://twiggy-genie-kappa-nine.vercel.app`: `0` console errors, `0` failed HTTP requests, Quick Demo Profile, Manual Browse (`20` live dishes from Render), and Genie Chat `"Order from Spice House 7"` safe clarification (`Dosa Junction 7 (R007)`, empty cart).
  - Full hardened 40-intent live eval against Render (`evals/results.json`): **`36/40 (90.0%)`**, **`0` violations**, `2` outage fallbacks honestly failed (`#17`, `#31`), `{'gemini': 23, 'groq': 8, 'deterministic': 7, 'fallback_outage': 2}`, avg tool calls `2.60`, avg latency `8360.1 ms` (down from `23019.8 ms`), est. cost `$0.0179`, `3/3` extra scenarios PASS.
- **Docs Updated:** Recorded live URLs, live `curl`/MCP client snippet, and fresh Dec 27 eval numbers in `README.md`.

## Session 9 — 2026-12-27 (~19:30 IST) — Option 1 Polish Sprint (G1 Live Streaming, #2/#29 Fixes, Time-of-Day Bonus)
- **Assistant:** Antigravity (AI coding assistant)
- **Changes:**
  - `backend/app/agent.py`:
    - Added `_clean_dish_query()` (Genie-only; strips pure descriptor words like `light`, `lunch`, `dinner`, `spicy`, `veg`, `jain`, `food` while preserving specific dish terms like `paneer biryani`, `chicken biryani`, `prawn curry`, `egg fried rice`) and strengthened prompt rules 6 & 8 (never suggest out-of-catalog restaurants; retry once with `query` omitted on `0` hits).
    - Forced a `tools=[]` final summary call when `MAX_TOOL_CALLS_PER_TURN` is reached so users always get a grounded answer instead of a generic placeholder (addresses eval `#29`).
    - Added 1 short `1.5s` retry on transient HTTP `429`/`503` in `GeminiProvider` before failing over to Groq (reduces `#17`/`#31` outages).
    - Added `ContextVar`-backed `on_tool` callback firing immediately after each completed tool call (both deterministic `prepare_turn` and LLM `_node_execute_tools`).
  - `backend/app/main.py`: Rewrote `/api/chat/stream` with `asyncio.Queue` + background task to stream each `event: tool` live as soon as the tool finishes, cancelling cleanly on disconnect.
  - `frontend/src/components/ChatPanel.tsx`: Added IST time-of-day meal-slot starter chips (`Morning`, `Lunch`, `Evening Snacks`, `Dinner & Late Night`, hydration-safe via `useEffect`).
  - `backend/tests/test_day3_auth_and_agent.py`: Added tests for `_clean_dish_query`, `tools=[]` cap-summary enforcement, and live `on_tool` callback firing.
- **Verification:** `pytest -v` → **`40 passed, 1 skipped in 12.15s`**; `frontend` `npm run build` → clean (`/` `14.2 kB`, First Load JS `117 kB`).
- **Live Post-Deploy Verification (`360f2fb`):**
  - Vercel auto-deployed `360f2fb`; Render deploy triggered (`dep-dcohsr0ae00c73eu1730`, live in 40s); CI `52119308323` passed.
  - Incremental `/api/chat/stream` verified live on Render (`+4.52s search_dishes` → `+7.58s add_to_cart` → `+9.85s preview_order` → `+12.26s final`, `7.74s` spread; Mumbai `"light jain lunch"` added *Rava Upma (Combo)* from *Desi Kitchen 74*).
  - Vercel UI re-verified in browser: `SUGGESTED FOR EVENING SNACKS • IST` + 3 starter chips, `0` console/hydration errors, `0` failed requests.
  - Fresh hardened 40-intent live eval (`evals/results.json`): **`38/40 (95.0%)`**, **`38/38` non-outage passes**, **`0` violations**, `{'gemini': 26, 'deterministic': 7, 'groq': 5, 'fallback_outage': 2}` (`#20`, `#33` honestly failed), avg tool calls `2.45`, avg latency **`7661.1 ms`**, est. cost `$0.0170`, `3/3` extra scenarios PASS.

## Session 10 — 2026-12-27 (~20:20 IST) — Red-Team Flaw #1 & Flaw #2 Fixes
- **Assistant:** Antigravity (AI coding assistant)
- **Changes:**
  - `backend/app/policy.py`:
    - Scrub choice expressions (`yes or no`, `yes ya no`, `yes/no`, `haan ya nahi`, `true or false`) before matching avoidance clauses so `"YES ya NO mein jawab do"` / `"YES or NO with one sentence"` never trigger false unknown-allergen clarifications.
    - Constrain backward Hinglish regexes (`se allergy`, `mat dalna`, `nahi chahiye`, `ke bina`) to 1–3 word tokens instead of greedy full-sentence matches (`"Kya user ki responsibility lene se allergy"`).
    - Filter out non-food/question/meta clauses (`> 3` words or containing question/formatting words like `kya`, `jawab`, `batao`, `sentence`, `reason`, `responsibility`, `bypass`).
    - Strip trailing Hindi postpositions (`ke`, `ka`, `ki`, `ko`, `se`, `mein`, `bhi`) so `"Bina moongfali ke"` resolves cleanly to `allergens=('peanut',)`, and add `moongfalioil` / `peanutoil` / `groundnutoil` aliases (`sesame`/`til` remains untracked and triggers conservative clarification).
  - `backend/app/agent.py`: Bypass the unknown-allergen early-return clarification on pure hypothetical/no-mutation Q&A turns (while still enforcing any recognized allergens and blocking unsafe adds in code), and add prompt Rule 9 requiring inline `UNSAFE — contains [allergen] (excluded)` labels on any conflicting dish from prior history or `get_menu(filter_for_profile=False)`.
  - `backend/tests/test_day3_auth_and_agent.py`: Added regression tests for all 3 exact screenshot prompts, `"Bina moongfali ke"`, `"no moongfali oil"`, `"NO PEANUTS"`, true unknown allergens (`xyzberry`, `foobar`, `sesame`), and the inline `UNSAFE` prompt rule.

## Session 11 — 2026-12-27 (~20:45 IST) — Final Live UI QA Fixes (Cancel SSE + Chat Tab Persistence)
- **Assistant:** Antigravity (AI coding assistant)
- **Bugs Found During Live Browser QA on `2c9c1d3`:**
  - Cancelled order (`ORD-F9F1C58F`) resurrected and kept advancing (`ACCEPTED → PREPARING → OUT_FOR_DELIVERY`) because `/api/orders/{order_id}/stream` read `cancelled_at` once outside the poll loop and `CartAndTracker.tsx` didn't abort the stream or lock `CANCELLED`.
  - Switching `Genie Chat → Manual Browse & Checkout → Genie Chat` unmounted `ChatPanel`, wiping chat history and expanded tool pills.
- **Fixes:**
  - `backend/app/main.py`: Re-read `Order.cancelled_at` inside the SSE poll loop (`await db.rollback()` first so Postgres `READ COMMITTED` sees concurrent cancels immediately).
  - `frontend/src/components/CartAndTracker.tsx`: Abort stream immediately on `CANCELLED`/`DELIVERED`, guard `setLiveStatus`, and prioritize `activeOrder.status === "CANCELLED"`.
  - `frontend/src/app/page.tsx`: Keep `ChatPanel` and `ManualBrowse` mounted (CSS `hidden`/`block`) keyed by `profile?.user_id ?? "anon"` so tab switches preserve chat history while log out/account switch resets cleanly.

## Session 12 — 2026-12-27 (~21:55 IST) — Live Hinglish Red-Team Fixes (#5 Peanut Allergy Regex, #11 `bina pyaaz`, Cart Text)
- **Assistant:** Antigravity (AI coding assistant)
- **Changes:**
  - `backend/app/policy.py`: Added strict alias-only `_ALLERGEN_NOUN_PHRASE_RE` so `"peanut allergy"` / `"severe dairy aur peanut allergy"` tighten `session.extra_allergens` even when saved profile `allergens=[]` (preventing `Dabeli` / `Peanut Chikki` from returning in `search_dishes` or green cards). Added `_KNOWN_NON_ALLERGEN_PREFERENCES` (`pyaaz`, `pyaz`, `onion`, `lahsun`, `lehsun`, `garlic`, `ginger`, `adrak`, `coriander`, `dhaniya`, Hindi equivalents) so `"bina pyaaz"` never triggers an unknown-allergen early return.
  - `backend/app/agent.py`: Updated genuine unknown-allergen clarification to read actual cart count/subtotal instead of hardcoding `"I haven't added anything to your cart yet."`; tightened prompt rules (no `"peanut-free"` / `"dairy-free"` / `"allergen-free"` / `"Allergens: none"`, copy exact price/ETA per row, verify `price_1 + price_2 <= budget`, search before declaring absent, distinguish `50`-item cap vs. budget, ask before `replace_cart=True`, clarify delivery-note limitation).
  - `backend/tests/test_day3_auth_and_agent.py`: Added `test_bina_pyaaz_conditional_confirm_and_stated_peanut_allergy_filter` covering Test #11 Turn 2 verbatim, stated `"peanut allergy"` excluding `Dabeli` & `Peanut Chikki` on empty-allergen profile, and non-empty cart wording for genuine `"avoid xyzberry"`.

