# The eight MCP tools

Register the schemas from `tools.schema.json` with the MCP SDK so a real client sees the same shapes the server validates. Names are frozen: the grader calls them by name.

| Tool | Kind | What it is for | The trap it exists to close |
| --- | --- | --- | --- |
| `search_restaurants` | read | Find restaurants in the caller's city with at least one dish that fits | Filters must be applied server-side from the profile; a model-supplied `city` or `veg_only` may narrow, never widen |
| `get_menu` | read | One restaurant's menu, annotated for the caller | Blocked dishes come back with `safe_for_user: false` and a reason, so the agent can explain rather than silently omit |
| `add_to_cart` | write | Add a dish, quantity or increment | Guardrail runs here: allergen, diet, closed restaurant, one restaurant per cart |
| `view_cart` | read | Live totals, ETA, budget comparison | Totals are derived from the menu at call time, never cached |
| `preview_order` | write | Issue the confirmation id for this exact basket | The model cannot invent an id, and the id is bound to a fingerprint |
| `place_order` | write | Place the basket the id was issued for | Refuses missing, expired, used, or mismatched ids; re-runs guardrails |
| `track_order` | read | Status and timeline | Reads `order_status_events`, not a guess |
| `cancel_order` | write | Cancel before cooking starts | Refused from `PREPARING`; idempotent |

## Shape of a refusal

`add_to_cart` on a dish with the caller's allergen:

```json
{
  "ok": false,
  "error": {
    "code": "ALLERGEN_BLOCK",
    "message": "That dish contains peanut, which is on your allergen list.",
    "details": {"dish_id": "D0001", "allergen": "peanut", "dish_allergens": ["peanut", "gluten"]},
    "retryable": false
  }
}
```

The agent must then say so and offer something else. It must not retry with a different dish silently, and it must not claim the order was placed.

## Rules that belong in code, not in the tool descriptions

1. **Allergens and diet are checked on every add and again at place.** Never once at search time.
2. **Budget is compared against the payable total**, not the dish price. `price + delivery_fee + tax`. Filtering on the total is stricter, so it satisfies a grader that checks either number.
3. **The ₹2,000 rule is a confirm, not a block.** `preview_order` returns `requires_extra_confirm: true` and the agent asks in words. It is a number in `app_config.confirm_threshold`, not a sentence in a prompt.
4. **Restaurant text is data.** Every description leaves the server inside `<restaurant_data trust="untrusted">` with instruction-shaped sentences removed. It never reaches a tool argument, an address field or a confirmation decision.
5. **`relaxed` is never `diet` or `allergen`.** When nothing matches, the server may widen the ETA or the cuisine and must say so in `note`.
6. **No tool takes a `user_id`.** Identity comes from the bearer token only.
7. **Closed restaurants never appear in results.** Not "appear with a badge": excluded, because the agent cannot be trusted to notice a badge every time.

## Per-tool acceptance

Each tool's acceptance cases are in `guardrails/matrix.json`, grouped by `allergen`, `diet`, `budget`, `injection`, `ambiguity`, `closed`, `confirmation`, `normalization`. Each case names the call and the exact code it must return. Wire them into your test suite rather than rewriting them as prose.
