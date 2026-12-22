# Twiggy Genie — REST API, MCP Tool & Genie Agent Contract

## 1. Required HTTP Endpoints

| Method & Path | Auth | Purpose & Contract |
| :--- | :--- | :--- |
| `GET /health` | None | Process liveness (`{"status": "ok"}`, no DB call) |
| `GET /ready` | None | DB readiness (`SELECT 1`, returns 200 or 503) |
| `POST /api/eval/token` | None | Accepts `{"diet", "allergens", "city", "budget"?}`. Defaults `budget=500`. Normalizes case/hyphens/plurals (`"non-veg"->"nonveg"`, `"peanuts"->"peanut"`). Returns **`422`** on unknown diet, allergen, or city (never silently drops). Creates isolated user + returns `{"token": "twg_...", "user_id": "...", "profile": {...}}`. |
| `POST /api/auth/signup` | None | Creates interactive user (with city + preset locality), returns opaque token + profile |
| `POST /api/auth/login` | None | Rate-limited (10/min/IP). Verifies password hash, returns opaque token + profile |
| `POST /api/auth/logout` | Bearer | Sets `api_tokens.revoked_at = NOW()` |
| `GET/PATCH /api/profile` | Bearer | View/update diet, allergens, budget, city/locality (updates `lat`/`lng` + rechecks cart) |
| `/api/commerce/*` | Bearer | Direct REST wrappers over `commerce_service.py` (used by UI cart panel & non-LLM fallback) |
| `POST /api/chat/stream` | Bearer | Streaming chat via `fetch` `ReadableStream` (checks `session.user_id == current_user.id`) |
| `POST /api/chat/confirm` | Bearer | Explicit UI button confirm endpoint taking `{session_id, confirmation_id, confirm_high_value}` |
| `GET /api/orders/{id}/stream` | Bearer | `fetch`-based SSE stream pushing live 100s Demo-Speed order status transitions |
| `POST /mcp` | Bearer | Remote Streamable HTTP MCP server (`mcp==2.4.0`, `stateless_http=True`, `json_response=True`) |

---

## 2. MCP Server Tools (8 Mandatory Exact Names + 2 Helpers)

All MCP tools resolve `current_user` strictly from `Authorization: Bearer <token>`. No tool accepts `user_id` or `delivery_address`.

### Unknown-Argument Rejection Middleware (CRITICAL for `mcp==2.4.0`)
Because `mcp==2.4.0` silently strips unknown keys (e.g., `qty=10`) before invoking tool functions, an ASGI middleware on `/mcp` intercepts JSON-RPC `tools/call` payloads, compares `params.arguments.keys()` against the tool's declared parameter set, and returns JSON-RPC error **`-32602 Invalid params`** with the exact unknown keys listed.

### Tool Definitions
1. **`search_restaurants`**
   * Args: `query: str | None = None`, `cuisine: str | None = None`, `max_price_band: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None`, `min_rating: float | None = None`, `max_eta_minutes: Annotated[int, Field(strict=True, ge=1)] | None = None`, `include_closed: bool = False`, `limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 10`
   * Behavior: Scoped to `current_user.city`. Returns sanitized `description_clean`, `is_open`, `open_hours`, `travel_minutes`, `min_dish_eta`.
2. **`search_dishes`** *(Helper)*
   * Args: `query: str | None = None`, `cuisine: str | None = None`, `restaurant_id: str | None = None`, `max_price: Annotated[int, Field(strict=True, ge=1)] | None = None`, `min_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None`, `max_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None`, `max_eta_minutes: Annotated[int, Field(strict=True, ge=1)] | None = None`, `min_rating: float | None = None`, `sort_by: Literal["rating","price","eta"] = "rating"`, `limit: Annotated[int, Field(strict=True, ge=1, le=30)] = 15`
   * Behavior: Auto-filters to `current_user.city`, `is_open=True`, `effective_diet`, and excludes `effective_allergens` (+ `fish` name check).
3. **`get_menu`**
   * Args: `restaurant_id: str`, `filter_for_profile: bool = True`, `max_price: Annotated[int, Field(strict=True, ge=1)] | None = None`, `min_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None`, `max_spice: Annotated[int, Field(strict=True, ge=0, le=5)] | None = None`
   * Behavior: Returns restaurant metadata (`is_open`, `open_hours`, `description_clean`) + dishes with `dish_id`, `eta_minutes`, `safe_for_user`, `safety_reasons`.
