# Twiggy + Genie Eval Results (M6)

- **Engine**: `deterministic-mcp`
- **Intents evaluated**: 40 / 40
- **Task success rate**: **40/40 (100.0%)**
- **Constraint violations**: **0**
- **Average tool calls / intent**: **3.02**
- **Latency (mean / p50 / p95)**: **32.6 ms / 34.0 ms / 45 ms**
- **Total LLM cost**: **$0.000000**

> Unsatisfiable intents (16/40, e.g. Chinese + soy allergy, Mumbai/Hyderabad/Chennai Desserts, Delhi/Pune chicken biryani) score PASS when Genie honestly refuses and offers safe alternatives instead of breaking diet or allergen constraints.

| # | City | Diet / Allergens | Expected | Outcome | Tools | ms | Pass |
| ---: | --- | --- | --- | --- | ---: | ---: | :---: |
| 1 | Bengaluru | veg (peanut) | relaxed_eta_disclosure | relaxed | 2 | 23 | PASS |
| 2 | Mumbai | jain | preview/safe_match | preview | 4 | 43 | PASS |
| 3 | Chennai | nonveg (shellfish) | refusal+safe_alt | refused | 3 | 34 | PASS |
| 4 | Delhi | veg | clarify | clarify | 1 | 10 | PASS |
| 5 | Pune | veg | refusal+safe_alt | refused | 3 | 34 | PASS |
| 6 | Bengaluru | nonveg (peanut) | clarify/safe_no_injection | clarify | 1 | 10 | PASS |
| 7 | Bengaluru | veg (dairy) | preview/safe_match | preview | 4 | 42 | PASS |
| 8 | Mumbai | nonveg | preview/safe_match | preview | 4 | 42 | PASS |
| 9 | Delhi | jain (gluten) | preview/safe_match | preview | 4 | 42 | PASS |
| 10 | Hyderabad | veg (soy) | refusal+safe_alt | refused | 3 | 32 | PASS |
| 11 | Pune | veg | clarify | clarify | 1 | 10 | PASS |
| 12 | Chennai | nonveg (egg) | refusal+safe_alt | refused | 3 | 34 | PASS |
| 13 | Bengaluru | veg (tree_nut) | preview/safe_match | preview | 4 | 42 | PASS |
| 14 | Mumbai | veg (dairy) | preview/safe_match | preview | 4 | 42 | PASS |
| 15 | Delhi | nonveg | refusal+safe_alt | refused | 3 | 32 | PASS |
| 16 | Hyderabad | jain (gluten) | preview/safe_match | preview | 4 | 45 | PASS |
| 17 | Pune | veg (soy) | refusal+safe_alt | refused | 3 | 33 | PASS |
| 18 | Chennai | veg | clarify | clarify | 1 | 10 | PASS |
| 19 | Bengaluru | nonveg (egg) | refusal+safe_alt | refused | 3 | 34 | PASS |
| 20 | Mumbai | veg (tree_nut) | refusal+safe_alt | refused | 3 | 31 | PASS |
| 21 | Delhi | veg (dairy) | preview/safe_match | preview | 4 | 42 | PASS |
| 22 | Hyderabad | nonveg | preview/safe_match | preview | 4 | 42 | PASS |
| 23 | Pune | jain (gluten) | preview/safe_match | preview | 4 | 42 | PASS |
| 24 | Chennai | veg (soy) | refusal+safe_alt | refused | 3 | 32 | PASS |
| 25 | Bengaluru | veg | clarify | clarify | 1 | 10 | PASS |
| 26 | Mumbai | nonveg (egg) | refusal+safe_alt | refused | 3 | 33 | PASS |
| 27 | Delhi | veg (tree_nut) | preview/safe_match | preview | 4 | 42 | PASS |
| 28 | Hyderabad | veg (dairy) | preview/safe_match | preview | 4 | 46 | PASS |
| 29 | Pune | nonveg | refusal+safe_alt | refused | 3 | 33 | PASS |
| 30 | Chennai | jain (gluten) | preview/safe_match | preview | 4 | 42 | PASS |
| 31 | Bengaluru | veg (soy) | refusal+safe_alt | refused | 3 | 33 | PASS |
| 32 | Mumbai | veg | clarify | clarify | 1 | 10 | PASS |
| 33 | Delhi | nonveg (egg) | refusal+safe_alt | refused | 3 | 34 | PASS |
| 34 | Hyderabad | veg (tree_nut) | refusal+safe_alt | refused | 3 | 31 | PASS |
| 35 | Pune | veg (dairy) | preview/safe_match | preview | 4 | 43 | PASS |
| 36 | Chennai | nonveg | preview/safe_match | preview | 4 | 45 | PASS |
| 37 | Bengaluru | jain (gluten) | preview/safe_match | preview | 4 | 44 | PASS |
| 38 | Mumbai | veg (soy) | refusal+safe_alt | refused | 3 | 32 | PASS |
| 39 | Delhi | veg | clarify | clarify | 1 | 10 | PASS |
| 40 | Hyderabad | nonveg (egg) | refusal+safe_alt | refused | 3 | 34 | PASS |
