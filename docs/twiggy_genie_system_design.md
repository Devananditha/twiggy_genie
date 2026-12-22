# Twiggy Genie — System Design & Production Specification

> **For AI Coding Agents (Antigravity / Cursor / Copilot):** Treat this file and its companion docs (`DB_AND_POLICY_SPEC.md`, `MCP_AND_API_CONTRACT.md`, `BUILD_PLAN_AND_EVALS.md`) as **hard contracts**. Do NOT invent alternative tool names, loosen guardrails, swap pinned library versions, or change model IDs without explicit user approval.

---

## 1. Mission & Evaluation Reality
Twiggy Genie is a 3-part food-ordering platform across 6 Indian cities (Bengaluru, Mumbai, Delhi, Hyderabad, Chennai, Pune) seeded with 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`):
1. **Twiggy Commerce API** (FastAPI + PostgreSQL)
2. **Twiggy Remote MCP Server** (Streamable HTTP at `/mcp`, authenticated per user)
3. **Genie Web App** (Next.js + LangGraph agent calling the exact same tools)

**Critical Grading Constraint:** Automated hidden tests connect **directly to `/mcp`** using tokens from `POST /api/eval/token`, completely bypassing the Genie web UI and system prompt. Therefore, **every safety guardrail MUST execute in deterministic Python/SQL inside `policy.py` and `commerce_service.py`**, never in prompts alone.

**Uptime & Repo Rules:**
* Deadline: **Sun Dec 27, 2026, 11:59 PM IST**. Live deployment must stay online in incognito mode through **Jan 31, 2027**.
* Public GitHub repo created after Dec 21, 2026, with meaningful commits across all 5 days, zero secrets in git history, `.env.example`, `README.md`, `ARCHITECTURE.md`, and CI tests.

---

## 2. High-Level Architecture

```text
+---------------------------+        +----------------------------------------+
| External MCP Clients      |        | Genie Web App (Next.js on Vercel)      |
| (Claude Desktop, Cursor,  |        | - Streaming Chat (fetch ReadableStream)|
|  MCP Inspector, Grader)   |        | - Collapsible Tool-Call Trace Pills    |
+-------------+-------------+        | - Live Cart Panel + Confirm Button     |
              |                      | - Live Order Tracker (SSE, Demo Speed) |
              | Streamable HTTP      | - Non-LLM Browse/Checkout Fallback UI  |
              | POST /mcp            +-------------------+--------------------+
              | Authorization: Bearer <token>            | HTTPS / fetch-SSE
              |                                          v
              |                      +----------------------------------------+
              |                      | Genie Agent Orchestrator (LangGraph)   |
              |                      | - Primary: gemini-3.8-flash (env var)  |
              |                      | - Fallback: Groq openai/gpt-oss-120b   |
              |                      | - Failover on 404/429/5xx, resumes     |
              |                      |   from recorded tool results           |
              |                      | - CANNOT invoke place_order directly   |
              |                      +-------------------+--------------------+
              v                                          v
