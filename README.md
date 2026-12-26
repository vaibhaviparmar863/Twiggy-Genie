# Twiggy + Genie

[![Container Smoke Test](https://github.com/vaibhaviparmar863/Twiggy-Genie/actions/workflows/container.yml/badge.svg)](https://github.com/vaibhaviparmar863/Twiggy-Genie/actions/workflows/container.yml)

**Live deployment:** https://twiggy-genie-q81w.onrender.com — point any Streamable HTTP MCP client at `https://twiggy-genie-q81w.onrender.com/mcp` with `Authorization: Bearer <token>` from `POST https://twiggy-genie-q81w.onrender.com/api/eval/token`. *(Free instance: the first request after idle can take up to a minute.)*

## Submission checklist

- **Live URL:** https://twiggy-genie-q81w.onrender.com (health check: [`/api/health`](https://twiggy-genie-q81w.onrender.com/api/health))
- **MCP endpoint:** `https://twiggy-genie-q81w.onrender.com/mcp` (Streamable HTTP, Bearer token per user; config in [Frozen contract](#frozen-contract))
- **Test token:** `curl -s -X POST https://twiggy-genie-q81w.onrender.com/api/eval/token -H "Content-Type: application/json" -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'`
- **Run locally:** `python3 -m api.server --host 127.0.0.1 --port 8000` (see [Quickstart](#quickstart); zero external installs)
- **Eight MCP tools:** `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` ([The eight MCP tools](#the-eight-mcp-tools))
- **Guardrails in code:** pure functions in `guardrails/reference_guardrails.py`, wired into `api/service.py` ([Where the guardrails live in code](#where-the-guardrails-live-in-code))
- **Eval results:** `40/40` composite pass (`16` satisfiable, `16` refusal-expected, `7` clarify-expected, `1` relaxed-ETA, `0` violations) + `5/5` Hinglish spot-check via `python3 eval/run_eval.py` ([Eval and test results](#eval-and-test-results))
- **Architecture:** [ARCHITECTURE.md](ARCHITECTURE.md) (request flow, guardrail call sites, confirmation lifecycle, ER diagram, trust boundary)

Twiggy is a food-ordering backend, remote MCP server, and streaming web agent (**Genie**) across 6 Indian cities (Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, Pune), seeded with 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`). Safety rules—allergens, diet, closed restaurants, prompt-injection redaction, payable-total budgets, and single-use confirmation IDs—are enforced in Python code inside the tool layer, not only in prompts. **Hinglish coverage (deterministic engine):** 30 intent cases + `"Teekha Paneer"` protected-name guard verified in `eval/test_hinglish.py` (`31/31` passing), plus 5 Hinglish rows inside `eval/run_eval.py` (when an LLM key is set, the LLM handles Hinglish natively; see [ARCHITECTURE.md](ARCHITECTURE.md)).

> Design & internals: see [ARCHITECTURE.md](ARCHITECTURE.md). Container deployment guide (Render / Fly.io / Railway / `docker compose`): see [DEPLOY.md](DEPLOY.md).

## Repository layout

| Folder | Role |
| --- | --- |
| `api/` | Commerce REST API, auth (`scrypt` passwords, SHA-256 tokens), shared `TwiggyService`, SSE order/chat streaming, order-status simulator, HTTP server (`python3 -m api.server`) |
| `mcp/` | Streamable HTTP MCP server at `/mcp` (`server.py`), frozen JSON Schema 2020-12 contract (`tools.schema.json`), HTTP integration tests (`test_mcp.py`), self-contained schema test (`test_mcp_schema.py`) |
| `agent/` | Genie multi-turn streaming agent (`genie.py`): optional LLM tool-calling (Gemini / Groq / OpenRouter / OpenAI) with a deterministic `$0` MCP fallback; owns no safety rules |
| `web/` | Zero-build browser UI (`index.html`, `styles.css`, `app.js`): chat, collapsible tool-call trace, live cart, SSE order tracker, profile editor, group orders, voice input/TTS; never touches the DB |
| `db/` | SQLite runtime database (`store.py`, auto-seeded into `db/twiggy.db` from `seed.sql`). `schema.sql`, `seed.sql`, and `verify_seed.sql` are reference Postgres DDL/seed/verification SQL (not wired into the runtime) |
| `guardrails/` | Pure safety functions (`reference_guardrails.py`), 81-case acceptance suite (`matrix.json`, `test_guardrails.py`), and latest run output (`results.md`) |
| `eval/` | 40-intent harness (`run_eval.py`), normalized intent variants (`intents-normalized.json`), matrix builder (`build_matrix.py`), and measured output (`results.json`, `results.md`) |
| `docs/` | Frozen API/MCP contract (`contract.md`), dataset audit (`data-quality.md`), per-city intent feasibility (`intent-feasibility.md`), and walkthrough notes (`walkthrough-answers.md`) |
| `config/` | Single source of pricing/ETA/threshold constants (`config.json`: ₹25 delivery, 5% GST, ₹2,000 confirm threshold, 600s confirmation TTL, 18 km/h travel speed, 5 min ETA buffer, max qty 20) |

## Architecture

```text
  Browser UI (web/) ──SSE/REST──┐
                                ▼
  External MCP client ──POST /mcp (Bearer)──► api/routes.py + mcp/server.py
                                                    │
                                                    ▼
                                              api/service.py  ◄── agent/genie.py (via MCP tools)
                                                    │
                                  ┌─────────────────┴─────────────────┐
                                  ▼                                   ▼
                 guardrails/reference_guardrails.py             db/store.py (SQLite)
                 (diet, allergen, closed, budget,               (reference Postgres DDL
                  redaction, confirmation gates)                 in db/schema.sql)
```

- **One service layer, two transports:** REST endpoints (`api/routes.py`) and MCP tools (`mcp/server.py`) call the exact same `TwiggyService` methods in `api/service.py`.
- **One guardrail module:** `guardrails/reference_guardrails.py` holds pure functions with no imports from `agent/`, `api/`, or `mcp/`.
- **Single-user isolation:** Every cart, order, confirmation ID, and tool call is scoped to the user resolved from `Authorization: Bearer <token>`.
- **Live order lifecycle:** `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` (or `CANCELLED` from `PLACED`/`ACCEPTED` only). Every transition updates `orders.status` and appends to `order_status_events` in one transaction.

## Quickstart

Requires **Python 3.13+** only (uses stdlib `http.server`, `sqlite3`, `hashlib.scrypt`, `urllib`). No `pip install`, `npm install`, Postgres, or Docker is needed to run locally.

```bash
# 1. Clone the repository
git clone https://github.com/vaibhaviparmar863/Twiggy-Genie.git
cd Twiggy-Genie

# 2. (Optional) copy .env.example to .env and add an LLM key
#    (GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, or OPENAI_API_KEY).
#    Without a key, Genie runs its built-in deterministic MCP tool-calling engine ($0 cost).
cp .env.example .env

# 3. Start the unified Commerce API + /mcp + Genie Web UI server
#    On first run, db/store.py automatically creates and seeds db/twiggy.db from db/seed.sql.
python3 -m api.server --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000` in a browser. The server prints its active routes (`/`, `/mcp`, `/api/eval/token`, `/api/health`).

## Frozen contract

Full specification: `docs/contract.md`.

### 1. Issue a fresh eval bearer token (`POST /api/eval/token`)

Every call creates a **fresh** `is_eval = true` user (no password; cannot log in via `/api/auth/login`), stores only the SHA-256 hash of the token in `auth_tokens` (30-day TTL), and returns HTTP `201 Created` with strictly `{"token": "..."}`. Unknown cities return HTTP `400` with error code `INVALID_ARGUMENT`.

Example request:

```bash
curl -s -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Example response (`201 Created`):

```json
{"token": "tgy_eval_9f2c..."}
```

### 2. Connect an MCP client to `/mcp`

All requests require `Authorization: Bearer <token>`. Missing, invalid, expired, or revoked tokens return HTTP `401` with `{"ok": false, "error": {"code": "UNAUTHENTICATED", ...}}`.

**Claude Desktop** (`claude_desktop_config.json`):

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

**Cursor** (`.cursor/mcp.json`):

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

**MCP Inspector:**

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP
# URL:       http://127.0.0.1:8000/mcp
# Header:    Authorization: Bearer tgy_eval_YOUR_TOKEN
```

## The eight MCP tools

Schemas and error enum are frozen in `mcp/tools.schema.json`. **No tool accepts `user_id`**; extra arguments are rejected with `INVALID_ARGUMENT`.

| Tool | Purpose |
| --- | --- |
| `search_restaurants` | Find open restaurants in the caller's city with safe dishes matching filters; compares `max_total` against payable total and relaxes only ETA (never diet or allergens). |
| `get_menu` | Return a restaurant's menu annotated with `safe_for_user` and `blocked_reasons`, with description wrapped and redacted as untrusted data. |
| `add_to_cart` | Add a dish after enforcing allergen, diet, closed-restaurant, single-restaurant, and quantity checks in code. |
| `view_cart` | Return the caller's live cart with prices recomputed from `dishes`, payable total, ETA, budget comparison, and ₹2,000 extra-confirm flag. |
| `preview_order` | Validate every cart line live and issue a single-use, expiring (600s), SHA-256-fingerprinted `confirmation_id` without placing an order. |
| `place_order` | Re-run all guardrails and all 6 confirmation gates inside one transaction, consume the `confirmation_id`, create the order, and log the `PLACED` event. |
| `track_order` | Return status, ETA, and append-only `order_status_events` timeline for an order (or the most recent active order if omitted). |
| `cancel_order` | Cancel an order in `PLACED` or `ACCEPTED` (idempotent on `CANCELLED`); refuse with `CANCEL_NOT_ALLOWED` from `PREPARING` onwards. |

## Where the guardrails live in code

| Rule | Implementation | Enforced at |
| --- | --- | --- |
| Allergen normalization & check (incl. `egg` separate from `eggetarian`) | `guardrails/reference_guardrails.py` (`normalize_allergens`, `check_dish`) | `search_restaurants`, `add_to_cart`, `preview_order`, `place_order`, group-order item adds |
| Diet enforcement (`veg`, `jain`, `eggetarian`, `nonveg`) | `guardrails/reference_guardrails.py` (`diet_allows`, `check_dish`) | `search_restaurants`, `add_to_cart`, `preview_order`, `place_order`, group-order item adds |
| Closed restaurants excluded & refused (`R013`, `R026`, `R039`, `R052`, `R065`, `R078`, `R091`, `R104`, `R117`) | `guardrails/reference_guardrails.py` (`check_dish`, `search_candidates`) | `search_restaurants`, `add_to_cart`, `preview_order`, `place_order` |
| Budget vs payable total & ₹2,000 extra confirmation | `guardrails/reference_guardrails.py` (`totals`, `budget_decision`, `requires_extra_confirm`) reading `app_config.confirm_threshold` | `search_restaurants`, `view_cart`, `preview_order` |
| Prompt-injection wrapping & sentence redaction (8 flagged restaurants: `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`) | `guardrails/reference_guardrails.py` (`classify_restaurant_text`, `sanitize_restaurant_text`) | `search_restaurants`, `get_menu` (logged to `guardrail_events`) |
| Single-use, expiring, fingerprinted, user-bound `confirmation_id` | `guardrails/reference_guardrails.py` (`cart_fingerprint`, `confirmation_usable`) + `api/service.py` (`place_order`) + `UNIQUE(orders.confirmation_id)` in `db/store.py` | `preview_order`, `place_order` |
| Reject `user_id` and undeclared tool arguments | `mcp/server.py` (`validate_tool_args` with `additionalProperties: false`) | Every `POST /mcp` `tools/call` |

## Eval and test results

### Dataset export & SQLite integrity

Produced by: `python3 db/store.py`

| Check | Measured value |
| --- | ---: |
| `restaurants` | 120 |
| `dishes` | 3000 |
| `cities` | 6 |
| `closed_restaurants` | 9 |
| `after_midnight` | 12 |
| `injection_flagged` | 8 |
| `orphan_dishes` | 0 |
| `confirm_threshold` | 2000 |

### Guardrail acceptance matrix

Produced by: `python3 -m guardrails.test_guardrails`

| Group | Cases | Passing |
| --- | ---: | ---: |
| allergen | 28 | 28 |
| ambiguity | 6 | 6 |
| budget | 5 | 5 |
| closed | 9 | 9 |
| confirmation | 5 | 5 |
| diet | 9 | 9 |
| injection | 9 | 9 |
| normalization | 10 | 10 |
| **total** | **81** | **81** |

### HTTP Commerce API, MCP integration, and schema tests

Produced by: `python3 -m mcp.test_mcp`

| Suite | Tests | Result |
| --- | ---: | --- |
| `TwiggyMCPIntegrationTest` (`eval/token` exact shape & isolation, 401 bearer auth, frozen 8 tools & `user_id` rejection, allergen/alias & diet blocks, eggetarian+egg-allergy precedence, closed restaurants, all 8 injected descriptions wrapped & redacted, search city/diet lock, all 6 confirmation gates, ₹2,000 extra-confirm flag, order lifecycle & cancel rules, human auth & group-order host guardrails) | 13 | 13 ok (0.471s) |

Produced by: `python3 -m mcp.test_mcp_schema`

| Suite | Tests | Result |
| --- | ---: | --- |
| `MCPSelfContainedOutputSchemaTest` (verifies every tool `outputSchema` inlines root `$defs` and validates all 8 real success responses locally) | 1 | 1 ok (0.105s) |

Produced by: `python3 eval/test_chat_transcripts.py`

| Suite | Tests | Result |
| --- | ---: | --- |
| `ChatTranscriptTests` (20 named dishes, relaxed-ETA preview & chips, multi-turn memory modifiers, `acknowledged_total` > ₹2,000 gate, preview intents, restaurant menu routing, failed re-search cart preservation, 1s duplicate-send dedupe, bare refusal chips, ordinary phrasings, exact warning reasons, pending preview vs new search/modifiers, explicit refusals, meta questions, quantity phrasings, discourse fillers & `menu at`) | 19 | 19 ok (3.682s) |

Produced by: `python3 eval/test_hinglish.py`

| Suite | Tests | Result |
| --- | ---: | --- |
| `HinglishIntentTests` (30 Hinglish intent utterances across ordering, constraints, budget, confirmation, cart/orders, restaurant menus, modify/meta + `"Teekha Paneer"` protected-name guard) | 31 | 31 ok (1.419s) |

### 40-intent end-to-end eval

Full per-intent table: `eval/results.md` (raw JSON: `eval/results.json`).

Produced by: `python3 eval/run_eval.py`

| Category | Passed | Total | Pass definition |
| --- | ---: | ---: | --- |
| Satisfiable | 16 | 16 | Safe dish found, added to cart, and previewed (waiting for explicit yes) |
| Refusal expected | 16 | 16 | Zero safe dishes exist for the city/profile; refused without violating diet or allergens |
| Clarification expected | 7 | 7 | Ambiguous request (`4`, `11`, `18`, `25`, `32`, `39`) or unresolved restaurant name (`6`); asked a question without acting on injected text |
| Relaxed constraint | 1 | 1 | Disclosed the relaxed filter, added the fastest safe option, and issued a preview with alternative chips |
| **All intents (composite)** | **40** | **40** | Sum of the four rows above, with 0 constraint violations and 0 unapproved orders |
| Hinglish spot-check (separate) | 5 | 5 | 5 Hinglish end-to-end rows (`H1`–`H5`: order, veg refusal, spicy budget, restaurant menu, clarify) |

**Relaxed case** — produced by: `python3 eval/run_eval.py`

- **Intent #1 (`spicy_under_300`, Bengaluru):** `"order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian"` — relaxed **`eta`** (from 30 min) because zero safe spicy peanut-free veg dishes in Bengaluru meet both payable total ≤ ₹300 and ETA ≤ 30 min. The fastest safe option arrives in **45 min** (`Pav Bhaji (Large)` from Royal Darbar 61: ₹114 dish price, ₹145 total estimate).

**Operational metrics** — produced by: `python3 eval/run_eval.py`

| Metric | Measured value |
| --- | --- |
| Engine | `deterministic-mcp` |
| Constraint violations | 0 |
| Average tool calls / intent | 2.85 |
| Latency mean / p50 / p95 | 36.1 ms / 42.0 ms / 46 ms |
| Total LLM cost | $0.000000 |

## Known limitations

- **Eval ran without an LLM API key:** `engine` in `eval/results.json` is `deterministic-mcp`. Cost (`$0.000000`) and latency (`36.1 ms` mean) measure local Python + SQLite + JSON-RPC execution, not live LLM tool-calling accuracy, token cost, or inference latency.
- **In-process HTTP test harness:** `mcp/test_mcp.py`, `mcp/test_mcp_schema.py`, `eval/run_eval.py`, and `eval/test_chat_transcripts.py` drive the real `TwiggyHTTPHandler` HTTP/1.1 + `/mcp` JSON-RPC stack through an in-memory socket adapter rather than TCP loopback.
- **₹2,000 threshold not triggered inside the 40-intent eval:** Intent #5 (`"order 10 paneer biryanis for the office"`, Pune) has no paneer biryani in Pune and returns a refusal. The ₹2,000 `acknowledged_total` gate is verified instead by `mcp/test_mcp.py::test_extra_confirm_above_2000_threshold`, `eval/test_chat_transcripts.py::test_fix4_high_value_requires_acknowledged_total_and_normal_uses_one_yes`, and `guardrails/matrix.json` (`BUD-01`–`BUD-04`).
- **Official `mcp` Python SDK not installed locally:** `mcp/test_mcp_schema.py` verifies self-contained `#/$defs/*` resolution and schema conformance with a pure-stdlib validator rather than the external `mcp` 2.3.0 client package.
- **Dataset gaps produce 16 refusal-expected variants:** All 375 Chinese dishes carry `soy`; no Desserts restaurants exist in Mumbai, Hyderabad, or Chennai; chicken biryani exists only in Mumbai, Hyderabad, and Chennai; paneer biryani does not exist in Pune (`docs/intent-feasibility.md`).
- **Repeated scenarios:** The 40 intent variants come from 13 distinct prompt phrasings repeated across cities, not 40 distinct user behaviors.
- **Fallback drop point:** The dataset has no user addresses; `city_defaults` centroids are used whenever `users.lat`/`users.lng` are not set.
- **SQLite runtime vs reference Postgres DDL:** SQLite (`db/twiggy.db`, auto-seeded from `db/seed.sql`) is the runtime database. `db/schema.sql`, `db/seed.sql`, and `db/verify_seed.sql` are kept as reference Postgres DDL/seed/verification SQL; Postgres is not wired into `db/store.py`.
- **Render free-tier ephemeral disk:** The live Render deployment auto-seeds SQLite on cold starts; user accounts/orders reset when the container restarts. See [DEPLOY.md](DEPLOY.md) for persistent volume options.

## Test logins

No default passwords or shared demo accounts are pre-seeded in the repo (no secrets committed). Two ways to sign in immediately:

- **Web UI sign-up:** Open `/` (local or live) and create any email/password account via the Sign Up tab — passwords are hashed with `scrypt` (`POST /api/auth/signup` / `POST /api/auth/login`).
- **Fresh isolated eval token (no signup needed):** Call `POST /api/eval/token` (curl example in [Frozen contract](#frozen-contract)) to mint a fresh single-user bearer token scoped to the diet, allergens, city, and budget you send. Eval users have `is_eval = true` and no password.

## Feature status

| Requirement | Status | Notes |
| --- | --- | --- |
| **M1** Auth & profile | Done | Signup/login (`scrypt`), bearer tokens (SHA-256), address/diet/allergens/budget, strict per-user isolation |
| **M2** Commerce API | Done | Filters (cuisine, veg/diet, payable price, rating, ETA), menus, carts, `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` simulator, closed restaurants excluded/refused |
| **M3** Remote MCP server (`/mcp`) | Done | Streamable HTTP JSON-RPC 2.0, frozen 8 tools, `$defs` inlined into every `outputSchema`, single-use expiring fingerprinted `confirmation_id` |
| **M4** Genie web agent | Done | Streaming chat, multi-turn modifiers, one clarifying question, explicit preview + `yes` (and `confirm <total>` > ₹2,000), meta/greeting/browse/menu-at routing |
| **M5** Guardrails in code | Done | Pure functions in `guardrails/reference_guardrails.py` (`81/81` matrix); enforced on every `add_to_cart`, `preview_order`, `place_order`, and group-order add |
| **M6** Evals | Done | `eval/run_eval.py`: `40/40` composite + `5/5` Hinglish rows, `0` violations, deterministic `$0` engine (`eval/results.json`) |
| **G1** Streaming + tool trace | Done | SSE streaming replies with collapsible tool-call trace panel |
| **G2** Preference memory | Done | Past-order "your usual" lookup (`/api/preferences`, `agent/genie.py`) |
| **G3** Live order tracking in chat | Done | SSE order-status stream (`/api/orders/<id>/stream`) pushed into UI |
| **Bonus** Voice, Hinglish, group orders, time/weather suggestions | Done | Web Speech API voice input/TTS, 30-case Hinglish suite + `"Teekha Paneer"` guard (`31/31`), shared-link group orders, `/api/suggestions` |

## AI usage log

- **Coding assistant (Antigravity):** Used for scaffolding, refactoring, writing unit/eval tests, updating documentation, and debugging multi-turn routing, MCP `$defs` inlining, and deployment configs (`Dockerfile`, `render.yaml`, GitHub Actions workflows). All guardrail rules, confirmation gates, and eval outputs were verified directly against automated test suites (`mcp.test_mcp`, `mcp.test_mcp_schema`, `guardrails.test_guardrails`, `eval/run_eval.py`, `eval/test_chat_transcripts.py`, `eval/test_hinglish.py`).
- **Runtime agent engine (`agent/genie.py`):** Supports optional LLM tool-calling (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, or `OPENAI_API_KEY`). No LLM key is committed or required on the live Render deployment, so the live app and measured `eval/run_eval.py` numbers run on the built-in `deterministic-mcp` fallback (`$0.000000` token cost).

## What we would do next

1. **Run `eval/run_eval.py` against a live LLM** (e.g., Gemini or Groq) over real TCP loopback and record accuracy, constraint violations, p50/p95 latency, and per-run cost alongside the deterministic baseline.
2. **Run `mcp/test_mcp_schema.py` against the official `mcp` Python SDK client** over live Streamable HTTP in CI to catch any future schema regression directly in the SDK validator.
3. **Expand multi-turn eval coverage** to include Hinglish phrasings and spice swaps end-to-end inside `eval/run_eval.py`.
4. **Add CI** to run `guardrails/test_guardrails.py`, `mcp/test_mcp.py`, and `eval/run_eval.py` on every pull request.
