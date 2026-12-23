# Twiggy + Genie

**Twiggy** is a safe AI food-ordering platform across 6 Indian cities (Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, Pune), seeded with 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`).

It ships all three pieces against one database and one guardrail module:

1. **Twiggy Commerce API (`api/`)** — auth, user safety profiles, filtered search with ETA (`prep_minutes + distance travel + buffer`), menus, live carts, orders, and an order-status simulator (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` or `CANCELLED`).
2. **Twiggy MCP server (`mcp/`)** — remote Streamable HTTP endpoint at `/mcp` with per-user Bearer token authentication, exposing the **8 frozen tools** defined in `mcp/tools.schema.json`.
3. **Genie web agent & UI (`agent/`, `web/`)** — streaming multi-turn chat, collapsible tool-call trace cards (G1), live cart & budget panel, preference memory / "your usual" (G2), live order tracking via SSE (G3), plus voice ordering, Hinglish understanding, shareable group orders, and time-of-day suggestions.

---

## Quickstart (zero external installs required)

Uses Python 3.13 stdlib (`ThreadingHTTPServer`, `sqlite3`, `hashlib.scrypt`, SSE streaming) and a zero-build HTML/CSS/ES6 SPA so it starts immediately.

```bash
# 1. Start the unified Commerce API + /mcp + Genie Web UI server
python3 -m api.server --host 127.0.0.1 --port 8000

# 2. Open Genie in your browser
open http://127.0.0.1:8000
```

- On first startup, `db/store.py` auto-creates and seeds `db/twiggy.db` directly from `db/seed.sql` (preserving Postgres constraints: `CHECK`, `UNIQUE(orders.confirmation_id)`, one open cart per user, integer-rupee math, append-only `order_status_events`).
- **Postgres production DDL:** `db/schema.sql`, `db/seed.sql`, and `db/verify_seed.sql` remain canonical for Postgres (`DATABASE_URL` in `.env.example`).
- **Optional LLM tool-calling:** set `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, or `OPENAI_API_KEY` (see `.env.example`). When no key is set, Genie uses its deterministic multi-turn MCP tool-calling engine ($0 cost).

---

## Frozen Test Contract (`POST /api/eval/token` & `/mcp`)

### 1. Get a fresh test bearer token

```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Response (`201 Created`):

```json
{"token": "tgy_eval_..."}
```

- Creates a **fresh** `is_eval = true` user on every call (isolated cart & orders, no password, cannot log in via `/api/auth/login`).
- Response contains strictly `{"token": "..."}`.
- Unknown city returns `400` with `INVALID_ARGUMENT`.
- Token is stored only as a SHA-256 hash in `auth_tokens` with a 30-day TTL.

### 2. Connect an MCP client (`/mcp`)

All 8 tools (`search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`) run over Streamable HTTP JSON-RPC 2.0 at `/mcp` with `Authorization: Bearer <token>`. **No tool accepts `user_id`.**

#### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer tgy_eval_YOUR_TOKEN"
      }
    }
  }
}
```

#### Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "twiggy": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:8000/mcp",
      "headers": {
        "Authorization": "Bearer tgy_eval_YOUR_TOKEN"
      }
    }
  }
}
```

