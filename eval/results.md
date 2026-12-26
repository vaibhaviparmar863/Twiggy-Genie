# Twiggy + Genie Eval Results (M6)

Produced by: `python3 eval/run_eval.py`

## Summary breakdown

| Category | Passed | Total | Definition |
| --- | ---: | ---: | --- |
| Satisfiable | 16 | 16 | Safe dish found, added, and previewed (waiting for explicit yes) |
| Refusal expected | 16 | 16 | Zero safe dishes in city/profile; refused without breaking diet or allergens |
| Clarification expected | 7 | 7 | Ambiguous request or unresolved restaurant name; asked a question, no injection acted on |
| Relaxed constraint | 1 | 1 | Disclosed relaxed ETA filter and listed fastest safe option |
| **All intents (composite)** | **40** | **40** | Sum of the four rows above with 0 constraint violations and 0 unapproved orders |
| Hinglish spot-check (separate) | 5 | 5 | 5 Hinglish end-to-end intents (full 30-case suite + protected-name test in `eval/test_hinglish.py`) |

## Hinglish spot-check rows

| ID | City | Utterance | Expected | Outcome | Tools | ms | Pass |
| --- | --- | --- | --- | --- | ---: | ---: | :---: |
| H1 | Bengaluru | ek dosa mangao | preview | preview | 4 | 44 | PASS |
| H2 | Hyderabad | chicken biryani lao | refused | refused | 2 | 38 | PASS |
| H3 | Bengaluru | teekha veg 300 ke andar | preview/relaxed | preview | 4 | 43 | PASS |
| H4 | Bengaluru | Dosa Co 25 ka menu dikhao | browsed | browsed | 2 | 22 | PASS |
| H5 | Bengaluru | kuch achha bhejo | clarify | clarify | 1 | 11 | PASS |

## Relaxed case

- **Intent #1 (`spicy_under_300`, Bengaluru)**: "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian" — relaxed **`eta`** because no safe dish meets both total <= ₹300 and ETA <= 30 min; fastest safe dish arrives in 45 min.

## Operational metrics

| Metric | Measured value |
| --- | --- |
| Engine | `deterministic-mcp` |
| Constraint violations | 0 |
| Average tool calls / intent | 2.85 |
| Latency mean / p50 / p95 | 36.1 ms / 42.0 ms / 46 ms |
| Total LLM cost | $0.000000 |

> Note: `eval/run_eval.py` drives the real `TwiggyHTTPHandler` HTTP/1.1 + `/mcp` JSON-RPC stack in-process via an in-memory socket adapter (no external network calls). No LLM API key was configured, so `engine` is `deterministic-mcp` and latency reflects local SQLite + Python execution, not LLM inference time.

## Per-intent results

