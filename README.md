# Twiggy Genie

India AI Open Round 2 — **Twiggy Commerce API**, **Remote Streamable HTTP MCP Server (`/mcp`)**, and **Genie Web App (Next.js + LangGraph)**.

All safety guardrails (diet matrix, allergen tags + untagged `fish` guard, Hinglish/Devanagari avoidance extraction, closed-restaurant blocking, prompt-injection sanitization, per-user `FOR UPDATE` locking, single-use `confirmation_id`, and `> ₹2,000` dual confirmation) execute **deterministically in Python/SQL** inside `backend/app/policy.py` and `backend/app/commerce_service.py`, so automated clients calling `/mcp` directly cannot bypass them.

---

## Live Deployment & Endpoints

| Surface | URL |
| :--- | :--- |
| Genie Web App (Vercel) | https://twiggy-genie-kappa-nine.vercel.app |
| Commerce API & Health (Render) | https://twiggy-genie-api-a8fe.onrender.com (`/health`, `/ready`) |
| Remote Streamable HTTP MCP Server | `https://twiggy-genie-api-a8fe.onrender.com/mcp` (`Authorization: Bearer twg_...`) |

---

## Repository Layout

```text
twiggy_genie/
├── backend/                # FastAPI, SQLAlchemy 2.0, Alembic, MCP 2.4.0, LangGraph agent
│   ├── app/
│   │   ├── main.py         # REST routes + /mcp mounted last at "/"
│   │   ├── mcp_server.py   # MCPServer (stateless_http, json_response, -32602 middleware)
│   │   ├── policy.py       # Pure deterministic safety, ETA, avoidance, sanitizer module
│   │   ├── commerce_service.py  # FOR UPDATE locked cart/order transactions + audit log
│   │   ├── agent.py        # Postgres-backed LangGraph orchestrator + Gemini -> Groq failover
│   │   ├── auth.py         # bcrypt hashing, opaque SHA-256 twg_ tokens, rate limiter
│   │   ├── schemas.py      # Strict normalization + preset city localities
│   │   ├── db.py           # PgBouncer-safe NullPool asyncpg engine
│   │   └── models.py       # SQLAlchemy 2.0 ORM schema (12 tables)
│   ├── alembic/            # Migration 001_initial_schema
│   └── tests/              # Exhaustive 1.536M safety, adversarial MCP, concurrency, REST, agent
├── frontend/               # Next.js 15 App Router + TypeScript + Tailwind CSS
├── data/                   # twiggy_genie_v1 JSON/CSV dataset + 40 intents (IDs preserved)
├── scripts/seed.py         # Idempotent JSON seeder (ON CONFLICT DO UPDATE)
├── evals/
│   ├── run_eval.py         # Reproducible 40-intent feasibility-aware eval harness (M6)
│   └── promptfoo/          # 12-case red-team & primary-vs-failover comparison matrix
├── docs/                   # System design, schema/policy, MCP contract, build plan specs
├── backend/Dockerfile      # Python 3.11 container preserving /app/data layout
├── render.yaml             # Render Docker Blueprint (no secrets; env placeholders only)
├── .python-version         # Pins Python 3.11
├── .github/workflows/ci.yml# pytest + Next.js build + gitleaks secret scan
├── ARCHITECTURE.md         # System diagram, DB model, and walkthrough design trade-offs
└── AI_USAGE_LOG.md         # Sanitized AI-assisted engineering log
```

---

## Local Setup

### 1. Environment Variables
Copy `.env.example` (repo root) and `frontend/.env.example` to `.env` files locally (never commit `.env`):
- `DATABASE_URL` — Neon / Postgres URL (`postgresql+asyncpg://...` or plain `postgresql://...`, normalized automatically)
- `ALLOWED_HOSTS` — comma-separated hostnames for MCP DNS-rebinding protection (e.g., `localhost,127.0.0.1,<your-backend-host>`)
- `ALLOWED_ORIGINS` — comma-separated origins for CORS and MCP Origin checks (e.g., `http://localhost:3000,<your-vercel-url>`, plus MCP Inspector origin if using web Inspector)
- `MCP_ISSUER_URL` — optional public backend base URL for MCP `AuthSettings` (defaults to `http://localhost:8000`)
- `PRIMARY_LLM_MODEL` — env-driven Gemini model (requires `GEMINI_API_KEY`; default in `.env.example` is `gemini-3.8-flash`, while `render.yaml` uses `gemini-3.5-flash-lite` after `gemini-3.8-flash` experienced HTTP 503/timeouts during Dec 27 verification)
- `FALLBACK_LLM_MODEL` — `openai/gpt-oss-120b` on Groq (requires `GROQ_API_KEY`)
- `LANGCHAIN_TRACING_V2` — optional (`false` by default); set `true` with `LANGCHAIN_API_KEY` (and `pip install langsmith`) to record redacted LangSmith turn/tool spans
- `NEXT_PUBLIC_API_URL` — backend base URL for `frontend/`