+-----------------------------------------------------------------------------+
| FastAPI Single Always-On Service (Railway / Fly.io / Render)                |
|                                                                             |
|  GET  /health               (process liveness — no DB call)                 |
|  GET  /ready                (DB readiness — SELECT 1)                       |
|  POST /api/eval/token       (creates fresh isolated eval user + token)      |
|  /api/auth/*                (signup, login, logout/revoke, profile)         |
|  /api/commerce/*            (direct UI browse/cart/checkout fallback)       |
|  /api/chat/*                (Genie SSE chat + explicit confirm endpoint)    |
|  /mcp                       (Mounted LAST at "/" via mcp==2.4.0 SDK)        |
|                                                                             |
|  +-----------------------------------------------------------------------+  |
|  | Shared Domain & Policy Layer (app/policy.py + app/commerce_service.py)|  |
|  | - Diet & Allergen Hard Gate      - User-Row FOR UPDATE Locking        |  |
|  | - Hinglish/Devanagari Allergens  - Single-Use confirmation_id + Hash  |  |
|  | - Session Constraint Tightener   - > ₹2,000 Dual-Confirmation Gate    |  |
|  | - Closed-Restaurant & ETA Math   - Idempotent add_to_cart/place_order |  |
|  | - Injection Sanitizer            - Stateless 100s Demo Order Engine   |  |
|  | - Guardrail Audit Logger         - Strict Per-User Isolation          |  |
|  +-----------------------------------+-----------------------------------+  |
+--------------------------------------|--------------------------------------+
                                       v
                        +-----------------------------+
                        | PostgreSQL (Neon / Supabase)|
                        | Alembic migrations +        |
                        | Idempotent JSON seed        |
                        +-----------------------------+
```

---

## 3. Pinned Tech Stack & Model IDs (DO NOT CHANGE)

* **Python:** `3.12`
* **Backend:** `fastapi`, `uvicorn[standard]`, `pydantic>=2.8`, `sqlalchemy[asyncio]>=2.0`, `asyncpg`, `alembic`, `passlib[argon2]` (or `bcrypt`), `httpx`
* **MCP SDK:** **`mcp==2.4.0`** (pin exact version; `FastMCP` does not exist in 2.x—import `MCPServer` from `mcp.server` and `TransportSecuritySettings` from `mcp.server.transport_security`)
* **Agent:** `langgraph`, `google-genai`, `groq` (or OpenAI-compatible Groq client)
* **Frontend:** Next.js (App Router) + TypeScript + Tailwind CSS on Vercel
* **LLM Models (Configured via `.env`, NEVER hardcoded):**
  * `PRIMARY_LLM_MODEL=gemini-3.8-flash` *(DO NOT use `gemini-2.5-flash` — retired Dec 1, 2026)*
  * `FALLBACK_LLM_MODEL=openai/gpt-oss-120b` *(Groq; DO NOT use `llama-3.3-70b-versatile` — shut down Aug 16, 2026)*
  * **Failover trigger:** Switch to fallback on HTTP `404`, `429`, `500`, `502`, `503`, `504`, or timeout (`LLM_TIMEOUT_SECONDS=25`).
  * **No duplicate side-effects on failover:** Persist every completed tool call + result to Postgres before the next LLM call. On failover, resume from the persisted message + tool-result history rather than replaying the user's turn from scratch.

---

## 4. Production Configuration Rules (Verified Landmines)

### 4.1 MCP Server Mounting in FastAPI (`mcp==2.4.0`)
1. **Stateless + JSON responses:** Create the Streamable HTTP app with `stateless_http=True` and `json_response=True` (so plain `httpx` clients calling `.json()` succeed without SSE parsing failures).
2. **Mount at `"/"` LAST:** `mcp.streamable_http_app(...)` registers `/mcp` internally. Mount `app.mount("/", mcp_app)` **after** all `/api/*`, `/health`, and `/ready` routes so `/mcp` serves cleanly with zero `307` redirects or `/mcp/mcp` double paths.
3. **Wire Lifespan:** FastAPI's `lifespan` MUST enter `async with mcp.session_manager.run(): yield`—otherwise `/mcp` throws `500 RuntimeError: Task group is not initialized`.
4. **DNS Rebinding / Host Protection:** Pass explicit `TransportSecuritySettings(allowed_hosts=[...], allowed_origins=[...])` loaded from env vars (`ALLOWED_HOSTS`, `ALLOWED_ORIGINS`) to `streamable_http_app()`. Never use `host="0.0.0.0"` alone to bypass `421 Invalid Host header`, as that accepts foreign origins.
5. **CORS:** Allow `GET, POST, DELETE, OPTIONS`, headers `Authorization, Content-Type, Mcp-Session-Id, Mcp-Protocol-Version`, and expose `Mcp-Session-Id`.
6. **Bearer Auth without OAuth Redirects:** Use `TokenVerifier` with `resource_server_url=None` (or Starlette ASGI Bearer middleware on `/mcp`) so valid `Authorization: Bearer <token>` succeeds, missing/invalid tokens return `401`, and no `.well-known` OAuth redirect breaks automated clients.

### 4.2 PostgreSQL + `asyncpg` Behind Transaction Poolers (Neon / Supabase)
* Use `poolclass=NullPool` with SQLAlchemy async engine when connecting through PgBouncer/Neon transaction pooling.
* Pass `connect_args={"statement_cache_size": 0, "prepared_statement_name_func": lambda: f"__asyncpg_{uuid4()}__", "server_settings": {"statement_timeout": "10000"}}` to prevent `DuplicatePreparedStatementError` and runaway queries.
* Migrations via **Alembic**; seeding via idempotent `ON CONFLICT (id) DO UPDATE` on `restaurants` and `dishes` only (never truncate `users`, `cart_items`, or `orders`).

---

## 5. Security & Reliability Checklist
* **Tokens:** Opaque random tokens (`twg_` + 32 URL-safe bytes), stored as **SHA-256 hex** in `api_tokens`. Support logout/revocation. Redact `Authorization` headers in all logs and tool traces.
* **SSE Auth:** Never put Bearer tokens in URL query strings. Frontend streams `/api/chat` and `/api/orders/{id}/stream` using `fetch()` + `ReadableStream` with `Authorization: Bearer <token>` header.
* **Session Ownership:** Every `/api/chat` request verifies `chat_sessions.user_id == current_user.id`.
* **Safe Markdown Rendering:** Disable raw HTML (`rehype-raw` OFF) and block remote `<img>` tags in chat replies to prevent XSS or data-exfiltration beacons from injected text.
* **Abuse Limits:** Cap tool calls per agent turn (`MAX_TOOL_CALLS_PER_TURN=8`), rate-limit `/api/auth/login` (e.g., 10/min/IP) and `/api/chat` (e.g., 30/min/user), and keep `/api/eval/token` generous (e.g., 200/min/IP) so automated graders never get throttled.
* **Single Source of Truth:** Store conversation messages, tool traces, session constraints, and `pending_confirmation_id` in Postgres (`chat_sessions` + `chat_messages`), NOT split between in-memory LangGraph checkpointers and DB tables.
* **Quota-Exhaustion Fallback:** If both Gemini and Groq fail, the Genie web UI remains fully usable for browsing restaurants/menus, managing the cart, previewing, and placing orders via `/api/commerce/*`.