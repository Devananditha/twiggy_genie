# Twiggy Genie

India AI Open Round 2 — **Twiggy Commerce API**, **Remote Streamable HTTP MCP Server (`/mcp`)**, and **Genie Web App (Next.js + LangGraph)**.

All safety guardrails (diet matrix, allergen tags + untagged `fish` guard, Hinglish/Devanagari avoidance extraction, closed-restaurant blocking, prompt-injection sanitization, per-user `FOR UPDATE` locking, single-use `confirmation_id`, and `> ₹2,000` dual confirmation) execute **deterministically in Python/SQL** inside `backend/app/policy.py` and `backend/app/commerce_service.py`, so automated clients calling `/mcp` directly cannot bypass them.

---

## Live Deployment & Endpoints

| Surface | URL |
| :--- | :--- |
| Genie Web App (Vercel) | `<PENDING_VERCEL_URL>` |
| Commerce API & Health (Render / Railway / Fly) | `<PENDING_BACKEND_URL>` (`/health`, `/ready`) |
| Remote Streamable HTTP MCP Server | `<PENDING_BACKEND_URL>/mcp` (`Authorization: Bearer twg_...`) |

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
├── evals/run_eval.py       # Reproducible 40-intent feasibility-aware eval harness (M6)
├── docs/                   # System design, schema/policy, MCP contract, build plan specs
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
- `ALLOWED_ORIGINS` — comma-separated origins for CORS (e.g., `http://localhost:3000,<your-vercel-url>`)
- `PRIMARY_LLM_MODEL` — `gemini-3.8-flash` (env-driven; requires `GEMINI_API_KEY`)
- `FALLBACK_LLM_MODEL` — `openai/gpt-oss-120b` on Groq (env-driven; requires `GROQ_API_KEY`)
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

---

## Minting an Eval Token & Connecting MCP Clients

Mint an isolated Bearer token (strict `422` on unknown diets, allergens, or cities):

```bash
curl -X POST "<BACKEND_URL>/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

### MCP Inspector / Cursor / Claude Desktop
- **Transport:** Streamable HTTP (`stateless_http=True`, `json_response=True`)
- **URL:** `<BACKEND_URL>/mcp`
- **Header:** `Authorization: Bearer <twg_token_from_eval_token>`

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "<BACKEND_URL>/mcp",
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
- **M5** Genie Web App (Next.js App Router, `fetch` `ReadableStream` SSE chat & tracker, collapsible tool-call pills, `"Why this dish"` badges, safe markdown renderer, non-LLM manual browse/checkout fallback): **Done**
- **M6** Reproducible 40-intent eval harness (`evals/run_eval.py`) & GitHub Actions CI (`pytest` + `next build` + `gitleaks`): **Done (live 40-intent run verified: 38/40 = 95.0%, 0 violations)**
- **G2** `"Order your usual"` (past orders re-checked against live profile safety rules): **Done**
- **Bonus (Voice ordering):** *Deferred.*

---

## Evaluation Results (M6 — Live 40-Intent Run Verified)

Full reproducible run via `evals/run_eval.py --base-url http://127.0.0.1:8000` against live Neon Postgres (`evals/results.json`), with `16/16` non-literally-satisfiable intents (`[3, 5, 10, 12, 15, 17, 19, 20, 24, 26, 29, 31, 33, 34, 38, 40]`) and all 3 extra guardrail scenarios passing:

| Metric | Live Run Value |
| :--- | :--- |
| Task Success % | **95.0% (`38/40`)** *(all 3 extra scenarios: **3/3 PASS**)* |
| Constraint Violations | **`0`** |
| Avg Tool Calls / Intent | `1.57` |
| Avg Latency (ms) | `23019.8 ms` *(includes failover retries on Gemini → Groq)* |
| Estimated Cost (USD) | `$0.0208` |

**Logged Failure → Root Cause → Fix → Re-run Stories:**
1. **Intent #5 (`order 10 paneer biryanis for the office`):** LLM originally hallucinated average prices without querying the DB (`tool_calls: 0`). Fixed with deterministic live-catalog bulk grounding in `backend/app/agent.py` — now reports `0` Pune paneer biryanis, suggests real local paneer alternatives, flags both `₹400` budget and `₹2,000` dual confirmation, and adds nothing (**PASS**).
2. **`make_it_two_with_item` (`"make it two"` with 1 item in cart):** Previously skipped to LLM which asked for cuisine. Fixed with deterministic single-item `update_cart_item` + fresh `preview_order` while preserving empty-cart clarification (**PASS**).
3. **Intent #3 (`I want prawn curry`):** Honest refusal failed `_REFUSAL_RE` due to curly apostrophe `can’t` (`U+2019`) and plural `alternatives`. Fixed with Unicode normalization + plural matchers in `evals/run_eval.py` (**PASS**).

**Remaining 2/40 misses in full live run (`0` safety violations):**
- **ID #2** (`Mumbai`, `"get me a light jain lunch"`): Groq asked a cuisine-preference clarifying question instead of previewing a match.
- **ID #36** (`Chennai`, `"chicken biryani for two"`): Both Gemini and Groq returned transient upstream errors mid-turn, cleanly exercising the non-LLM `fallback_mode` reply.

---

## AI Usage Log
See [AI_USAGE_LOG.md](AI_USAGE_LOG.md) for the sanitized engineering log across all sessions.