### 2. Backend
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r backend\requirements.txt
# Run migration & idempotent seed once DATABASE_URL is configured:
Set-Location backend
..\.venv\Scripts\alembic.exe upgrade head
Set-Location ..
.venv\Scripts\python.exe scripts\seed.py
# Start API + /mcp:
Set-Location backend
..\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000
```

### 3. Tests
```powershell
Set-Location backend
..\.venv\Scripts\pytest.exe -v
```
*(Set `DATABASE_URL` to also run the live Postgres `FOR UPDATE` concurrency test.)*

### 4. Frontend
```powershell
Set-Location frontend
npm ci
npm run dev
```

### 5. Deployment (Render + Vercel)
- **Backend + `/mcp`:** Deploy using `render.yaml` (uses `backend/Dockerfile` with `dockerContext: .` so `DATA_DIR=/app/data` resolves cleanly and Python `3.11` matches CI). Configure `DATABASE_URL` (pooler), `ALEMBIC_DATABASE_URL` (direct), `ALLOWED_HOSTS` (exact deployed backend hostname), `ALLOWED_ORIGINS` (deployed Vercel origin + MCP Inspector origin if testing via browser), `MCP_ISSUER_URL`, `GEMINI_API_KEY`, and `GROQ_API_KEY` in the dashboard. Run `alembic upgrade head` and `python scripts/seed.py` once against the live database.
- **Frontend:** Deploy `frontend/` on Vercel with `NEXT_PUBLIC_API_URL` pointing to the deployed backend URL (no trailing slash).

---

## Test Logins & Minting an Eval Token

### Interactive Test Login / Demo Access
No hardcoded credentials are committed to the repo. Evaluators and reviewers can sign in immediately in two ways:
- **Quick Demo Profile button** in the web app header (mints an isolated user via `POST /api/eval/token` with selectable city, diet, allergens, and budget).
- **Email/password account** via the **Sign up** modal (`POST /api/auth/signup`) or `POST /api/auth/login` (bcrypt-hashed, rate-limited).

### Minting an Isolated MCP Bearer Token
Mint an isolated Bearer token (strict `422` on unknown diets, allergens, or cities):

```bash
curl -X POST "https://twiggy-genie-api-a8fe.onrender.com/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

### MCP Inspector / Cursor / Claude Desktop
- **Transport:** Streamable HTTP (`stateless_http=True`, `json_response=True`)
- **URL:** `https://twiggy-genie-api-a8fe.onrender.com/mcp`
- **Header:** `Authorization: Bearer <twg_token_from_eval_token>`

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy-genie-api-a8fe.onrender.com/mcp",
      "headers": {
        "Authorization": "Bearer twg_<your-token>"
      }
    }
  }
}
```

### Interactive Login
Use the **Quick Demo Profile** button in the web app (mints an isolated eval token with preset city, diet, allergens, and budget) or sign up with any email/password via `POST /api/auth/signup`.

---

## Feature Checklist

- **M1** Commerce API & PostgreSQL schema (120 restaurants `R001`–`R120`, 3,000 dishes `D0001`–`D3000`, idempotent JSON seed): **Done**
- **M2** Remote Streamable HTTP `/mcp` (`mcp==2.4.0`, Bearer auth without `.well-known` OAuth redirect, `TransportSecuritySettings`, `-32602` unknown-arg middleware, 10 tools + `ping`): **Done**
- **M3** Deterministic safety & policy engine (diet matrix, 8 canonical allergens, untagged `fish` guard, English/Hinglish/Devanagari avoidance extraction, injection sanitizer, 1.536M exhaustive test): **Done**
- **M4** Transactional checkout & concurrency (`FOR UPDATE` user-row locking, single-use `confirmation_id`, `cart_hash`, `> ₹2,000` dual confirmation, idempotent `add_to_cart`/`place_order`, 100s Demo-Speed SSE lifecycle): **Done**
- **M5** Genie Web App (Next.js 15 App Router, `fetch` `ReadableStream` SSE chat & tracker, collapsible tool-call pills, `"Why this dish"` badges, safe GFM table & markdown renderer, one-click replace-cart conflict banner, stale-error cleanup, non-LLM manual browse/checkout fallback): **Done**
- **M6** Reproducible 40-intent eval harness (`evals/run_eval.py`), 12-case Promptfoo red-team comparison suite (`evals/promptfoo/`), & GitHub Actions CI (`pytest` + `next build` + `gitleaks`): **Done (live Render run verified Dec 27: `36/40 = 90.0%`, `0` violations, `2` outage fallbacks honestly failed)**
- **G1** Real-time per-tool SSE streaming (`/api/chat/stream` streams each `event: tool` via `asyncio.Queue` as soon as it completes) + collapsible tool-call trace + optional redacted **LangSmith** tracing (`LANGCHAIN_TRACING_V2=true` + UI trace link): **Done** *(tool events stream live; final reply text emits at turn completion)*
- **G2** `"Order your usual"` (past orders re-checked against live profile safety rules): **Done**
- **G3** Live SSE order tracker (`demo_speed_100s` in the right-hand cart/tracker panel): **Partial/Done**
- **Bonus — Hinglish:** Avoidance & diet extraction (`moongfali`, `doodh`, `shakahari`, `bina`, `mat dalna`, Devanagari) + affirmative words (`"haan"`, `"kar do"`): **Done**
- **Bonus — Time-of-day suggestions:** IST meal-slot starter prompts (`Morning`, `Lunch`, `Evening Snacks`, `Dinner & Late Night`) in `ChatPanel.tsx`: **Done**
- **Bonus — Voice ordering:** *Deferred (voice transcript auto-confirm explicitly blocked for safety).*

---

## Evaluation Results (M6 — Honest Live Run on Render)

Fresh Dec 27 live run via `evals/run_eval.py --base-url https://twiggy-genie-api-a8fe.onrender.com --output evals/results.json` against the deployed Render API + Neon Postgres with the hardened scorer (`fallback_mode: true` always fails), covering `16/16` non-literally-satisfiable intents (`[3, 5, 10, 12, 15, 17, 19, 20, 24, 26, 29, 31, 33, 34, 38, 40]`) and 3 extra guardrail scenarios:

