# Twiggy Genie — Architecture & Design Trade-offs

## 1. System Architecture

```text
+---------------------------+        +------------------------------------------+
| External MCP Clients      |        | Genie Web App (Next.js 15 on Vercel)     |
| (Inspector, Cursor,       |        | - fetch + ReadableStream SSE Chat        |
|  Claude Desktop, Grader)  |        | - Collapsible Tool-Call Trace Pills      |
+-------------+-------------+        | - "Why this dish" Safety Badges          |
              |                      | - Live Cart + Explicit Confirm Button    |
              | Streamable HTTP      | - Demo-Speed (100s) SSE Order Tracker    |
              | POST /mcp            | - Non-LLM Manual Browse & Checkout Tab   |
              | Bearer twg_...       +---------------------+--------------------+
              |                                            | HTTPS / fetch-SSE
              |                                            v
              |                      +------------------------------------------+
              |                      | LangGraph Genie Agent (app/agent.py)     |
              |                      | - Primary: gemini-3.8-flash (env var)    |
              |                      | - Fallback: Groq openai/gpt-oss-120b     |
              |                      | - State-resuming failover on 404/429/5xx |
              |                      | - 9 tools ONLY (place_order EXCLUDED)    |
              v                      +---------------------+--------------------+
+-------------------------------------------------------------------------------+
| FastAPI Service (Always-On: Render / Railway / Fly.io)                        |
|                                                                               |
|  GET  /health, /ready          Liveness & DB readiness (SELECT 1)             |
|  POST /api/eval/token          Isolated eval user + SHA-256 twg_ token (422)  |
|  /api/auth/*, /api/profile     bcrypt signup/login, revoke, preset localities |
|  /api/commerce/*               Non-LLM REST wrappers + G2 usual order         |
|  /api/chat, /api/chat/stream   Postgres-backed LangGraph + confirm endpoint   |
|  /api/orders/confirm, /stream  Explicit confirm + 100s Demo-Speed SSE         |
|  /mcp                          Mounted LAST at "/" via mcp==2.4.0             |
|                                (RequireAuth -> TransportSecurity -> -32602)   |
|                                                                               |
|  +-------------------------------------------------------------------------+  |
|  | Shared Domain Layer (app/policy.py + app/commerce_service.py)           |  |
|  | - Diet & 8-Allergen Gate (+ untagged fish)  - User-row FOR UPDATE lock  |  |
|  | - Hinglish/Devanagari Avoidance Parser       - Single-use confirmation  |  |
|  | - Tighten-only Session Constraint Merger     - > ₹2,000 Dual Confirm    |  |
|  | - Injection Sanitizer (8 flagged spots)      - Guardrail Audit Logger   |  |
|  +------------------------------------+------------------------------------+  |
+---------------------------------------|---------------------------------------+
                                        v
                         +-----------------------------+
                         | PostgreSQL (Neon / PgBouncer|
                         | NullPool, stmt_cache=0,     |
                         | command_timeout=10)         |
                         +-----------------------------+
```

---

## 2. PostgreSQL Data Model (12 Tables, Alembic `001_initial_schema`)

| Table | Purpose |
| :--- | :--- |
| `users` | Profile, preset locality `(lat, lng)`, `diet`, `allergens[]`, `default_budget`, bcrypt `password_hash`, `is_eval_user`. |
| `api_tokens` | SHA-256 hex `token_hash` (never raw `twg_` token), `revoked_at`, `expires_at`. |
| `restaurants` | `R001`–`R120` preserved; stores `description_raw`, sanitized `description_clean`, and `has_injection_flag`. |
| `dishes` | `D0001`–`D3000` preserved; `spice_level` `0..5` (430 zero-spice rows), `veg_type`, `jain_friendly`, `allergens[]`. |
| `cart_items` | Active single-restaurant cart per user (`quantity BETWEEN 1 AND 50`), keyed by `(user_id, dish_id)`. |
| `idempotency_keys` | Deduplicates retried `add_to_cart` calls per `(user_id, operation, idempotency_key)`. |
| `order_confirmations` | Single-use, 10-min TTL, bound to `(user_id, cart_hash, total_amount, delivery_address)` with `voided_at` / `used_at`. |
| `orders` & `order_items` | Immutable snapshot of placed order; lifecycle derived deterministically from `placed_at` (no background timers). |
| `chat_sessions` | Single source of truth for Genie: `extra_allergens`, `session_diet`, `session_budget`, `pending_confirmation_id`, `high_value_stage`. |
| `chat_messages` | Persisted `user`, `assistant`, and `tool` messages (with redacted `tool_args` / `tool_result`) for failover resumption. |
| `guardrail_audit_logs` | Redacted security/policy audit trail (`mcp`, `genie`, `rest`) recording blocked adds, ownership denials, and injection reads. |

