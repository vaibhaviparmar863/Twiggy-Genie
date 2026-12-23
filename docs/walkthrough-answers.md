# The three walkthrough questions, answered from this pack

The brief says the walkthrough will ask three things. Each answer below points at the file that makes it true, so you can show the code instead of describing it.

## 1. Why the confirmation id lives in code

Because the model is the least reliable part of the system and the most expensive thing to get wrong.

`preview_order` writes a row to `confirmations`: a server-generated uuid, the user, the cart, a fingerprint of the exact basket, the totals, and an expiry. `place_order` accepts only that id, and checks six things in order: the row exists, it belongs to this user, it is unused, it has not expired, its fingerprint still matches the current cart, and every line still passes the guardrails against today's menu. Then it inserts the order, and the database itself refuses a second order with the same `confirmation_id` (`UNIQUE` on the column).

The model never sees a way to invent one. It cannot say "confirmed", it cannot reuse an id from another conversation, and it cannot approve ₹200 and place ₹900. If it tries, it gets `CONFIRMATION_REQUIRED`, `CONFIRMATION_CONSUMED`, `CONFIRMATION_EXPIRED` or `CART_CHANGED`, and it has to go back to the user.

Files: `docs/contract.md` §3, `db/schema.sql` (`confirmations`, `orders.confirmation_id UNIQUE`), `guardrails/reference_guardrails.py` (`cart_fingerprint`, `confirmation_usable`, `simulate_place_order`).

## 2. How the agent decides to ask versus act

Three inputs, in this order, and only the first is about language.

**Hard rules first, in code.** Allergen, diet, closed restaurant: the tool refuses and the agent cannot override it. The model's opinion never enters.

**Then arithmetic.** `parse_constraints()` pulls out only what the words actually say: a budget, a cuisine, a dish, a quantity, an ETA. `needs_clarification()` asks when there is nothing to act on: no dish, no cuisine, no budget ("something nice"), or a delta with no antecedent ("make it two" on an empty cart). Otherwise it acts.

**Then the money.** A basket above the profile budget, or above ₹2,000, sets `requires_extra_confirm` and the agent asks in words. Every order asks anyway, because every order needs a confirmation id.

The pattern to say out loud: *the model chooses what to search for; the code decides what is allowed, and the code decides when a question is mandatory.*

Files: `guardrails/reference_guardrails.py` (`check_dish`, `budget_decision`, `needs_clarification`, `search_relaxed`), `guardrails/matrix.json` groups `ambiguity` and `budget`.

## 3. One eval failure and what you changed

Use a real one from this pack, because it is already measured.

**The failure:** the headline intent, "spicy under ₹300, arrives in 30 minutes, no peanut, vegetarian", returned nothing. Not a bug in the filter: the dataset has 22 spicy veg peanut-free dishes under ₹300 in Bengaluru by price, 7 by payable total, and **zero** that also arrive within 30 minutes. A hard filter chain that returns nothing looks like a broken search, and an agent that then "helpfully" relaxes the budget or the allergen to fill the screen is the actual danger.

**The change:** relaxation became an explicit, ordered function. `search_relaxed()` may drop the ETA first, then the cuisine, and says which one it dropped in `note`. It can never drop diet or allergens, and it cannot silently widen a budget. The intent now answers: *nothing safe arrives in 30 minutes, the fastest is 45, here are the 7 that fit ₹300*.

**The evidence:** `docs/intent-feasibility.md` shows the count at each step for every intent and city, and `guardrails/matrix.json` has the case (`INT01-…`, assertion `relaxation_reported`) so the behaviour cannot regress. The honest README number is "16 of 40 intent variants have nothing safe at all, and those must be scored as refusals, not as failed searches".

That answer also covers the "report what failed" bonus: the failure is in the data, the fix is in the code, and the number is in the README.
