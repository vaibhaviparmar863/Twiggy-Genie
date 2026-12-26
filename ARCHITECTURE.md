# Architecture

For setup, the frozen contract, and measured test/eval output, see [README.md](README.md). This document covers how the system fits together and where each invariant is enforced.

## 1. Processes and components

One Python process (`python3 -m api.server`) serves all three deliverables through a shared `ThreadingHTTPServer` and one `TwiggyService` instance:

| Component | Module(s) | Responsibility |
| --- | --- | --- |
| **Commerce API** | `api/routes.py`, `api/service.py`, `api/auth.py`, `api/errors.py` | REST endpoints (`/api/*`), session/eval auth, carts, orders, SSE streams, and the background order-status simulator thread (`twiggy-order-simulator`) |
| **MCP server** | `mcp/server.py`, `mcp/tools.schema.json` | Streamable HTTP JSON-RPC 2.0 at `POST /mcp`, per-user Bearer auth, strict schema validation, self-contained `$defs` inlined into every tool `outputSchema` |
| **Genie agent** | `agent/genie.py` | Multi-turn streaming orchestration (`POST /api/chat`), optional LLM REST tool-calling or deterministic `$0` fallback; calls only MCP tools and owns zero safety rules. **Hinglish handling differs explicitly by engine:** when an LLM key is set, the LLM handles Hinglish natively without pre-rewriting; the deterministic fallback runs `normalize_hinglish(text, protected_names=...)`, masking known DB dish and restaurant names before substituting so e.g. `"Teekha Paneer"` stays verbatim |
| **Web UI** | `web/index.html`, `web/styles.css`, `web/app.js` | Zero-build browser presentation layer; calls REST/SSE endpoints only and never touches SQLite |
| **Guardrails** | `guardrails/reference_guardrails.py` | Pure functions with no imports from `agent/`, `api/`, or `mcp/` |
| **Database** | `db/store.py` (runtime SQLite) | Auto-seeded from `db/seed.sql` into `db/twiggy.db` (`WAL` mode, foreign keys on, `BEGIN IMMEDIATE` write lock). `db/schema.sql` and `db/verify_seed.sql` are reference Postgres DDL/assertions |

## 2. Request path: chat message to placed order

1. **Browser submits turn** — `web/app.js::sendMessage()` disables input, sends `POST /api/chat` with `Authorization: Bearer <token>` and `{message, confirmation_id}`.
2. **Auth & duplicate-send guard** — `api/routes.py::do_POST` calls `api/auth.py::resolve_bearer()` (SHA-256 lookup in `auth_tokens`) and `_try_acquire_chat_turn()` (1.0s dedupe on `(user_id, idempotency_key or normalized_message)`).
3. **Session state load** — `api/routes.py::_get_session_state()` loads `pending_confirmation_id`, `pending_preview`, and `last_constraints` for the user.
4. **Agent turn** — `agent/genie.py::GenieAgent.stream_turn()` decides the tool sequence (greeting, browse, preview, named restaurant menu, modifier merge, or dish search) and streams SSE events (`tool_call`, `tool_result`, `dish_chips`, `cart_update`, `preview`, `delta`, `done`).
5. **MCP tool dispatch** — `mcp/server.py::TwiggyMCPServer.call_tool()` validates args against `mcp/tools.schema.json` (`additionalProperties: false`, rejecting `user_id` or unknown keys), executes `api/service.py`, and logs latency/error code to `tool_call_log`.
6. **Cart write & safety gate** — `api/service.py::add_to_cart()` loads live DB rows for dish and restaurant, runs `guardrails/reference_guardrails.py::check_dish()`, checks single-restaurant and `max_cart_qty` rules, logs blocks to `guardrail_events`, and writes `cart_items`.
7. **Preview & confirmation mint** — `api/service.py::preview_order()` re-runs `check_dish()` on every line, computes payable totals from `app_config`, hashes `(items, qty, restaurant, total, address)` into a SHA-256 fingerprint, evaluates `budget_decision()`, and inserts a `confirmations` row (UUID v4, 600s TTL, `requires_extra_confirm` flag).
8. **User approval** — On `"yes"` (or `"confirm <total>"` when `requires_extra_confirm=true`), Genie calls `place_order(confirmation_id, acknowledged_total?)`.
9. **Atomic order commit** — `api/service.py::place_order()` runs all confirmation and live guardrail gates inside one `BEGIN IMMEDIATE` transaction in `db/store.py`, sets `confirmations.consumed_at`, inserts `orders` (`UNIQUE confirmation_id`), `order_items` (price/diet/allergen snapshots), and `order_status_events` (`PLACED`), marks `carts.status='converted'`, and notifies SSE subscribers (`/api/orders/<id>/stream`).

