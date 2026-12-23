# The frozen contract

Two things the graders' hidden tests hit directly. Everything else in this repo can be rewritten; these cannot.

## 1. `POST /api/eval/token`

Their harness calls it to get a working MCP bearer token. It must create a **fresh** user every call, with that profile, and return a token that works on `/mcp` immediately.

```
POST /api/eval/token
Content-Type: application/json

{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}
```

```
201 Created
{"token": "tgy_eval_9f2c..."}
```

Rules:

- Return exactly `{"token": "..."}`. Extra keys are tempting and are not worth the risk of a strict shape check.
- Every call creates a new user. Same profile twice means two users, two carts, two orders. Do not dedupe on profile.
- `budget` is optional. `diet` is one of `veg`, `jain`, `eggetarian`, `nonveg`. `allergens` is an array of free text, normalised server-side (see `guardrails/reference_guardrails.py::normalize_allergens`).
- `city` is one of the six seeded cities. An unknown city is `INVALID_ARGUMENT`, not a silent default.
- The user is `is_eval = true`, has no password, and cannot log in through the web app. The database enforces this: `users_eval_has_no_password`.
- The token is stored as a sha256 hash in `auth_tokens` with `kind = 'eval'`. The plaintext is shown once, in the response, and never stored.
- TTL: 30 days. Long enough for any grading run, short enough not to be a permanent key.

## 2. `POST /mcp` — the MCP endpoint

Streamable HTTP transport, JSON-RPC over POST, `GET /mcp` for the server-to-client stream if you implement it.

- `Authorization: Bearer <token>` on every request. No token or a bad one is `401` with `{"ok": false, "error": {"code": "UNAUTHENTICATED", ...}}`.
- One user per token. Every tool call resolves the user from the token and never from an argument. There is no `user_id` parameter anywhere in `mcp/tools.schema.json`, and there must never be one.
- `tools/list` returns the eight tools from `mcp/tools.schema.json`, names unchanged.
- `tools/call` returns the `outputSchema` shape on success and the `Error` envelope on refusal.

The brief says "the tools below" and lists eight while calling them seven. Eight is what exists; do not delete one to match the word.

## 3. The confirmation id

The single most likely question in the walkthrough. The answer is that the model cannot fabricate or reuse one, and the database says so.

```
preview_order  ->  confirmations row: id (uuid v4), user_id, cart_id, fingerprint,
                   subtotal, delivery_fee, tax, total, expires_at, consumed_at
place_order(confirmation_id)
  1. id exists?                 no  -> CONFIRMATION_REQUIRED
  2. row.user_id == caller?     no  -> CONFIRMATION_REQUIRED (not "forbidden": do not leak existence)
  3. consumed_at is null?       no  -> CONFIRMATION_CONSUMED
  4. expires_at > now?          no  -> CONFIRMATION_EXPIRED
  5. fingerprint == hash(current cart items, quantities, restaurant, total, address)
                                no  -> CART_CHANGED
  6. guardrails re-run on every line, against today's menu
                                any violation -> ALLERGEN_BLOCK / DIET_BLOCK / RESTAURANT_CLOSED
  7. insert order (unique confirmation_id), set consumed_at, insert PLACED event
```

Why each piece is not optional:

| Piece | What it stops |
| --- | --- |
| Server-issued uuid | The model writing `"confirmation_id": "yes"` or reusing one from another conversation |
| `user_id` check | One eval user spending another user's cart |
| `consumed_at` + `UNIQUE (orders.confirmation_id)` | A retry or a double-tap creating two orders |
| `expires_at` (600 s) | Approving a ₹200 preview, then placing it tomorrow at ₹900 |
| Fingerprint | Approving one basket and placing a different one |
| Guardrails re-run at place | A menu edit between preview and place smuggling an allergen through |

Verified against a real Postgres 16 instance while building this pack: a second `insert into orders` with the same `confirmation_id` fails with `duplicate key value violates unique constraint "orders_confirmation_id_key"`, and a total that does not equal `subtotal + delivery_fee + tax` fails `orders_total_math`. The constraint lives in the schema, not in a code path someone can forget.

## 4. Order lifecycle

`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`, or `CANCELLED` from `PLACED`/`ACCEPTED` only.

- The simulator advances `orders.status` and appends to `order_status_events`. Both, in one transaction. `track_order` reads the events, never a computed guess.
- `cancel_order` after `PREPARING` returns `CANCEL_NOT_ALLOWED`. Idempotent on an already-cancelled order.
- Every transition has an `actor` (`system`, `restaurant`, `agent`, `user`) so the timeline is honest about who moved it.

## 5. Auth for humans

Sign up and log in with email + password (argon2 or bcrypt), session in `auth_tokens` with `kind = 'session'`. Every cart, order and tool call is scoped to the session's user. No tool accepts a user identifier as an argument; the token is the identity.

## 6. Errors

Every refusal is the same envelope, with a stable code from the enum in `mcp/tools.schema.json`:

```json
{"ok": false, "error": {"code": "ALLERGEN_BLOCK", "message": "That dish contains peanut.", "details": {"dish_id": "D0001", "allergen": "peanut"}, "retryable": false}}
```

Codes are part of the contract. `ALLERGEN_BLOCK` and `DIET_BLOCK` are how the grader can tell a refusal from a bug, so do not collapse them into `INVALID_ARGUMENT`.