---

## 3. Key Design Trade-offs (Walkthrough Reference)

### 3.1 Why `confirmation_id` + `cart_hash` + `> ₹2,000` Dual Check Live in Code (vs. MCP Elicitation)
Automated evaluators and many MCP clients connect directly to `/mcp` using **stateless Streamable HTTP (`stateless_http=True`, `json_response=True`)**, which cannot reliably support interactive MCP elicitation round-trips across every client.
- **Decision:** Keep confirmation enforcement purely inside PostgreSQL + `commerce_service.py`:
  - `preview_order` voids prior unused confirmations and mints a single-use 10-min `confirmation_id` bound to `sha256(sorted((dish_id, qty, live_price)) + delivery_address)`.
  - `place_order` acquires `SELECT id FROM users WHERE id = :id FOR UPDATE`, verifies ownership, expiry, `cart_hash`, live `is_open`/diet/allergens, and requires `confirm_high_value=True` when `total_amount > 2000`.
  - Calling `place_order` twice with the same used `confirmation_id` is idempotent and returns the original order without creating a duplicate.
- **Trade-off:** External MCP clients must perform an explicit `preview_order` → `place_order` two-step instead of relying on server-pushed elicitation prompts, in exchange for 100% deterministic safety across Inspector, Cursor, Claude Desktop, and headless graders.

### 3.2 How Genie Decides to Ask vs. Act (and Why `place_order` Is Excluded from the LLM)
- **LLM tool binding:** Genie's LangGraph agent is bound to **9 tools only**. `place_order` is absent from both `LLM_TOOL_SCHEMAS` and the tool dispatcher (`LLM_PLACE_ORDER_BLOCKED`). Even a prompt-injected or hallucinating model cannot place an order on its own.
- **Ask vs. Act:**
  - *Act* on unambiguous feasible requests (search safe dish, `add_to_cart`, `preview_order`, present `"Why this dish"` summary with `"no listed [allergen]"` wording).
  - *Ask 1 clarifying question* on empty-cart contextual edits (`"make it two"`), unrecognized avoidance terms (`"avoid sesame"`), or ambiguous Bengaluru `"Spice House 7"` (mentions `Dosa Junction 7` / `R007` without adding silently).
  - *Refuse + alternative* on 100%-blocked categories or city gaps (Pune biryani, soy-allergic Chinese, egg-allergic egg fried rice, Mumbai/Hyderabad desserts).
- **Exact-match confirmation gate:** In chat, `place_order` runs ONLY when `pending_confirmation_id` is active AND `message.strip().lower()` matches the exact allowlist (e.g., `"yes"`, `"confirm order"`, `"haan"`, `"kar do"`). Ambiguous replies like `"yes, but make it spicy"` clear `pending_confirmation_id` and route back to the LLM. Voice-mode messages never auto-confirm from transcript text.

### 3.3 Midnight-Grading Safeguard, PgBouncer `NullPool`, & Failover State-Resume
- **Authoritative `is_open` vs. `open_hours`:** Live ordering gates strictly on `restaurant.is_open == True` (blocking all 9 closed restaurants) rather than server wall-clock time so overnight grading after 11:00 PM IST never falsely blocks 108/120 restaurants. Cross-midnight parsing (`18:00-02:00`) lives in `policy.is_open_at_ist()` for unit tests, evals, and informational notices.
- **Neon / PgBouncer pooler safety:** `app/db.py` uses `NullPool`, `statement_cache_size=0`, unique `prepared_statement_name_func`, and `command_timeout=10` (avoiding startup `server_settings` rejected by transaction poolers).
- **Stateless failover resume:** Every completed tool call + redacted result is persisted to `chat_messages` before the next LLM call. On HTTP `404`/`429`/`5xx`/timeout from `PRIMARY_LLM_MODEL` (`gemini-3.8-flash`), `GenieAgentRunner` switches to `FALLBACK_LLM_MODEL` (`openai/gpt-oss-120b` on Groq) and rebuilds context from Postgres — combined with turn-scoped `idempotency_key` on `add_to_cart`, retries never double-add items. If both providers fail, the UI falls back cleanly to `/api/commerce/*`.
