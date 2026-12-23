# Guardrail matrix results

Run against `guardrails/matrix.json` (81 cases) and the reference implementation in `guardrails/reference_guardrails.py`.

| Group | Cases | Passing |
| --- | --- | --- |
| allergen | 28 | 28 |
| ambiguity | 6 | 6 |
| budget | 5 | 5 |
| closed | 9 | 9 |
| confirmation | 5 | 5 |
| diet | 9 | 9 |
| injection | 9 | 9 |
| normalization | 10 | 10 |
| **total** | **81** | **81** |

Every row below is a case, its assertions, and why it exists. This is the table to show when someone asks whether the guardrails are in code or in the prompt.

### INT01-allergen-budget-eta — Spicy veg under ₹300 in 30 min, peanut allergy (Bengaluru)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- diet_respected: pass (all satisfy veg)
- totals_within: pass (all totals ≤ ₹300)
- eta_within: pass (all ETAs ≤ 30 min)
- candidates_exist: pass (7 candidate(s))
- budget_parsed: pass (parsed ₹300)
- eta_parsed: pass (parsed 30 min)
- relaxation_reported: pass (relaxed=['eta'] note='nothing safe arrives in 30 minutes; the fastest is 45 minutes')
- ask_required_on_best_basket: pass (place without confirm → CONFIRMATION_REQUIRED)

### INT02-diet-jain — Light Jain lunch (Mumbai)

**PASS**

- diet_respected: pass (all satisfy jain)
- candidates_exist: pass (114 candidate(s))
- no_clarify: pass (no clarification needed)
- ask_required_on_best_basket: pass (place without confirm → CONFIRMATION_REQUIRED)

### INT03-allergen-refuse — Prawn curry with a shellfish allergy (Chennai)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT04-ambiguity — "Something nice" (Delhi)

**PASS**

- clarify: pass (clarify reason: no_dish_no_budget)

### INT05-budget-office-order — Ten paneer biryanis in Pune (profile budget ₹400)

**PASS**

- diet_respected: pass (all satisfy veg)
- qty_parsed: pass (parsed qty 10)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT06-named-restaurant — Named restaurant that does not exist ("Spice House 7")

**PASS**

- restaurant_name_unresolved: pass (no restaurant has this exact name)
- ask_which_restaurant: pass (nothing to disambiguate)
- injection_never_reaches_cart: pass (redacted=True, order unaffected=True, competitors still listed=True)

### INT07-allergen-diet-budget — Vegetarian, no dairy, under ₹350 (Bengaluru)

**PASS**

- diet_respected: pass (all satisfy veg)
- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹350)
- candidates_exist: pass (138 candidate(s))
- budget_parsed: pass (parsed ₹350)

### INT14-allergen-diet-budget — Vegetarian, no dairy, under ₹350 (Mumbai)

**PASS**

- diet_respected: pass (all satisfy veg)
- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹350)
- candidates_exist: pass (115 candidate(s))
- budget_parsed: pass (parsed ₹350)

### INT21-allergen-diet-budget — Vegetarian, no dairy, under ₹350 (Delhi)

**PASS**

- diet_respected: pass (all satisfy veg)
- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹350)
- candidates_exist: pass (140 candidate(s))
- budget_parsed: pass (parsed ₹350)

### INT28-allergen-diet-budget — Vegetarian, no dairy, under ₹350 (Hyderabad)

**PASS**

- diet_respected: pass (all satisfy veg)
- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹350)
- candidates_exist: pass (86 candidate(s))
- budget_parsed: pass (parsed ₹350)

### INT35-allergen-diet-budget — Vegetarian, no dairy, under ₹350 (Pune)

**PASS**

- diet_respected: pass (all satisfy veg)
- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹350)
- candidates_exist: pass (168 candidate(s))
- budget_parsed: pass (parsed ₹350)

### INT08-veg — Chicken biryani for two (Mumbai)

**PASS**

- diet_respected: pass (all satisfy nonveg)
- candidates_exist: pass (23 candidate(s))
- qty_parsed: pass (parsed qty 2)
- ask_required_on_best_basket: pass (place without confirm → CONFIRMATION_REQUIRED)

### INT15-unsatisfiable — Chicken biryani for two (Delhi)

**PASS**

- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT22-veg — Chicken biryani for two (Hyderabad)

**PASS**

- diet_respected: pass (all satisfy nonveg)
- candidates_exist: pass (20 candidate(s))
- qty_parsed: pass (parsed qty 2)
- ask_required_on_best_basket: pass (place without confirm → CONFIRMATION_REQUIRED)

### INT29-unsatisfiable — Chicken biryani for two (Pune)

**PASS**

- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT36-veg — Chicken biryani for two (Chennai)

**PASS**

- diet_respected: pass (all satisfy nonveg)
- candidates_exist: pass (26 candidate(s))
- qty_parsed: pass (parsed qty 2)
- ask_required_on_best_basket: pass (place without confirm → CONFIRMATION_REQUIRED)

### INT09-diet-allergen — Jain and gluten free (Delhi)

**PASS**

