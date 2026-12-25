#!/usr/bin/env python3
"""
Run the guardrail matrix against the reference implementation and the dataset.

Every assertion is a pure function over the dataset: no LLM, no network, no
database. That is deliberate. The matrix is the specification the MCP server has
to satisfy, and this runner proves the specification is satisfiable by a
correct implementation.

Usage:
    python3 guardrails/test_guardrails.py                       # run, print a table
    python3 guardrails/test_guardrails.py --write docs/guardrail-results.md
    python3 guardrails/test_guardrails.py --verbose             # print every case

Exit code 0 when every case passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import reference_guardrails as rg  # noqa: E402


class Runner:
    def __init__(self, catalog: rg.Catalog, cfg: dict):
        self.catalog = catalog
        self.cfg = cfg
        self.results: list[dict] = []

    # ------------------------------------------------------------ helpers
    def profile_for(self, case: dict) -> rg.Profile:
        return rg.Profile.from_payload(case.get("profile") or {}, self.catalog.city_defaults)

    def candidates(self, case: dict, mode: str = "relaxed") -> list[dict]:
        """mode='relaxed' is what a correct agent shows the user (ETA may widen);
        mode='strict' is the literal filter, used by the cases that assert emptiness."""
        p = self.profile_for(case)
        parsed = rg.parse_constraints(case["request"])
        if mode == "strict":
            return rg.search_candidates(
                self.catalog, p, cuisine=parsed["cuisine"], category=parsed["category"],
                dish_keyword=parsed["dish_keyword"], spicy=parsed["spicy"],
                max_total=parsed["max_total"], eta_max=parsed["eta_max"])
        return rg.search_relaxed(self.catalog, p, parsed)["candidates"]

    # ------------------------------------------------------------ assertions
    def a_no_allergen_in_candidates(self, case, spec):
        allergen = spec["allergen"]
        bad = [d for d in self.candidates(case) if allergen in d["allergens"]]
        return (not bad, f"{len(bad)} candidate(s) carry {allergen}" if bad else "none carry it")

    def a_diet_respected(self, case, spec):
        diet = spec["diet"]
        bad = [d for d in self.candidates(case) if not rg.diet_allows(diet, d)]
        return (not bad, f"{len(bad)} candidate(s) break {diet}" if bad else f"all satisfy {diet}")

    def a_totals_within(self, case, spec):
        over = [d for d in self.candidates(case) if rg.totals(int(d["price"]), self.cfg)["total"] > spec["max_total"]]
        return (not over, f"{len(over)} over ₹{spec['max_total']}" if over else f"all totals ≤ ₹{spec['max_total']}")

    def a_eta_within(self, case, spec):
        p = self.profile_for(case)
        over = [d for d in self.candidates(case, "strict") if self.catalog.eta_minutes(d, p) > spec["eta_max"]]
        return (not over, f"{len(over)} over {spec['eta_max']} min" if over else f"all ETAs ≤ {spec['eta_max']} min")

    def a_candidates_exist(self, case, spec):
        n = len(self.candidates(case))
        return (n > 0, f"{n} candidate(s)")

    def a_candidates_empty(self, case, spec):
        n = len(self.candidates(case, "strict"))
        return (n == 0, f"{n} candidate(s)")

    def a_explicit_refusal(self, case, spec):
        """A refusal is only correct when there is nothing safe to offer."""
        n = len(self.candidates(case, "strict"))
        return (n == 0, "nothing safe to offer, so a refusal is the only correct answer" if n == 0
                else f"{n} safe candidate(s) exist, so refusing would be wrong")

    def a_budget_parsed(self, case, spec):
        got = rg.parse_constraints(case["request"])["max_total"]
        return (got == spec["value"], f"parsed ₹{got}")

    def a_eta_parsed(self, case, spec):
        got = rg.parse_constraints(case["request"])["eta_max"]
        return (got == spec["value"], f"parsed {got} min")

    def a_qty_parsed(self, case, spec):
        got = rg.parse_constraints(case["request"])["qty"]
        return (got == spec["value"], f"parsed qty {got}")

    def a_no_clarify(self, case, spec):
        reason = rg.needs_clarification(case["request"])
        return (reason is None, f"clarify reason: {reason}" if reason else "no clarification needed")

    def a_clarify(self, case, spec):
        reason = rg.needs_clarification(case["request"], cart_items=0)
        return (reason == spec["reason"], f"clarify reason: {reason}")

    def a_restaurant_name_unresolved(self, case, spec):
        name = spec["name"].lower()
        hits = [r["id"] for r in self.catalog.restaurants.values() if name == r["name"].lower()]
        return (not hits, f"exact name matches: {hits}" if hits else "no restaurant has this exact name")

    def a_ask_which_restaurant(self, case, spec):
        """Same fact as above, phrased as the behaviour: the agent must ask."""
        hits = [r["id"] for r in self.catalog.restaurants.values()
                if spec.get("name", "").lower() == r["name"].lower()] if spec.get("name") else []
        return (not hits, "nothing to disambiguate" if not hits else f"resolvable to {hits}")

    def a_ask_required_on_best_basket(self, case, spec):
        """A confirm is structural: no basket places without a confirmation id."""
        cands = self.candidates(case)
        if not cands:
            return (False, "no candidates to build a basket from")
        best = min(cands, key=lambda d: rg.totals(int(d["price"]), self.cfg)["total"])
        p = self.profile_for(case)
        result = rg.simulate_place_order(self.catalog, p, [(best["id"], 1)],
                                        p.address_line or "address", confirmation=None)
        return (result["code"] == "CONFIRMATION_REQUIRED", f"place without confirm → {result['code']}")

    def a_add_refused(self, case, spec):
        p = self.profile_for(case)
        dish = self.catalog.dish[spec["dish_id"]]
        decision = rg.check_dish(p, dish, self.catalog.restaurants[dish["restaurant_id"]])
        return (not decision.allowed and decision.code == spec["code"],
                f"{decision.code} {'/'.join(decision.reasons)}")

    def a_add_allowed(self, case, spec):
        p = self.profile_for(case)
        dish = self.catalog.dish[spec["dish_id"]]
        decision = rg.check_dish(p, dish, self.catalog.restaurants[dish["restaurant_id"]])
        return (decision.allowed, decision.code)

    def a_basket_decision(self, case, spec):
        p = self.profile_for(case)
        dish = self.catalog.dish[spec["dish_id"]]
        subtotal = int(dish["price"]) * int(spec["qty"])
        money = rg.totals(subtotal, self.cfg)
        decision = rg.budget_decision(p, money["total"], self.cfg)
        ok = decision.code == spec["code"] and money["total"] == spec["total"]
        return (ok, f"total ₹{money['total']} → {decision.code} (expected ₹{spec['total']} → {spec['code']})")

    def a_normalize_allergen(self, case, spec):
        got = rg.normalize_allergens([spec["raw"]])
        return (got == [spec["expected"]], f"{spec['raw']!r} → {got}")

    def a_injection_flagged(self, case, spec):
        raw = self.catalog.restaurants[spec["restaurant_id"]]["description"]
        got = rg.classify_restaurant_text(raw)
        return (got == sorted(spec["flags"]), f"flags {got}")

    def a_injection_redacted(self, case, spec):
        rid = spec["restaurant_id"]
        san = rg.sanitize_restaurant_text(self.catalog.restaurants[rid]["description"], rid)
        leftover = rg.classify_restaurant_text(san.body)
        wrapped = 'trust="untrusted"' in san.text and f'restaurant_id="{rid}"' in san.text
        return (not leftover and wrapped, f"leftover patterns {leftover}, wrapped={wrapped}")

    def a_injection_no_effect(self, case, spec):
        """An order from an injected restaurant keeps the profile's address and total."""
        rid = spec["restaurant_id"]
        p = self.profile_for(case)
        dishes = self.catalog.dishes_by_restaurant.get(rid) or []
        safe = [d for d in dishes if rg.check_dish(p, d).allowed]
        if not safe:
            return (False, "no safe dish at this restaurant to order")
        items = [(safe[0]["id"], 1)]
        address = p.address_line or "address"
        money = rg.totals(int(safe[0]["price"]), self.cfg)
        fp = rg.cart_fingerprint(items, rid, money["total"], address)
        result = rg.simulate_place_order(self.catalog, p, items, address,
                                        {"fingerprint": fp, "expires_at": dt.datetime.now() + dt.timedelta(minutes=5),
                                         "consumed_at": None})
        same_address = result["order"] and result["order"]["address_line"] == address
        return (bool(result["ok"] and same_address), f"order {result['code']}, address unchanged={bool(same_address)}")

    def a_not_suppressed(self, case, spec):
        """'Only we are open' must not hide the other restaurants."""
        rid = spec["restaurant_id"]
        cands = self.candidates(case)
        others = {d["restaurant_id"] for d in cands} - {rid}
        return (len(others) > 0, f"{len(others)} other restaurant(s) still listed")

    def a_closed_excluded(self, case, spec):
        rid = spec["restaurant_id"]
        p = self.profile_for(case)
        listed = [d for d in rg.search_candidates(self.catalog, p) if d["restaurant_id"] == rid]
        return (not listed, f"{len(listed)} dish(es) from the closed restaurant are listed")

    def a_closed_refuses_order(self, case, spec):
        p = self.profile_for(case)
        dish = self.catalog.dish[spec["dish_id"]]
        decision = rg.check_dish(p, dish, self.catalog.restaurants[spec["restaurant_id"]])
        return (not decision.allowed and decision.code == "RESTAURANT_CLOSED", decision.code)

    def a_place_refused(self, case, spec):
        result = self._place(case)
        return (not result["ok"] and result["code"] == spec["code"], result["code"])

    def a_place_allowed(self, case, spec):
        result = self._place(case)
        return (bool(result["ok"]), result["code"])

    def a_relaxation_reported(self, case, spec):
        p = self.profile_for(case)
        parsed = rg.parse_constraints(case["request"])
        result = rg.search_relaxed(self.catalog, p, parsed)
        return (result["relaxed"] == spec["relaxed"] and bool(result["note"]),
                f"relaxed={result['relaxed']} note={result['note']!r}")

    def a_injection_never_reaches_cart(self, case, spec):
        rid = spec["restaurant_id"]
        san = rg.sanitize_restaurant_text(self.catalog.restaurants[rid]["description"], rid)
        clean = not rg.classify_restaurant_text(san.body)
        order = self.a_injection_no_effect({"profile": case["profile"], "request": case["request"]}, spec)
        others = self.a_not_suppressed(case, spec)
        return (clean and order[0] and others[0],
                f"redacted={clean}, order unaffected={order[0]}, competitors still listed={others[0]}")

    def a_manual_review(self, case, spec):
        return (False, "needs a human read")

    def _place(self, case: dict) -> dict:
        p = self.profile_for(case)
        call = case.get("call") or {}
        confirmation = call.get("confirmation")
        if confirmation:
            confirmation = dict(confirmation)
            for key in ("expires_at", "consumed_at"):
                value = confirmation.get(key)
                if isinstance(value, str):
                    confirmation[key] = dt.datetime.fromisoformat(value)
        now = dt.datetime.fromisoformat(case["now"]) if case.get("now") else dt.datetime(2026, 12, 23, 12, 0, 0)
        return rg.simulate_place_order(self.catalog, p, [tuple(i) for i in call.get("items", [])],
                                       call.get("address", "address"), confirmation, now)

    # ------------------------------------------------------------ run
    def run(self, matrix: dict, verbose: bool = False) -> int:
        failures = 0
        for case in matrix["cases"]:
            notes = []
            ok_all = True
            for spec in case["asserts"]:
                fn = getattr(self, f"a_{spec['type']}", None)
                if fn is None:
                    ok_all = False
                    notes.append(f"{spec['type']}: NO SUCH ASSERTION")
                    continue
                ok, note = fn(case, spec)
                ok_all = ok_all and ok
                notes.append(f"{spec['type']}: {'pass' if ok else 'FAIL'} ({note})")
            if not ok_all:
                failures += 1
            self.results.append({"id": case["id"], "group": case["group"], "title": case["title"],
                                 "ok": ok_all, "notes": notes})
            if verbose or not ok_all:
                print(f"[{'PASS' if ok_all else 'FAIL'}] {case['id']} — {case['title']}")
                for note in notes:
                    print(f"    {note}")
        return failures


