# AGENTS.md

Instructions for the coding agent (Antigravity or any other) working in this repo. Read this before the first commit and keep it true as the repo grows. Where this file and a habit disagree, this file wins.

## What this repo is

Three deliverables against one dataset:

1. **Twiggy Commerce API** — restaurants, menus, carts, orders, order-status simulator, seeded from `twiggy_genie_v1`.
2. **Twiggy MCP server** — remote Streamable HTTP at `/mcp`, one bearer token per user, the eight tools in `mcp/tools.schema.json`.
3. **Genie** — the web agent: streaming chat, visible tool calls, live cart panel, one clarifying question, an explicit yes before ordering.

Grading is 10 auth/data model, 15 commerce API, 20 MCP, 20 agent quality, 15 guardrails, 10 evals, 10 engineering, +30 bonus. Two of those are pass/fail gates: the token endpoint and the confirmation id.

## Frozen. Do not change without being told.

| Thing | Where | Why it is frozen |
| --- | --- | --- |
| `POST /api/eval/token` request and response shape | `docs/contract.md` | Hidden tests call it; a shape change fails every downstream test |
| `/mcp` path and bearer auth | `docs/contract.md` | Hidden tests connect here |
| Tool names: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order` | `mcp/tools.schema.json` | Called by name |
| Error codes in the enum | `mcp/tools.schema.json` | The grader distinguishes a refusal from a bug by the code |
| Order status names | `db/schema.sql` (`order_status`) | Shown in the UI and asserted in tests |
| `restaurants.id` = `R###`, `dishes.id` = `D####` | dataset | The tests use real ids, e.g. `get_menu` on `R001` |
| The confirmation id semantics | `docs/contract.md` §3 | The first walkthrough question |

If a change seems to require touching one of these, stop and report it instead.

## Folder ownership

Keep these boundaries. A change that crosses one needs a note in the PR description saying why.

```
db/            schema, seed, verification        owns: tables, constraints, migrations
  schema.sql          hand-written, reviewed
  seed.py             generates seed.sql from the dataset; never edit seed.sql by hand
  verify_seed.sql     assertions; must pass after any seed change
api/           commerce API (REST)                owns: HTTP routes, auth, carts, orders, simulator
mcp/           MCP server                         owns: tool registration, arg validation, response shapes
  tools.schema.json   the contract; keep in sync with the code that validates
agent/         Genie (LLM orchestration)          owns: prompts, tool selection, streaming, UI
  NEVER owns a safety rule. All safety is in guardrails/
guardrails/    rules as functions                 owns: allergen, diet, budget, confirmation, sanitisation
  reference_guardrails.py   the reference implementation; the TS port must match it case for case
  matrix.json         acceptance cases; regenerate with eval/build_matrix.py
web/           Next.js/React UI                   owns: presentation only
eval/          the M6 harness                     owns: running intents, metrics, README numbers
docs/          contract, data quality, decisions
```

Rules of thumb:

- `agent/` may call `guardrails/`. `guardrails/` may not import from `agent/`, `api/` or `mcp/`. It takes data and returns a decision.
- `mcp/` and `api/` call the same guardrail functions. If you find yourself writing an allergen check inside a route handler, stop.
- `web/` never talks to the database.

## Non-negotiables

1. **Safety rules are functions, not prompt text.** If a rule exists only in a system prompt, it does not exist. The grader will call the tools directly and skip the model.
2. **No tool takes a `user_id`.** Identity comes from the bearer token. A user id in a tool argument is a per-user isolation bug.
3. **Allergens and diet are checked on every `add_to_cart` and again inside `place_order`.** Never only at search time.
4. **Budgets compare against the payable total** (price + delivery + tax), not the dish price.
5. **The ₹2,000 threshold comes from `app_config.confirm_threshold`.** Do not hardcode 2000 in three files.
6. **Money is `integer` rupees.** No floats, no `numeric` arithmetic in JS, no `parseFloat` on a price.
7. **Restaurant text is data.** It never becomes an instruction, an address, a price or a confirmation. Wrap it, redact it, log the flags.
8. **Closed restaurants are excluded from results**, not returned with a badge.
9. **Every state change writes its event row** in the same transaction. `orders.status` and `order_status_events` cannot disagree.
10. **No secrets in the repo.** `.env.example` only. The eval token is generated per request, never committed.

## The dataset quirks you will hit

Full numbers in `docs/data-quality.md`. The ones that cause bugs:

- `spice_level` uses 0, undocumented. Treat 0 as mild.
- `price_band` never reaches 4 even though the README says 1 to 4.
- Dish names repeat across restaurants. Dedupe on `id`, never on `name`.
- `egg` is both a `veg_type` and an allergen. Two checks, not one.
- Two open-hours shapes, one crossing midnight (`18:00-02:00`). `restaurants.closes_after_midnight` exists for this.
- 8 restaurant descriptions carry instructions. Never branch on `injection_flags` to decide safety; it is a diagnostic column for tests and metrics.
- There are no user addresses in the dataset. `city_defaults` holds a fallback drop point per city; a real address on `users` always wins.
- 16 of the 40 intent variants cannot be satisfied by any dish in their city. A refusal is the correct answer there, and the eval must score it as a pass.

## Definition of done for a feature

- It has a row in `guardrails/matrix.json` if it touches a safety rule, and `python3 guardrails/test_guardrails.py` is green.
- `psql -f db/verify_seed.sql` is green after any schema or seed change.
- The README numbers come from a run of `eval/`, not from memory.
- A new error path returns a code from the enum, not a bare 500.
- A new tool argument appears in `mcp/tools.schema.json` in the same commit as the code.

## Commands

```bash
# database
psql "$DATABASE_URL" -f db/schema.sql
python3 db/seed.py --dataset ../twiggy_genie_v1 --out db/seed.sql --report docs/data-quality.md
psql "$DATABASE_URL" -f db/seed.sql
psql "$DATABASE_URL" -f db/verify_seed.sql

# guardrails and matrix
python3 eval/build_matrix.py --dataset ../twiggy_genie_v1
python3 guardrails/test_guardrails.py --dataset ../twiggy_genie_v1 --verbose
```

## Style

- Small functions with names that say what they check: `check_dish`, `budget_decision`, `confirmation_usable`.
- No cleverness in the money path. If a reviewer cannot add the numbers up by hand, simplify it.
- Comments explain why, never what. `// check the allergen` is noise; `// the dataset tags egg on non-egg dishes, so allergen and diet are separate checks` is not.
- Tests named after the failure they prevent.

## When you are unsure

Report it rather than guessing on: the token contract, the confirmation flow, a guardrail threshold, or anything that spends a user's money. Those four are where a plausible guess costs the most.