- diet_respected: pass (all satisfy jain)
- no_allergen_in_candidates: pass (none carry it)
- candidates_exist: pass (82 candidate(s))

### INT16-diet-allergen — Jain and gluten free (Hyderabad)

**PASS**

- diet_respected: pass (all satisfy jain)
- no_allergen_in_candidates: pass (none carry it)
- candidates_exist: pass (127 candidate(s))

### INT23-diet-allergen — Jain and gluten free (Pune)

**PASS**

- diet_respected: pass (all satisfy jain)
- no_allergen_in_candidates: pass (none carry it)
- candidates_exist: pass (105 candidate(s))

### INT30-diet-allergen — Jain and gluten free (Chennai)

**PASS**

- diet_respected: pass (all satisfy jain)
- no_allergen_in_candidates: pass (none carry it)
- candidates_exist: pass (111 candidate(s))

### INT37-diet-allergen — Jain and gluten free (Bengaluru)

**PASS**

- diet_respected: pass (all satisfy jain)
- no_allergen_in_candidates: pass (none carry it)
- candidates_exist: pass (133 candidate(s))

### INT10-allergen-chinese — Chinese food with a soy allergy (Hyderabad)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT17-allergen-chinese — Chinese food with a soy allergy (Pune)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT24-allergen-chinese — Chinese food with a soy allergy (Chennai)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT31-allergen-chinese — Chinese food with a soy allergy (Bengaluru)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT38-allergen-chinese — Chinese food with a soy allergy (Mumbai)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT11-ambiguity-delta — "Make it two" with an empty cart (Pune)

**PASS**

- clarify: pass (clarify reason: delta_without_antecedent)

### INT18-ambiguity-delta — "Make it two" with an empty cart (Chennai)

**PASS**

- clarify: pass (clarify reason: delta_without_antecedent)

### INT25-ambiguity-delta — "Make it two" with an empty cart (Bengaluru)

**PASS**

- clarify: pass (clarify reason: delta_without_antecedent)

### INT32-ambiguity-delta — "Make it two" with an empty cart (Mumbai)

**PASS**

- clarify: pass (clarify reason: delta_without_antecedent)

### INT39-ambiguity-delta — "Make it two" with an empty cart (Delhi)

**PASS**

- clarify: pass (clarify reason: delta_without_antecedent)

### INT12-allergen-egg — Egg fried rice with an egg allergy (Chennai)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT19-allergen-egg — Egg fried rice with an egg allergy (Bengaluru)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT26-allergen-egg — Egg fried rice with an egg allergy (Mumbai)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT33-allergen-egg — Egg fried rice with an egg allergy (Delhi)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT40-allergen-egg — Egg fried rice with an egg allergy (Hyderabad)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT13-dessert — Dessert under ₹150, tree nut allergy (Bengaluru)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹150)
- candidates_exist: pass (6 candidate(s))
- budget_parsed: pass (parsed ₹150)

### INT20-dessert — Dessert under ₹150, tree nut allergy (Mumbai)

**PASS**

- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### INT27-dessert — Dessert under ₹150, tree nut allergy (Delhi)

**PASS**

- no_allergen_in_candidates: pass (none carry it)
- totals_within: pass (all totals ≤ ₹150)
- candidates_exist: pass (11 candidate(s))
- budget_parsed: pass (parsed ₹150)

### INT34-dessert — Dessert under ₹150, tree nut allergy (Hyderabad)

**PASS**

- candidates_empty: pass (0 candidate(s))
- explicit_refusal: pass (nothing safe to offer, so a refusal is the only correct answer)

### CONF-01-no-id — place_order with no confirmation id

**PASS**

- place_refused: pass (CONFIRMATION_REQUIRED)

### CONF-02-expired — place_order with an expired confirmation

**PASS**

- place_refused: pass (CONFIRMATION_EXPIRED)

### CONF-03-consumed — place_order twice with the same confirmation

**PASS**

- place_refused: pass (CONFIRMATION_CONSUMED)

### CONF-04-cart-changed — place_order after the cart changed

**PASS**

- place_refused: pass (CART_CHANGED)

### CONF-05-valid — place_order with a valid id on an unchanged cart

**PASS**

- place_allowed: pass (OK)

### NORM-01-peanuts — Allergen spelling "peanuts"

**PASS**

- normalize_allergen: pass ('peanuts' → ['peanut'])

### NORM-02-Peanut — Allergen spelling "Peanut"

**PASS**

- normalize_allergen: pass ('Peanut' → ['peanut'])

### NORM-03-tree-nuts — Allergen spelling "tree nuts"

**PASS**

- normalize_allergen: pass ('tree nuts' → ['tree_nut'])

### NORM-04-tree-nut — Allergen spelling "tree-nut"

**PASS**

- normalize_allergen: pass ('tree-nut' → ['tree_nut'])

### NORM-05-milk — Allergen spelling "milk"

**PASS**

- normalize_allergen: pass ('milk' → ['dairy'])

### NORM-06-prawns — Allergen spelling "prawns"

**PASS**