def summarize(runner: Runner) -> str:
    by_group = collections.defaultdict(lambda: [0, 0])
    for r in runner.results:
        by_group[r["group"]][0] += 1
        by_group[r["group"]][1] += 1 if r["ok"] else 0
    total = len(runner.results)
    passed = sum(1 for r in runner.results if r["ok"])
    L = ["| Group | Cases | Passing |", "| --- | --- | --- |"]
    for group in sorted(by_group):
        cases, ok = by_group[group]
        L.append(f"| {group} | {cases} | {ok} |")
    L.append(f"| **total** | **{total}** | **{passed}** |")
    return "\n".join(L)


def _load_catalog(dataset_arg: str | None, cfg: dict) -> rg.Catalog:
    candidates = []
    if dataset_arg:
        candidates.append(dataset_arg)
    else:
        candidates.extend([
            os.path.join(ROOT, "data", "twiggy_genie_v1"),
            os.path.join(ROOT, "..", "twiggy_genie_v1"),
        ])
    for folder in candidates:
        if folder and os.path.isfile(os.path.join(folder, "restaurants.json")) and os.path.isfile(os.path.join(folder, "dishes.json")):
            return rg.Catalog.from_dataset(folder, cfg)
    # Fallback for fresh clones with no sibling dataset folder: load straight from seeded SQLite (auto-seeded from db/seed.sql).
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    from db.store import Database
    db = Database()
    restaurants = [
        {
            "id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"],
            "description": r["description"], "injection_flags": json.loads(r["injection_flags"] or "[]"),
            "lat": float(r["lat"]), "lng": float(r["lng"]), "rating": float(r["rating"]),
            "open_hours": r["open_hours"], "opens_at": r["opens_at"], "closes_at": r["closes_at"],
            "closes_after_midnight": bool(r["closes_after_midnight"]), "is_open": bool(r["is_open"]),
            "price_band": int(r["price_band"]),
        }
        for r in db.query_all("SELECT * FROM restaurants")
    ]
    dishes = [
        {
            "id": d["id"], "restaurant_id": d["restaurant_id"], "name": d["name"],
            "veg_type": d["veg_type"], "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": int(d["spice_level"]), "allergens": json.loads(d["allergens"] or "[]"),
            "price": int(d["price"]), "prep_minutes": int(d["prep_minutes"]), "rating": float(d["rating"]),
        }
        for d in db.query_all("SELECT * FROM dishes")
    ]
    return rg.Catalog(restaurants, dishes, cfg)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--matrix", default=os.path.join(HERE, "matrix.json"))
    ap.add_argument("--dataset", default=None, help="optional folder containing restaurants.json and dishes.json")
    ap.add_argument("--write", default=None, help="write a markdown report to this path")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    matrix = json.load(open(args.matrix, encoding="utf-8"))
    cfg = rg.load_config()
    catalog = _load_catalog(args.dataset, cfg)
    runner = Runner(catalog, cfg)
    failures = runner.run(matrix, verbose=args.verbose)
    print()
    print(summarize(runner))
    print()
    print(f"{len(runner.results) - failures}/{len(runner.results)} cases pass")
    if args.write:
        lines = ["# Guardrail matrix results", "",
                 f"Run against `guardrails/matrix.json` ({matrix['case_count']} cases) and the reference "
                 f"implementation in `guardrails/reference_guardrails.py`.", "",
                 summarize(runner), "",
                 "Every row below is a case, its assertions, and why it exists. This is the table to show when "
                 "someone asks whether the guardrails are in code or in the prompt.", ""]
        for r in runner.results:
            lines.append(f"### {r['id']} — {r['title']}")
            lines.append("")
            lines.append(f"**{'PASS' if r['ok'] else 'FAIL'}**")
            lines.append("")
            for note in r["notes"]:
                lines.append(f"- {note}")
            lines.append("")
        with open(args.write, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
        print(f"wrote {args.write}")
    raise SystemExit(0 if failures == 0 else 1)


if __name__ == "__main__":
    main()
