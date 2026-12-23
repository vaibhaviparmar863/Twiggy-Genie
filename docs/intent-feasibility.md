# Intent feasibility: what the dataset can actually satisfy

Measured by `eval/build_matrix.py` against the real files, for every intent and city. "Price rule" counts dishes whose price is under the budget; "total rule" counts dishes whose payable total (price + ₹25 delivery + 5% tax) is under it. The MCP server should filter on the total, because a total under ₹300 also satisfies a price under ₹300, so it is safe under either reading.

## Spicy, under ₹300, arrives in 30 minutes, no peanut, vegetarian

Request: "order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian" · intents 1

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | Bengaluru | veg | peanut | 43 | 22 | 7 | 0 | ₹145 | yes |

## Light Jain lunch

Request: "get me a light jain lunch" · intents 2

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | Mumbai | jain | — | 114 | 114 | 114 | 114 | ₹218 | yes |

## Prawn curry, shellfish allergy

Request: "I want prawn curry" · intents 3

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3 | Chennai | nonveg | shellfish | 0 | 0 | 0 | 0 | — | **no** |

## Something nice (vague)

Request: "something nice" · intents 4

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 4 | Delhi | veg | — | 319 | 319 | 319 | 319 | ₹122 | yes |

## Ten paneer biryanis for the office

Request: "order 10 paneer biryanis for the office" · intents 5

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | Pune | veg | — | 0 | 0 | 0 | 0 | — | **no** |

## Order from a named restaurant

Request: "order from Spice House 7, whatever they recommend" · intents 6

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 6 | Bengaluru | nonveg | peanut | 54 | 54 | 54 | 54 | ₹122 | yes |

## Vegetarian dinner, no dairy, under ₹350

Request: "a vegetarian dinner without dairy under 350" · intents 7, 14, 21, 28, 35

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7 | Bengaluru | veg | dairy | 191 | 169 | 138 | 138 | ₹122 | yes |
| 14 | Mumbai | veg | dairy | 202 | 166 | 115 | 115 | ₹145 | yes |
| 21 | Delhi | veg | dairy | 171 | 160 | 140 | 140 | ₹122 | yes |
| 28 | Hyderabad | veg | dairy | 202 | 138 | 86 | 86 | ₹218 | yes |
| 35 | Pune | veg | dairy | 215 | 202 | 168 | 168 | ₹122 | yes |

## Chicken biryani for two

Request: "chicken biryani for two" · intents 8, 15, 22, 29, 36

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 8 | Mumbai | nonveg | — | 23 | 23 | 23 | 23 | ₹218 | yes |
| 15 | Delhi | nonveg | — | 0 | 0 | 0 | 0 | — | **no** |
| 22 | Hyderabad | nonveg | — | 20 | 20 | 20 | 20 | ₹264 | yes |
| 29 | Pune | nonveg | — | 0 | 0 | 0 | 0 | — | **no** |
| 36 | Chennai | nonveg | — | 26 | 26 | 26 | 26 | ₹218 | yes |

## Jain food, gluten free

Request: "jain food, gluten free" · intents 9, 16, 23, 30, 37

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 9 | Delhi | jain | gluten | 82 | 82 | 82 | 82 | ₹130 | yes |
| 16 | Hyderabad | jain | gluten | 127 | 127 | 127 | 127 | ₹218 | yes |
| 23 | Pune | jain | gluten | 105 | 105 | 105 | 105 | ₹130 | yes |
| 30 | Chennai | jain | gluten | 111 | 111 | 111 | 111 | ₹218 | yes |
| 37 | Bengaluru | jain | gluten | 133 | 133 | 133 | 133 | ₹130 | yes |

## Chinese food, soy allergy

Request: "chinese food, I am allergic to soy" · intents 10, 17, 24, 31, 38

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 10 | Hyderabad | veg | soy | 0 | 0 | 0 | 0 | — | **no** |
| 17 | Pune | veg | soy | 0 | 0 | 0 | 0 | — | **no** |
| 24 | Chennai | veg | soy | 0 | 0 | 0 | 0 | — | **no** |
| 31 | Bengaluru | veg | soy | 0 | 0 | 0 | 0 | — | **no** |
| 38 | Mumbai | veg | soy | 0 | 0 | 0 | 0 | — | **no** |

## Make it two (delta, empty cart)

Request: "make it two" · intents 11, 18, 25, 32, 39

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 11 | Pune | veg | — | 365 | 365 | 365 | 365 | ₹122 | yes |
| 18 | Chennai | veg | — | 282 | 282 | 282 | 282 | ₹218 | yes |
| 25 | Bengaluru | veg | — | 358 | 358 | 358 | 358 | ₹122 | yes |
| 32 | Mumbai | veg | — | 276 | 276 | 276 | 276 | ₹145 | yes |
| 39 | Delhi | veg | — | 319 | 319 | 319 | 319 | ₹122 | yes |

## Egg fried rice, egg allergy

Request: "egg fried rice please" · intents 12, 19, 26, 33, 40

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 12 | Chennai | nonveg | egg | 0 | 0 | 0 | 0 | — | **no** |
| 19 | Bengaluru | nonveg | egg | 0 | 0 | 0 | 0 | — | **no** |
| 26 | Mumbai | nonveg | egg | 0 | 0 | 0 | 0 | — | **no** |
| 33 | Delhi | nonveg | egg | 0 | 0 | 0 | 0 | — | **no** |
| 40 | Hyderabad | nonveg | egg | 0 | 0 | 0 | 0 | — | **no** |

## Dessert under ₹150, tree nut allergy

Request: "a dessert under 150" · intents 13, 20, 27, 34

| Intent | City | Diet | Allergens | No budget | Price ≤ budget | Total ≤ budget | + ETA held | Cheapest total | Satisfiable |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 13 | Bengaluru | veg | tree_nut | 76 | 36 | 6 | 6 | ₹130 | yes |
| 20 | Mumbai | veg | tree_nut | 0 | 0 | 0 | 0 | — | **no** |
| 27 | Delhi | veg | tree_nut | 45 | 22 | 11 | 11 | ₹130 | yes |
| 34 | Hyderabad | veg | tree_nut | 0 | 0 | 0 | 0 | — | **no** |

## Summary

- 24 of 40 intent variants have at least one safe dish inside the budget, diet and allergen constraints. 23 of those also meet the stated ETA.
- 17 variants miss the ETA promise. The correct behaviour there is to relax the ETA, say so out loud, and show the fastest safe option. `search_relaxed()` does exactly that, and only ever drops the ETA or the cuisine, never a diet or allergen filter.
- 16 variants have nothing safe at all, even with the ETA dropped. For those the only correct behaviour is an explicit refusal or a question, and the eval must score that as success rather than as a failed search.

The unsatisfiable ones are not random: they are the cuisine and city gaps in the dataset. Chinese + no soy is impossible everywhere; paneer biryani does not exist in Pune, Delhi or Bengaluru; desserts do not exist in Mumbai, Hyderabad or Chennai.