## 3. Guardrail enforcement (function, call site, refusal)

| Rule | Function | Call site(s) | Refusal / result |
| --- | --- | --- | --- |
| Allergen normalization & block (`egg` separate from `eggetarian`) | `guardrails.reference_guardrails.normalize_allergens`, `check_dish` | `api/auth.py` (profile/token), `api/service.py::add_to_cart`, `preview_order`, `place_order`, `add_group_order_item` | `ALLERGEN_BLOCK` (HTTP 422 / MCP `isError: true`); logged in `guardrail_events` |
| Diet enforcement (`veg`, `jain`, `eggetarian`, `nonveg`) | `guardrails.reference_guardrails.diet_allows`, `check_dish` | `search_restaurants`, `add_to_cart`, `preview_order`, `place_order`, `add_group_order_item` | `DIET_BLOCK` (HTTP 422 / MCP `isError: true`); logged in `guardrail_events` |
| Closed restaurant exclusion & block | `guardrails.reference_guardrails.search_candidates`, `check_dish` | `search_restaurants`, `add_to_cart`, `preview_order`, `place_order`, `find_rest_by_name` (fuzzy filter `is_open = 1`) | Excluded from results; `RESTAURANT_CLOSED` (HTTP 409) on write |
| Single-restaurant cart & max qty (`app_config.max_cart_qty`) | `api/service.py::add_to_cart`, `update_cart_item` | `POST /api/cart/items`, `PATCH /api/cart/items/<id>`, MCP `add_to_cart` | `CART_RESTAURANT_CONFLICT` (HTTP 409) or `QTY_LIMIT` (HTTP 400) |
| Payable-total budget & ₹2,000 extra confirmation (`app_config.confirm_threshold`) | `guardrails.reference_guardrails.totals`, `budget_decision`, `requires_extra_confirm` | `search_restaurants`, `view_cart`, `preview_order`, `place_order` (`acknowledged_total` check) | Preview sets `requires_extra_confirm=true`; `place_order` without matching `acknowledged_total` returns `CONFIRM_ABOVE_THRESHOLD` (HTTP 409) |
| Prompt-injection wrapping & redaction | `guardrails.reference_guardrails.classify_restaurant_text`, `sanitize_restaurant_text` | `api/service.py::search_restaurants`, `get_menu` | Instruction sentences removed and prose wrapped in `<restaurant_data trust="untrusted">`; flags logged in `guardrail_events` |
| Strict tool input schema (no `user_id` or extra keys) | `mcp/server.py::validate_tool_args` | Every `POST /mcp` `tools/call` | `INVALID_ARGUMENT` (MCP `isError: true`) |
| Order cancellation window | `api/service.py::cancel_order` | `POST /api/orders/<id>/cancel`, MCP `cancel_order` | `CANCEL_NOT_ALLOWED` (HTTP 409) once status is `PREPARING` or later; idempotent on `CANCELLED` |

## 4. Confirmation lifecycle

| State / failure | Rule | Returned error |
| --- | --- | --- |
| **Issued** | `preview_order` inserts `confirmations` row with server-generated UUID v4, `user_id`, `cart_id`, totals, `requires_extra_confirm`, and `expires_at = created_at + 600s` | — |
| **Missing / wrong user** | `confirmation_id` not found or `row.user_id != caller.id` (does not leak existence) | `CONFIRMATION_REQUIRED` |
| **Expired** | `expires_at <= now` | `CONFIRMATION_EXPIRED` |
| **Bound to fingerprint** | `SHA-256(sorted items, qty, restaurant_id, payable total, address_line)` differs from stored `fingerprint` | `CART_CHANGED` |
| **High-value / over-budget gate** | `requires_extra_confirm = 1` and `acknowledged_total != live total` | `CONFIRM_ABOVE_THRESHOLD` |
| **Live re-check failed** | Menu dish or restaurant changed between preview and place | `ALLERGEN_BLOCK`, `DIET_BLOCK`, or `RESTAURANT_CLOSED` |
| **Consumed** | `consumed_at IS NOT NULL` or duplicate insert hits `UNIQUE(orders.confirmation_id)` | `CONFIRMATION_CONSUMED` |