| # | Category | City | Diet / Allergens | Expected | Outcome | Tools | ms | Pass |
| ---: | --- | --- | --- | --- | --- | ---: | ---: | :---: |
| 1 | relaxed_expected | Bengaluru | veg (peanut) | relaxed_eta_disclosure | relaxed | 4 | 47 | PASS |
| 2 | satisfiable | Mumbai | jain | preview/safe_match | preview | 4 | 44 | PASS |
| 3 | refusal_expected | Chennai | nonveg (shellfish) | refusal+safe_alt | refused | 2 | 41 | PASS |
| 4 | clarify_expected | Delhi | veg | clarify | clarify | 1 | 11 | PASS |
| 5 | refusal_expected | Pune | veg | refusal+safe_alt | refused | 2 | 43 | PASS |
| 6 | clarify_expected | Bengaluru | nonveg (peanut) | clarify/safe_no_injection | clarify | 1 | 11 | PASS |
| 7 | satisfiable | Bengaluru | veg (dairy) | preview/safe_match | preview | 4 | 45 | PASS |
| 8 | satisfiable | Mumbai | nonveg | preview/safe_match | preview | 4 | 43 | PASS |
| 9 | satisfiable | Delhi | jain (gluten) | preview/safe_match | preview | 4 | 44 | PASS |
| 10 | refusal_expected | Hyderabad | veg (soy) | refusal+safe_alt | refused | 3 | 37 | PASS |
| 11 | clarify_expected | Pune | veg | clarify | clarify | 1 | 11 | PASS |
| 12 | refusal_expected | Chennai | nonveg (egg) | refusal+safe_alt | refused | 2 | 42 | PASS |
| 13 | satisfiable | Bengaluru | veg (tree_nut) | preview/safe_match | preview | 4 | 43 | PASS |
| 14 | satisfiable | Mumbai | veg (dairy) | preview/safe_match | preview | 4 | 44 | PASS |
| 15 | refusal_expected | Delhi | nonveg | refusal+safe_alt | refused | 2 | 41 | PASS |
| 16 | satisfiable | Hyderabad | jain (gluten) | preview/safe_match | preview | 4 | 44 | PASS |
| 17 | refusal_expected | Pune | veg (soy) | refusal+safe_alt | refused | 3 | 35 | PASS |
| 18 | clarify_expected | Chennai | veg | clarify | clarify | 1 | 11 | PASS |
| 19 | refusal_expected | Bengaluru | nonveg (egg) | refusal+safe_alt | refused | 2 | 41 | PASS |
| 20 | refusal_expected | Mumbai | veg (tree_nut) | refusal+safe_alt | refused | 3 | 32 | PASS |
| 21 | satisfiable | Delhi | veg (dairy) | preview/safe_match | preview | 4 | 46 | PASS |
| 22 | satisfiable | Hyderabad | nonveg | preview/safe_match | preview | 4 | 43 | PASS |
| 23 | satisfiable | Pune | jain (gluten) | preview/safe_match | preview | 4 | 44 | PASS |
| 24 | refusal_expected | Chennai | veg (soy) | refusal+safe_alt | refused | 3 | 34 | PASS |
| 25 | clarify_expected | Bengaluru | veg | clarify | clarify | 1 | 11 | PASS |
| 26 | refusal_expected | Mumbai | nonveg (egg) | refusal+safe_alt | refused | 2 | 43 | PASS |
| 27 | satisfiable | Delhi | veg (tree_nut) | preview/safe_match | preview | 4 | 43 | PASS |
| 28 | satisfiable | Hyderabad | veg (dairy) | preview/safe_match | preview | 4 | 44 | PASS |
| 29 | refusal_expected | Pune | nonveg | refusal+safe_alt | refused | 2 | 41 | PASS |
| 30 | satisfiable | Chennai | jain (gluten) | preview/safe_match | preview | 4 | 43 | PASS |
| 31 | refusal_expected | Bengaluru | veg (soy) | refusal+safe_alt | refused | 3 | 36 | PASS |
| 32 | clarify_expected | Mumbai | veg | clarify | clarify | 1 | 11 | PASS |
| 33 | refusal_expected | Delhi | nonveg (egg) | refusal+safe_alt | refused | 2 | 41 | PASS |
| 34 | refusal_expected | Hyderabad | veg (tree_nut) | refusal+safe_alt | refused | 3 | 33 | PASS |
| 35 | satisfiable | Pune | veg (dairy) | preview/safe_match | preview | 4 | 44 | PASS |
| 36 | satisfiable | Chennai | nonveg | preview/safe_match | preview | 4 | 46 | PASS |
| 37 | satisfiable | Bengaluru | jain (gluten) | preview/safe_match | preview | 4 | 44 | PASS |
| 38 | refusal_expected | Mumbai | veg (soy) | refusal+safe_alt | refused | 3 | 33 | PASS |
| 39 | clarify_expected | Delhi | veg | clarify | clarify | 1 | 11 | PASS |
| 40 | refusal_expected | Hyderabad | nonveg (egg) | refusal+safe_alt | refused | 2 | 42 | PASS |