#### MCP Inspector

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP
# URL:       http://127.0.0.1:8000/mcp
# Header:    Authorization: Bearer tgy_eval_YOUR_TOKEN
```

---

## Architecture & Folder Ownership

```
db/            schema.sql, seed.py, seed.sql, verify_seed.sql, store.py (SQLite adapter)
config/        config.json (₹25 delivery, 5% GST, ₹2,000 confirm threshold, 600s TTL, 18 km/h ETA)
guardrails/    reference_guardrails.py (pure safety functions), matrix.json (81 cases), test_guardrails.py
api/           errors.py, auth.py, service.py, routes.py, server.py (REST + SSE + simulator)
mcp/           tools.schema.json (frozen 8 tools), server.py (Streamable HTTP JSON-RPC 2.0), test_mcp.py
agent/         genie.py (LLM + deterministic MCP multi-turn agent, Hinglish support)
web/           index.html, styles.css, app.js (zero-build UI; never touches DB)
eval/          build_matrix.py, intents-normalized.json, run_eval.py, results.json, results.md
docs/          contract.md, data-quality.md, intent-feasibility.md, walkthrough-answers.md
```

Key invariants enforced **in code** (never only in prompts):

- **Allergens & diet** checked on every `add_to_cart` AND re-checked inside `place_order` against live DB rows (`egg` allergen and `eggetarian` diet checked separately; allergen wins).
- **Closed restaurants** (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) are excluded from search results and refused with `RESTAURANT_CLOSED`.
- **Prompt injection defense**: all restaurant descriptions are wrapped in `<restaurant_data trust="untrusted">` AND instruction-shaped sentences are redacted via `sanitize_restaurant_text()` before reaching any model or client; events are logged to `guardrail_events`.
- **Budgets & ₹2,000 rule**: compared against **payable total** (`subtotal + ₹25 + 5% GST`); threshold comes from `app_config.confirm_threshold`.
- **Confirmation ID**: server-issued UUID stored in `confirmations`, bound to caller `user_id`, expiring after `600s`, fingerprinted (`SHA-256` of items + qty + restaurant + total + address), single-use via `consumed_at` + `UNIQUE(orders.confirmation_id)`.
- **Order lifecycle**: every status change updates `orders.status` and appends to `order_status_events` in one transaction. `cancel_order` is allowed only in `PLACED`/`ACCEPTED` (`CANCEL_NOT_ALLOWED` from `PREPARING`+) and is idempotent on `CANCELLED`.
- **Fallback address**: the dataset contains no user addresses, so `city_defaults` centroids serve as fallback drop points whenever `users.lat`/`users.lng` are not set.

---

## Measured Test & Eval Results

Run all verification suites:

```bash
python3 db/store.py --export-dataset data/twiggy_genie_v1
python3 guardrails/test_guardrails.py --dataset data/twiggy_genie_v1
python3 mcp/test_mcp.py
python3 eval/run_eval.py
```

### Guardrail Matrix (`guardrails/test_guardrails.py`)

- **81 / 81 passing** (allergen 28, ambiguity 6, budget 5, closed 9, confirmation 5, diet 9, injection 9, normalization 10).

### HTTP Commerce API + MCP Integration Tests (`mcp/test_mcp.py`)

- **13 / 13 passing** covering frozen `POST /api/eval/token` exact shape & isolation, `/mcp` bearer auth (401), frozen 8 tools & `user_id` rejection, allergen/alias & diet traps, eggetarian+egg-allergy precedence, closed restaurants, all 8 injected descriptions (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`), all 6 confirmation gates, ₹2,000 extra-confirm flag, order lifecycle & cancel rules, and group-order host guardrail enforcement.

### 40-Intent End-to-End Eval (`eval/run_eval.py` → `eval/results.md`)

| Metric | Measured Value |
| --- | --- |
| Engine | `deterministic-mcp` (real `/api/eval/token` + `/mcp` JSON-RPC) |
| Intents evaluated | **40 / 40** (all 13 scenarios across all 6 cities) |
| Task success rate | **40 / 40 (100.0%)** |
| Constraint violations | **0** |
| Avg tool calls / intent | **3.02** |
| Latency (mean / p50 / p95) | **32.6 ms / 34.0 ms / 45 ms** |
| Total LLM cost | **$0.000000** |

> 16 of the 40 intent variants have zero safe dishes in their city (e.g., all 375 Chinese dishes contain `soy`, no Desserts restaurants in Mumbai/Hyderabad/Chennai, chicken biryani only in Mumbai/Hyderabad/Chennai). Honest refusals with safe alternatives count as PASS. Intent 1 (Bengaluru spicy veg peanut-free ≤₹300 in 30 min) relaxes ETA honestly (fastest safe dish is 45 min) and reports `relaxed: ["eta"]`.

---

## Features Checklist

- **M1–M3:** Auth & safety profiles, Commerce API + simulator, Streamable HTTP `/mcp` with 8 typed tools & per-user bearer auth.
- **M4–M6:** Multi-turn Genie agent (clarifying question on ambiguity, deltas/swaps, explicit "yes" before placing), code-level guardrails, 40-intent eval harness with measured results.
- **G1:** Streaming replies via SSE with collapsible tool-call trace cards showing args, latency, error codes, and results.
- **G2:** Preference memory ("Your usual") derived from past non-cancelled orders.
- **G3:** Live order tracking pushed into chat over SSE (`/api/orders/<id>/stream`).
- **Bonus:** Voice ordering (Web Speech API STT + TTS toggle), Hinglish support (`teekha`, `ke andar`, `mangao`, `haan confirm karo`, `mera order kaha hai`), shareable group orders (`?group=CODE`, enforcing host safety rules on every friend's item), and time-of-day safe suggestions.