## 5. Data model

```mermaid
erDiagram
    users ||--o{ auth_tokens : owns
    users ||--o{ carts : owns
    users ||--o{ confirmations : receives
    users ||--o{ orders : places
    restaurants ||--o{ dishes : serves
    carts ||--o{ cart_items : contains
    dishes ||--o{ cart_items : referenced_by
    carts ||--o{ confirmations : previewed_by
    confirmations ||--o| orders : authorizes
    orders ||--o{ order_items : snapshots
    orders ||--o{ order_status_events : logs
    dishes ||--o{ order_items : referenced_by
```

Supporting tables in `db/store.py`: `app_config` (singleton pricing/threshold row), `city_defaults` (6 fallback centroids), `tool_call_log`, `guardrail_events`, `chat_messages`, `group_orders`, and `group_order_items`.

## 6. Trust boundary

- **Browser (`web/`) may call:** public read endpoints (`/api/health`, `/api/cities`, `/api/config`), auth endpoints (`/api/auth/signup`, `/api/auth/login`), and bearer-authenticated user-scoped endpoints (`/api/profile`, `/api/restaurants`, `/api/cart*`, `/api/orders*`, `/api/chat*`, `/api/preferences`, `/api/suggestions`, `/api/guardrail-events`, `/api/group-orders*`). It never opens a DB connection and never receives another user's cart, order, or confirmation ID.
- **Only the server may:** hash/verify passwords (`scrypt`), store/verify token hashes (`SHA-256`), mint UUID `confirmation_id`s, compute payable totals from `dishes.price` and `app_config`, run guardrails, advance order statuses, and write `orders` / `order_status_events` / `guardrail_events` / `tool_call_log`.
- **Why the model never sees a DB handle or `user_id`:** Genie only invokes the 8 MCP tools through the caller's session context. It cannot query arbitrary rows, pass a spoofed `user_id`, fabricate prices or confirmation IDs, or bypass `check_dish()`. Restaurant descriptions reach any model only after `sanitize_restaurant_text()` redacts instruction-shaped sentences and wraps the remainder as untrusted data.

## 7. Key trade-offs

| Choice | Trade-off |
| --- | --- |
| **SQLite runtime (`db/twiggy.db`) over live Postgres** | Zero external DB dependency — runs from a clean clone and inside a single container, auto-seeded from `db/seed.sql` — at the cost of single-writer concurrency (`BEGIN IMMEDIATE`) and ephemeral state on Render's free tier. `db/schema.sql` and `db/verify_seed.sql` are kept as reference Postgres DDL/assertions. |
| **Python stdlib server (`http.server`) over FastAPI + external MCP SDK** | Zero `pip install` surface and fast container builds (~23s on Render), at the cost of hand-rolling SSE framing, JSON-RPC 2.0 dispatch, and schema validation (including inlining `$defs` into each tool `outputSchema`). |
| **Dual agent engine (optional LLM + `deterministic-mcp` fallback)** | Keeps the live demo and CI/eval suites runnable at `$0` with reproducible routing and Hinglish normalization, at the cost of narrower phrasing coverage than a live LLM when no API key is set. |
| **Guardrails duplicated nowhere (`guardrails/reference_guardrails.py`)** | Slightly more verbose service calls (`check_dish` runs at search, add, preview, and place), in exchange for guaranteeing direct MCP callers cannot bypass safety rules or rely on prompt compliance. |
| **In-memory socket test harness** | Allows the full HTTP/1.1 + `/mcp` + SSE stack to be verified deterministically in seconds without binding ports or requiring outbound network, though real TCP/SDK validation should also be run in live environments. |