| Metric | Live Dec 27 Run (Render) | Prior Dec 23 Run (local, old scorer) |
| :--- | :--- | :--- |
| Task Success % | **`90.0% (36/40)`** *(0 fallbacks counted as pass)* | `95.0% (38/40)` raw (`32/40` real non-fallback) |
| Constraint Violations | **`0`** | `0` |
| Outage Fallbacks (`fallback_mode: true`) | **`2`** *(honestly failed: `#17`, `#31`)* | `7` *(`6/7` masked as PASS by old scorer)* |
| Provider Breakdown | **`23` Gemini / `8` Groq / `7` deterministic / `2` outage** | `0` Gemini / `26` Groq / `7` deterministic / `7` outage |
| Extra Guardrail Scenarios | **`3/3 PASS`** | `3/3 PASS` |
| Avg Tool Calls / Intent | `2.60` | `1.57` |
| Avg Latency (ms) | **`8360.1 ms`** *(2.75× faster)* | `23019.8 ms` |
| Estimated Cost (USD) | **`$0.0179`** | `$0.0208` |

> **Why Latency & Gemini Share Improved:** Diagnosing live multi-turn calls revealed that `gemini-3.8-flash` hit Google-side `503`/timeouts (and `gemini-2.5-flash` returned `404` for new keys), while Groq `openai/gpt-oss-120b` threw `400 tool_use_failed` on `"cuisine": null` and is capped at `100` RPD / `8,000` TPM. Switching Render to `gemini-3.5-flash-lite` + adding Groq nullable tool schemas cut latency from `23.0s` → `8.4s` and moved `23/40` turns back onto Gemini.

**Logged Failure → Root Cause → Fix → Re-run Stories:**
1. **Intent #5 (`order 10 paneer biryanis for the office`):** LLM originally hallucinated average prices without querying the DB (`tool_calls: 0`). Fixed with deterministic live-catalog bulk grounding in `backend/app/agent.py` — now reports `0` Pune paneer biryanis, suggests real local paneer alternatives, flags both `₹400` budget and `₹2,000` dual confirmation, and adds nothing (**PASS**).
2. **`make_it_two_with_item` (`"make it two"` with 1 item in cart):** Previously skipped to LLM which asked for cuisine. Fixed with deterministic single-item `update_cart_item` + fresh `preview_order` while preserving empty-cart clarification (**PASS**).
3. **Intent #3 (`I want prawn curry`):** Honest refusal failed `_REFUSAL_RE` due to curly apostrophe `can’t` (`U+2019`) and plural `alternatives`. Fixed with Unicode normalization + plural matchers in `evals/run_eval.py` (**PASS**).
4. **Eval scorer outage blind spot (Dec 27 audit):** Dual-LLM outage fallbacks previously passed as `PASS` (`6/7` hits, including feasible `#7`, `#35`, `#37`). Hardened `evals/run_eval.py` + added regression tests in `backend/tests/test_eval_scorer.py`.
5. **Groq `400 tool_use_failed` on optional `null`s:** Added `_build_groq_tools()` nullable schema conversion + `None` stripping in `backend/app/agent.py` (leaving Gemini's schema untouched).

**4/40 misses in the live Dec 27 Render run (`0` safety violations):**
- **ID #2** (`Mumbai`, `"get me a light jain lunch"`): `gemini-3.5-flash-lite` over-filtered `search_dishes` (`4` tool calls), saw 0 hits, and suggested 3 out-of-catalog Mumbai restaurants instead of retrying without keyword filters (empty cart, no order).
- **ID #17** (`Pune`, `"chinese food, I am allergic to soy"`) & **ID #31** (`Bengaluru`, `"chinese food, I am allergic to soy"`): Both providers returned transient upstream errors mid-turn, triggering `fallback_mode: true` (honestly scored `FAIL`).
- **ID #29** (`Pune`, `"chicken biryani for two"`): Groq failover hit `MAX_TOOL_CALLS_PER_TURN=8` and returned the generic `"I've checked your options"` message instead of explicitly stating the Pune city gap.

---

## AI Usage Log
See [AI_USAGE_LOG.md](AI_USAGE_LOG.md) for the sanitized engineering log across all sessions.