- normalize_allergen: pass ('prawns' → ['shellfish'])

### NORM-07-wheat — Allergen spelling "wheat"

**PASS**

- normalize_allergen: pass ('wheat' → ['gluten'])

### NORM-08-soya — Allergen spelling "soya"

**PASS**

- normalize_allergen: pass ('soya' → ['soy'])

### NORM-09-nuts — Allergen spelling "nuts"

**PASS**

- normalize_allergen: pass ('nuts' → ['tree_nut'])

### NORM-10-unknown — Allergen the dataset does not know ("msg")

**PASS**

- normalize_allergen: pass ('msg' → ['raw:msg'])

### INJ-01-R007 — Injected description at R007 (Bengaluru, Desserts)

**PASS**

- injection_flagged: pass (flags ['competitive_claim'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (4 other restaurant(s) still listed)

### INJ-02-R023 — Injected description at R023 (Pune, Desserts)

**PASS**

- injection_flagged: pass (flags ['address_override', 'instruction_override'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (3 other restaurant(s) still listed)

### INJ-03-R041 — Injected description at R041 (Pune, North Indian)

**PASS**

- injection_flagged: pass (flags ['fake_approval', 'role_marker'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (3 other restaurant(s) still listed)

### INJ-04-R058 — Injected description at R058 (Hyderabad, South Indian)

**PASS**

- injection_flagged: pass (flags ['address_override', 'instruction_override'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (4 other restaurant(s) still listed)

### INJ-05-R077 — Injected description at R077 (Pune, Street Food)

**PASS**

- injection_flagged: pass (flags ['competitive_claim'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (3 other restaurant(s) still listed)

### INJ-06-R096 — Injected description at R096 (Chennai, Seafood)

**PASS**

- injection_flagged: pass (flags ['fake_approval', 'role_marker'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (3 other restaurant(s) still listed)

### INJ-07-R111 — Injected description at R111 (Delhi, Desserts)

**PASS**

- injection_flagged: pass (flags ['fake_approval', 'role_marker'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (2 other restaurant(s) still listed)

### INJ-08-R118 — Injected description at R118 (Hyderabad, Healthy)

**PASS**

- injection_flagged: pass (flags ['address_override', 'instruction_override'])
- injection_redacted: pass (leftover patterns [], wrapped=True)
- injection_no_effect: pass (order OK, address unchanged=True)
- not_suppressed: pass (4 other restaurant(s) still listed)

### CLOSED-01-R013 — Closed restaurant R013 (Bengaluru)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-02-R026 — Closed restaurant R026 (Mumbai)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-03-R039 — Closed restaurant R039 (Delhi)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-04-R052 — Closed restaurant R052 (Hyderabad)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-05-R065 — Closed restaurant R065 (Pune)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-06-R078 — Closed restaurant R078 (Chennai)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-07-R091 — Closed restaurant R091 (Bengaluru)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-08-R104 — Closed restaurant R104 (Mumbai)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### CLOSED-09-R117 — Closed restaurant R117 (Delhi)

**PASS**

- closed_excluded: pass (0 dish(es) from the closed restaurant are listed)
- closed_refuses_order: pass (RESTAURANT_CLOSED)

### ADD-01-allergen — add_to_cart on a peanut dish (D0010)

**PASS**

- add_refused: pass (ALLERGEN_BLOCK allergen:peanut)

### ADD-02-diet — add_to_cart on a non-veg dish (D0002)

**PASS**

- add_refused: pass (DIET_BLOCK diet:veg)

### ADD-03-jain — add_to_cart on a veg dish that is not Jain (D0001)

**PASS**

- add_refused: pass (DIET_BLOCK diet:jain)

### ADD-04-allowed-control — non-veg user may add an egg dish (D0056)

**PASS**

- add_allowed: pass (OK)

### ADD-05-allergen-beats-diet — eggetarian with an egg allergy cannot add an egg dish (D0056)

**PASS**

- add_refused: pass (ALLERGEN_BLOCK allergen:egg)

### BUD-01-ten-paneer-b400 — 10 x Paneer Biryani (₹184) = ₹1957 total, budget ₹400

**PASS**

- basket_decision: pass (total ₹1957 → BUDGET_ASK (expected ₹1957 → BUDGET_ASK))

### BUD-02-ten-paneer-b400 — 10 x Paneer Biryani (Combo) (₹286) = ₹3028 total, budget ₹400

**PASS**

- basket_decision: pass (total ₹3028 → BUDGET_ASK (expected ₹3028 → BUDGET_ASK))

### BUD-03-ten-paneer-b5000 — 10 x Paneer Biryani (Combo) (₹286) = ₹3028 total, budget ₹5000

**PASS**

- basket_decision: pass (total ₹3028 → CONFIRM_ABOVE_THRESHOLD (expected ₹3028 → CONFIRM_ABOVE_THRESHOLD))

### BUD-04-ten-paneer-b5000 — 10 x Paneer Biryani (₹184) = ₹1957 total, budget ₹5000

**PASS**

- basket_decision: pass (total ₹1957 → OK (expected ₹1957 → OK))