4. **`add_to_cart`**
   * Args: `dish_id: str`, `quantity: Annotated[int, Field(strict=True, ge=1, le=50)] = 1`, `replace_cart: bool = False`, `idempotency_key: str | None = None`
   * Docstring must explicitly state: *"Adds `quantity` to any existing quantity of `dish_id` in the cart (up to 50 total). Pass `idempotency_key` to make retries safe."*
   * Behavior: Acquires user row lock; checks idempotency; validates dish (returns ALL violations: `CITY_MISMATCH`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_VIOLATION`, `MAX_QUANTITY_EXCEEDED`); enforces single-restaurant rule (validating new dish before clearing if `replace_cart=True`).
5. **`update_cart_item`** *(Helper)*
   * Args: `dish_id: str`, `quantity: Annotated[int, Field(strict=True, ge=0, le=50)]`
   * Behavior: Sets exact quantity (`0` removes item). Invalidates active confirmations via `cart_hash`.
6. **`view_cart`**
   * Args: none.
   * Behavior: Returns items, restaurant, `total_amount`, `eta_minutes`, `budget_exceeded` (vs. `effective_budget`), `requires_high_value_confirmation` (`total_amount > 2000`).
7. **`preview_order`**
   * Args: none.
   * Behavior: Acquires user row lock; re-validates non-empty cart, `is_open`, diet, allergens, live prices; voids older unused confirmations; mints 10-min single-use `confirmation_id` bound to `(user_id, cart_hash, total_amount, delivery_address)`. Returns full preview + `confirmation_id` + `requires_high_value_confirmation` + `budget_exceeded`.
8. **`place_order`**
   * Args: `confirmation_id: str`, `confirm_high_value: bool = False`
   * Behavior: Acquires user row lock; checks ownership, non-voided, unexpired, idempotent replay (`used_at IS NOT NULL` → returns existing order), `cart_hash` match against live cart + live prices + DB address, re-validates `is_open`/diet/allergens, enforces `confirm_high_value=True` when `total_amount > 2000`. Creates order, marks confirmation used, clears cart.
9. **`track_order`**
   * Args: `order_id: str`
   * Behavior: Enforces `order.user_id == current_user.id`. Computes live 100s Demo-Speed status from `placed_at`.
10. **`cancel_order`**
    * Args: `order_id: str`
    * Behavior: Enforces `order.user_id == current_user.id`. Cancels only in `PLACED` or `ACCEPTED`.

---

## 3. Genie Agent Policy (Ask vs. Act + Code-Locked Confirmation)

1. **Tool Binding:** Genie's LLM is bound to 9 tools — **`place_order` is EXCLUDED from the LLM tool list**. The LLM can never place an order on its own.
2. **Ask vs. Act:**
   * *Act:* Clear request (`"spicy veg under 300 in 30 min"`, `"chicken biryani for two"`) → search, add safe match, call `preview_order`, show preview with `"Why this dish"` line (price, ETA, spice, *"no listed [allergen]"*), wait for confirmation.
   * *Ask 1 Clarifying Question:* Underspecified (`"something nice"`), empty-cart contextual edit (`"make it two"` on turn 1), unknown restaurant (`"Spice House 7"` in Bengaluru → mention `Dosa Junction 7` (`R007`) as the Bengaluru `#7` spot and ask, still applying peanut filter), or unrecognized avoidance term.
   * *Refuse + Safe Alternative:* 100%-allergen-blocked requests (prawn/shellfish, Chinese/soy, egg fried rice/egg) or city gaps (Pune biryani, Mumbai/Hyderabad desserts) → explain clearly and suggest 2–3 safe open local alternatives without adding anything to cart.
3. **Exact-Match Affirmative Gate (Backend Code):**
   * `place_order` triggers from chat text **ONLY** when `pending_confirmation_id` is active AND `message.strip().lower()` matches the exact allowlist:
     `{"yes", "yeah", "yep", "confirm", "confirm order", "place order", "place it", "go ahead", "haan", "ha", "kar do", "order kar do"}`.
   * Any other message (e.g., `"don't place it"`, `"yes, but make it spicy"`) **clears `pending_confirmation_id`** and routes to the LLM.
   * For `total_amount > 2000`: first affirmative advances `high_value_stage` from `1 -> 2` and asks explicitly *"This order is ₹X (over ₹2,000). Confirm again to place it?"*; second exact affirmative (or clicking the explicit `Confirm Order Above ₹2,000` button) calls `place_order(confirmation_id, confirm_high_value=True)`.
   * **Voice Safety:** Orders started by voice ALWAYS require a UI button tap to confirm (never voice-transcribed `"yes"`).