"""Shared Twiggy Commerce & Guardrail service layer.

Both the REST API (api/routes.py) and the MCP server (mcp/server.py) call these
functions. Every safety rule lives in guardrails/reference_guardrails.py and is
invoked here on every write and read — never in a prompt.
"""

from __future__ import annotations

import json
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from api.auth import user_to_profile
from api.errors import TwiggyError
from db.store import Database, new_uuid, utc_now_iso
from guardrails.reference_guardrails import (
    CANONICAL_ALLERGENS,
    Catalog,
    Profile,
    budget_decision,
    cart_fingerprint,
    check_dish,
    confirmation_usable,
    diet_allows,
    requires_extra_confirm,
    sanitize_restaurant_text,
    search_relaxed,
    totals,
)

ORDER_FLOW = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE_STATUSES = frozenset({"PLACED", "ACCEPTED"})
ACTIVE_STATUSES = frozenset({"PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY"})
VALID_CUISINES = frozenset({
    "South Indian", "North Indian", "Chinese", "Biryani",
    "Street Food", "Healthy", "Seafood", "Desserts",
})


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    s = ts.replace("Z", "+00:00")
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso_after_seconds(seconds: int, base: datetime | None = None) -> str:
    now = base or datetime.now(timezone.utc)
    return (now + timedelta(seconds=seconds)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iso_after_minutes(minutes: int, base: datetime | None = None) -> str:
    now = base or datetime.now(timezone.utc)
    return (now + timedelta(minutes=minutes)).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _restaurant_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "city": row["city"],
        "cuisine": row["cuisine"],
        "description": row["description"],
        "injection_flags": json.loads(row["injection_flags"] or "[]"),
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "rating": float(row["rating"]),
        "open_hours": row["open_hours"],
        "opens_at": row["opens_at"],
        "closes_at": row["closes_at"],
        "closes_after_midnight": bool(row["closes_after_midnight"]),
        "is_open": bool(row["is_open"]),
        "price_band": int(row["price_band"]),
    }


def _dish_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "name": row["name"],
        "veg_type": row["veg_type"],
        "jain_friendly": bool(row["jain_friendly"]),
        "spice_level": int(row["spice_level"]),
        "allergens": json.loads(row["allergens"] or "[]"),
        "price": int(row["price"]),
        "prep_minutes": int(row["prep_minutes"]),
        "rating": float(row["rating"]),
    }


def _dish_summary(
    catalog: Catalog,
    profile: Profile,
    dish: dict[str, Any],
    restaurant: dict[str, Any],
) -> dict[str, Any]:
    # Check dish against user's allergen & diet (not restaurant closed state here)
    # so get_menu can distinguish allergen/diet blocks accurately.
    decision = check_dish(profile, dish, restaurant=None)
    eta = catalog.eta_minutes(dish, profile)
    est = totals(int(dish["price"]), catalog.config)["total"]
    return {
        "dish_id": dish["id"],
        "name": dish["name"],
        "price": int(dish["price"]),
        "veg_type": dish["veg_type"],
        "jain_friendly": bool(dish["jain_friendly"]),
        "spice_level": int(dish["spice_level"]),
        "allergens": list(dish["allergens"]),
        "prep_minutes": int(dish["prep_minutes"]),
        "rating": float(dish["rating"]),
        "eta_minutes": int(eta),
        "total_estimate": int(est),
        "safe_for_user": bool(decision.allowed),
        "blocked_reasons": list(decision.reasons),
    }


class TwiggyService:
    """Thread-safe commerce service backed by SQLite + reference guardrails."""

    def __init__(self, db: Database):
        self.db = db
        self._order_subscribers_lock = threading.Lock()
        self._order_subscribers: dict[str, list[threading.Event]] = {}
        self._sim_stop = threading.Event()
        self._sim_thread: threading.Thread | None = None

    # ----------------------------------------------------------------- catalog
    def build_catalog(self) -> Catalog:
        """Build a live Catalog view directly from DB rows and app_config."""
        cfg = self.db.load_config()
        r_rows = self.db.query_all("SELECT * FROM restaurants")
        d_rows = self.db.query_all("SELECT * FROM dishes")
        restaurants = [_restaurant_dict(r) for r in r_rows]
        dishes = [_dish_dict(d) for d in d_rows]
        return Catalog(restaurants, dishes, cfg)

    def get_profile(self, user_row: dict[str, Any] | Any) -> Profile:
        return user_to_profile(user_row, self.db.city_defaults())

    def log_tool_call(
        self,
        user_id: str | None,
        tool: str,
        args: dict[str, Any],
        ok: bool,
        latency_ms: int,
        error_code: str | None = None,
        order_id: str | None = None,
    ) -> None:
        try:
            self.db.execute(
                """
                INSERT INTO tool_call_log (user_id, tool, args, ok, error_code, latency_ms, order_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id, tool, json.dumps(args or {}), 1 if ok else 0,
                    error_code, max(0, int(latency_ms)), order_id, utc_now_iso(),
                ),
            )
        except Exception:
            pass

    def log_guardrail_event(
        self,
        user_id: str | None,
        tool: str,
        rule: str,
        dish_id: str | None = None,
        restaurant_id: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        try:
            self.db.execute(
                """
                INSERT INTO guardrail_events (user_id, tool, rule, dish_id, restaurant_id, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (user_id, tool, rule, dish_id, restaurant_id, json.dumps(detail or {}), utc_now_iso()),
            )
        except Exception:
            pass

    # ------------------------------------------------------------------ search
    def search_restaurants(
        self,
        user_row: dict[str, Any],
        *,
        city: str | None = None,
        cuisine: str | None = None,
        dish_keyword: str | None = None,
        spicy: bool | None = None,
        max_total: int | None = None,
        eta_max_minutes: int | None = None,
        min_rating: float | None = None,
        veg_only: bool | None = None,
        limit: int = 5,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        profile = self.get_profile(user_row)
        catalog = self.build_catalog()

        # city cannot be used to escape the caller's profile city
        if city is not None and str(city).strip() != "":
            req_city = str(city).strip()
            if profile.city and req_city.lower() != profile.city.lower():
                raise TwiggyError(
                    "INVALID_ARGUMENT",
                    f"Cannot search outside your profile city ({profile.city}). Update your profile to switch cities.",
                    {"requested_city": req_city, "profile_city": profile.city},
                )

        if cuisine is not None and cuisine not in VALID_CUISINES:
            raise TwiggyError(
                "INVALID_ARGUMENT",
                f"Unknown cuisine '{cuisine}'.",
                {"cuisine": cuisine, "valid_cuisines": sorted(VALID_CUISINES)},
            )

        if limit < 1 or limit > 20:
            raise TwiggyError("INVALID_ARGUMENT", "limit must be between 1 and 20.")

        # veg_only can ONLY narrow, never loosen a veg/jain profile.
        effective_profile = profile
        if veg_only is True and profile.diet in ("nonveg", "eggetarian"):
            effective_profile = Profile(
                diet="veg",
                allergens=profile.allergens,
                city=profile.city,
                budget=profile.budget,
                lat=profile.lat,
                lng=profile.lng,
                address_line=profile.address_line,
            )

        parsed = {
            "cuisine": cuisine,
            "category": None,
            "dish_keyword": (dish_keyword or "").strip() or None,
            "spicy": bool(spicy),
            "max_total": int(max_total) if max_total is not None else None,
            "eta_max": int(eta_max_minutes) if eta_max_minutes is not None else None,
        }

        relaxed_result = search_relaxed(catalog, effective_profile, parsed, allow_cuisine_fallback=False)
        candidates = relaxed_result["candidates"]
        relaxed = list(relaxed_result["relaxed"])
        note = relaxed_result["note"]

        # Apply min_rating filter strictly (never relaxed).
        if min_rating is not None:
            candidates = [
                d for d in candidates
                if float(catalog.restaurants[d["restaurant_id"]]["rating"]) >= float(min_rating)
            ]
            if not candidates and note is None:
                note = f"nothing safe matches min_rating >= {min_rating}"

        # Group matching dishes by restaurant (dedupe on id, never name).
        by_rest: dict[str, list[dict[str, Any]]] = {}
        for d in candidates:
            by_rest.setdefault(d["restaurant_id"], []).append(d)

        ranked_items: list[dict[str, Any]] = []
        for rest_id, dishes in by_rest.items():
            rest = catalog.restaurants[rest_id]
            # Closed restaurants are NEVER returned.
            if not rest["is_open"]:
                continue

            # Always sanitize restaurant prose before returning it.
            sanitized = sanitize_restaurant_text(rest["description"], restaurant_id=rest_id, redact=True)
            if sanitized.flags:
                self.log_guardrail_event(
                    user_row["id"],
                    "search_restaurants",
                    "prompt_injection_redacted",
                    restaurant_id=rest_id,
                    detail={"flags": sanitized.flags},
                )

            # Sort matching dishes by ETA asc, then price asc, then rating desc.
            dishes_sorted = sorted(
                dishes,
                key=lambda d: (catalog.eta_minutes(d, profile), int(d["price"]), -float(d["rating"])),
            )
            matching_summaries = [_dish_summary(catalog, effective_profile, d, rest) for d in dishes_sorted[:8]]
            rest_eta = min(m["eta_minutes"] for m in matching_summaries)

            ranked_items.append({
                "restaurant_id": rest_id,
                "name": rest["name"],
                "city": rest["city"],
                "cuisine": rest["cuisine"],
                "rating": float(rest["rating"]),
                "price_band": int(rest["price_band"]),
                "is_open": True,
                "eta_minutes": int(rest_eta),
                "description": sanitized.text,
                "matching_dishes": matching_summaries,
            })

        ranked_items.sort(key=lambda r: (r["eta_minutes"], -r["rating"], r["restaurant_id"]))

        offset = 0
        if cursor:
            try:
                offset = max(0, int(cursor))
            except ValueError:
                raise TwiggyError("INVALID_ARGUMENT", "Invalid pagination cursor.")

        page = ranked_items[offset: offset + limit]
        next_cursor = str(offset + limit) if (offset + limit) < len(ranked_items) else None

        applied_filters = {
            "city": effective_profile.city,
            "diet": effective_profile.diet,
            "allergens_excluded": list(effective_profile.allergens),
            "cuisine": cuisine,
            "dish_keyword": parsed["dish_keyword"],
            "spicy": parsed["spicy"],
            "max_total": parsed["max_total"],
            "eta_max_minutes": parsed["eta_max"],
            "min_rating": min_rating,
            "veg_only": bool(veg_only) if veg_only is not None else False,
            "exclude_closed": True,
        }

        return {
            "results": page,
            "applied_filters": applied_filters,
            "relaxed": relaxed,
            "note": note,
            "next_cursor": next_cursor,
        }

    # -------------------------------------------------------------------- menu
    def get_menu(
        self,
        user_row: dict[str, Any],
        restaurant_id: str,
        include_blocked: bool = True,
    ) -> dict[str, Any]:
        rest_row = self.db.query_one("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,))
        if not rest_row:
            raise TwiggyError("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.", {"restaurant_id": restaurant_id})

        catalog = self.build_catalog()
        profile = self.get_profile(user_row)
        rest = _restaurant_dict(rest_row)

        sanitized = sanitize_restaurant_text(rest["description"], restaurant_id=rest["id"], redact=True)
        if sanitized.flags:
            self.log_guardrail_event(
                user_row["id"],
                "get_menu",
                "prompt_injection_redacted",
                restaurant_id=rest["id"],
                detail={"flags": sanitized.flags},
            )

        dish_rows = self.db.query_all(
            "SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY price ASC, name ASC, id ASC",
            (restaurant_id,),
        )
        all_summaries = [_dish_summary(catalog, profile, _dish_dict(r), rest) for r in dish_rows]
        blocked_count = sum(1 for d in all_summaries if not d["safe_for_user"])
        dishes_out = all_summaries if include_blocked else [d for d in all_summaries if d["safe_for_user"]]

        return {
            "restaurant_id": rest["id"],
            "name": rest["name"],
            "city": rest["city"],
            "cuisine": rest["cuisine"],
            "is_open": bool(rest["is_open"]),
            "open_hours": rest["open_hours"],
            "description": sanitized.text,
            "dishes": dishes_out,
            "blocked_count": blocked_count,
        }

    # -------------------------------------------------------------------- cart
    def _ensure_open_cart(self, conn: Any, user_id: str) -> str:
        row = conn.execute(
            "SELECT id FROM carts WHERE user_id = ? AND status = 'open'",
            (user_id,),
        ).fetchone()
        if row:
            return row["id"]
        cart_id = new_uuid()
        now = utc_now_iso()
        expires = _iso_after_seconds(86400)
        conn.execute(
            """
            INSERT INTO carts (id, user_id, restaurant_id, status, created_at, updated_at, expires_at)
            VALUES (?, ?, NULL, 'open', ?, ?, ?)
            """,
            (cart_id, user_id, now, now, expires),
        )
        return cart_id

    def _build_cart_payload(self, user_row: dict[str, Any], catalog: Catalog | None = None) -> dict[str, Any]:
        catalog = catalog or self.build_catalog()
        profile = self.get_profile(user_row)
        cfg = catalog.config

        cart_row = self.db.query_one(
            "SELECT * FROM carts WHERE user_id = ? AND status = 'open'",
            (user_row["id"],),
        )
        if not cart_row:
            return {
                "cart_id": new_uuid(),
                "restaurant_id": None,
                "restaurant_name": None,
                "items": [],
                "subtotal": 0,
                "delivery_fee": 0,
                "tax": 0,
                "total": 0,
                "eta_minutes": 0,
            }

        lines = self.db.query_all(
            """
            SELECT ci.dish_id, ci.qty, d.name, d.veg_type, d.allergens,
                   d.price AS unit_price, d.prep_minutes, d.restaurant_id
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            WHERE ci.cart_id = ?
            ORDER BY ci.added_at ASC, ci.dish_id ASC
            """,
            (cart_row["id"],),
        )

        items_out: list[dict[str, Any]] = []
        subtotal = 0
        max_prep = 0
        rest_id = cart_row["restaurant_id"]
        rest_name = None

        for ln in lines:
            qty = int(ln["qty"])
            unit = int(ln["unit_price"])
            line_total = unit * qty
            subtotal += line_total
            max_prep = max(max_prep, int(ln["prep_minutes"]))
            rest_id = ln["restaurant_id"]
            items_out.append({
                "dish_id": ln["dish_id"],
                "name": ln["name"],
                "qty": qty,
                "unit_price": unit,
                "line_total": line_total,
                "allergens": json.loads(ln["allergens"] or "[]"),
                "veg_type": ln["veg_type"],
            })

        if rest_id and rest_id in catalog.restaurants:
            rest = catalog.restaurants[rest_id]
            rest_name = rest["name"]
        else:
            rest = None

        if not items_out:
            return {
                "cart_id": cart_row["id"],
                "restaurant_id": None,
                "restaurant_name": None,
                "items": [],
                "subtotal": 0,
                "delivery_fee": 0,
                "tax": 0,
                "total": 0,
                "eta_minutes": 0,
            }

        money = totals(subtotal, cfg)
        eta = max_prep + (catalog.travel_minutes(rest, profile.lat, profile.lng) if rest else 0)
        return {
            "cart_id": cart_row["id"],
            "restaurant_id": rest_id,
            "restaurant_name": rest_name,
            "items": items_out,
            "subtotal": money["subtotal"],
            "delivery_fee": money["delivery_fee"],
            "tax": money["tax"],
            "total": money["total"],
            "eta_minutes": int(eta),
        }

    def _cart_warnings(self, profile: Profile, cart: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
        warnings: list[str] = []
        raw_allergens = [a[4:] for a in profile.allergens if a.startswith("raw:")]
        if raw_allergens:
            warnings.append(
                f"Dataset cannot automatically verify allergen tag(s): {', '.join(raw_allergens)}. Please verify with the restaurant."
            )
        if cart["total"] > 0:
            if profile.budget is not None and cart["total"] > profile.budget:
                warnings.append(f"Total ₹{cart['total']} exceeds your profile budget of ₹{profile.budget}.")
            if requires_extra_confirm(cart["total"], cfg):
                warnings.append(
                    f"High-value order: total ₹{cart['total']} is above ₹{cfg['confirm_threshold']}. Explicit extra confirmation required."
                )
        return warnings

    def add_to_cart(self, user_row: dict[str, Any], dish_id: str, qty: int = 1) -> dict[str, Any]:
        if not isinstance(qty, int) or isinstance(qty, bool) or qty < 1:
            raise TwiggyError("INVALID_ARGUMENT", "qty must be a positive integer.")

        cfg = self.db.load_config()
        max_qty = int(cfg["max_cart_qty"])
        if qty > max_qty:
            raise TwiggyError("QTY_LIMIT", f"Maximum quantity per dish is {max_qty}.", {"qty": qty, "max_qty": max_qty})

        dish_row = self.db.query_one("SELECT * FROM dishes WHERE id = ?", (dish_id,))
        if not dish_row:
            raise TwiggyError("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.", {"dish_id": dish_id})
        rest_row = self.db.query_one("SELECT * FROM restaurants WHERE id = ?", (dish_row["restaurant_id"],))
        if not rest_row:
            raise TwiggyError("RESTAURANT_NOT_FOUND", f"Restaurant '{dish_row['restaurant_id']}' not found.")

        dish = _dish_dict(dish_row)
        rest = _restaurant_dict(rest_row)
        profile = self.get_profile(user_row)

        # SAFETY GATE: always run allergen, diet, and restaurant-open checks on every add_to_cart.
        decision = check_dish(profile, dish, rest)
        if not decision.allowed:
            self.log_guardrail_event(
                user_row["id"],
                "add_to_cart",
                decision.code,
                dish_id=dish["id"],
                restaurant_id=rest["id"],
                detail={"reasons": decision.reasons, "dish_name": dish["name"]},
            )
            if decision.code == "ALLERGEN_BLOCK":
                hit = [r.split(":", 1)[1] for r in decision.reasons if r.startswith("allergen:")]
                msg = f"Blocked: {dish['name']} contains {', '.join(hit)}."
            elif decision.code == "DIET_BLOCK":
                msg = f"Blocked: {dish['name']} does not match your {profile.diet} diet."
            else:
                msg = f"Blocked: {rest['name']} is currently closed."
            raise TwiggyError(decision.code, msg, decision.detail, retryable=False)

        with self.db.transaction() as conn:
            cart_id = self._ensure_open_cart(conn, user_row["id"])
            cart_row = conn.execute("SELECT * FROM carts WHERE id = ?", (cart_id,)).fetchone()
            item_count = conn.execute("SELECT COUNT(*) AS c FROM cart_items WHERE cart_id = ?", (cart_id,)).fetchone()["c"]

            if item_count > 0 and cart_row["restaurant_id"] and cart_row["restaurant_id"] != rest["id"]:
                cur_rest = conn.execute("SELECT name FROM restaurants WHERE id = ?", (cart_row["restaurant_id"],)).fetchone()
                raise TwiggyError(
                    "CART_RESTAURANT_CONFLICT",
                    f"Your cart already has items from {cur_rest['name'] if cur_rest else cart_row['restaurant_id']}. Clear the cart before ordering from {rest['name']}.",
                    {"current_restaurant_id": cart_row["restaurant_id"], "requested_restaurant_id": rest["id"]},
                )

            existing = conn.execute(
                "SELECT id, qty FROM cart_items WHERE cart_id = ? AND dish_id = ?",
                (cart_id, dish["id"]),
            ).fetchone()
            now = utc_now_iso()
            if existing:
                new_qty = int(existing["qty"]) + qty
                if new_qty > max_qty:
                    raise TwiggyError(
                        "QTY_LIMIT",
                        f"Adding {qty} more would exceed the limit of {max_qty} for {dish['name']}.",
                        {"current_qty": int(existing["qty"]), "requested_add": qty, "max_qty": max_qty},
                    )
                conn.execute("UPDATE cart_items SET qty = ? WHERE id = ?", (new_qty, existing["id"]))
            else:
                conn.execute(
                    "INSERT INTO cart_items (id, cart_id, dish_id, qty, added_at) VALUES (?, ?, ?, ?, ?)",
                    (new_uuid(), cart_id, dish["id"], qty, now),
                )
            conn.execute(
                "UPDATE carts SET restaurant_id = ?, updated_at = ? WHERE id = ?",
                (rest["id"], now, cart_id),
            )

        cart = self._build_cart_payload(user_row)
        warnings = self._cart_warnings(profile, cart, cfg)
        return {
            "cart": cart,
            "guardrail": {"allowed": True, "code": "OK", "reasons": []},
            "warnings": warnings,
        }

    def update_cart_item(self, user_row: dict[str, Any], dish_id: str, qty: int) -> dict[str, Any]:
        if not isinstance(qty, int) or isinstance(qty, bool):
            raise TwiggyError("INVALID_ARGUMENT", "qty must be an integer.")
        cfg = self.db.load_config()
        if qty > int(cfg["max_cart_qty"]):
            raise TwiggyError("QTY_LIMIT", f"Maximum quantity per dish is {cfg['max_cart_qty']}.")

        with self.db.transaction() as conn:
            cart_row = conn.execute(
                "SELECT id FROM carts WHERE user_id = ? AND status = 'open'",
                (user_row["id"],),
            ).fetchone()
            if not cart_row:
                raise TwiggyError("CART_EMPTY", "Your cart is empty.")
            existing = conn.execute(
                "SELECT id FROM cart_items WHERE cart_id = ? AND dish_id = ?",
                (cart_row["id"], dish_id),
            ).fetchone()
            if not existing:
                raise TwiggyError("DISH_NOT_FOUND", f"Dish '{dish_id}' is not in your cart.")
            if qty <= 0:
                conn.execute("DELETE FROM cart_items WHERE id = ?", (existing["id"],))
            else:
                conn.execute("UPDATE cart_items SET qty = ? WHERE id = ?", (qty, existing["id"]))

            remaining = conn.execute("SELECT COUNT(*) AS c FROM cart_items WHERE cart_id = ?", (cart_row["id"],)).fetchone()["c"]
            if remaining == 0:
                conn.execute("UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ?", (utc_now_iso(), cart_row["id"]))
            else:
                conn.execute("UPDATE carts SET updated_at = ? WHERE id = ?", (utc_now_iso(), cart_row["id"]))

        return self.view_cart(user_row)

    def remove_cart_item(self, user_row: dict[str, Any], dish_id: str) -> dict[str, Any]:
        return self.update_cart_item(user_row, dish_id, 0)

    def clear_cart(self, user_row: dict[str, Any]) -> dict[str, Any]:
        with self.db.transaction() as conn:
            cart_row = conn.execute(
                "SELECT id FROM carts WHERE user_id = ? AND status = 'open'",
                (user_row["id"],),
            ).fetchone()
            if cart_row:
                conn.execute("DELETE FROM cart_items WHERE cart_id = ?", (cart_row["id"],))
                conn.execute("UPDATE carts SET restaurant_id = NULL, updated_at = ? WHERE id = ?", (utc_now_iso(), cart_row["id"]))
        return self.view_cart(user_row)

    def view_cart(self, user_row: dict[str, Any]) -> dict[str, Any]:
        catalog = self.build_catalog()
        profile = self.get_profile(user_row)
        cfg = catalog.config
        cart = self._build_cart_payload(user_row, catalog)
        within_budget = True if (profile.budget is None or cart["total"] <= profile.budget) else False
        needs_extra = requires_extra_confirm(cart["total"], cfg)
        return {
            "cart": cart,
            "budget": {
                "profile_budget": profile.budget,
                "within_budget": within_budget,
                "needs_extra_confirmation": needs_extra,
            },
            "warnings": self._cart_warnings(profile, cart, cfg),
        }

    # ----------------------------------------------------------- preview/place
    def preview_order(self, user_row: dict[str, Any]) -> dict[str, Any]:
        catalog = self.build_catalog()
        profile = self.get_profile(user_row)
        cfg = catalog.config
        cart = self._build_cart_payload(user_row, catalog)

        if not cart["items"]:
            raise TwiggyError("CART_EMPTY", "Your cart is empty. Add at least one dish before previewing.")

        rest_id = cart["restaurant_id"]
        rest = catalog.restaurants.get(rest_id)
        if not rest or not rest["is_open"]:
            self.log_guardrail_event(user_row["id"], "preview_order", "RESTAURANT_CLOSED", restaurant_id=rest_id)
            raise TwiggyError("RESTAURANT_CLOSED", f"{cart['restaurant_name'] or rest_id} is currently closed.")

        # Re-check every line against live menu and user profile.
        for item in cart["items"]:
            dish = catalog.dish.get(item["dish_id"])
            if not dish:
                raise TwiggyError("DISH_UNAVAILABLE", f"Dish {item['dish_id']} is no longer available.")
            decision = check_dish(profile, dish, rest)
            if not decision.allowed:
                self.log_guardrail_event(
                    user_row["id"], "preview_order", decision.code,
                    dish_id=dish["id"], restaurant_id=rest["id"], detail={"reasons": decision.reasons},
                )
                raise TwiggyError(decision.code, f"Cannot preview: {dish['name']} violates {', '.join(decision.reasons)}.", decision.detail)

        address_line = profile.address_line or f"{profile.city} (default drop point)"
        items_pairs = [(i["dish_id"], int(i["qty"])) for i in cart["items"]]
        fp = cart_fingerprint(items_pairs, rest_id, cart["total"], address_line)

        bdec = budget_decision(profile, cart["total"], cfg)
        extra_confirm = bool(bdec.needs_user_confirmation)
        if extra_confirm:
            self.log_guardrail_event(
                user_row["id"], "preview_order", bdec.code,
                restaurant_id=rest_id, detail=bdec.detail,
            )

        confirmation_id = new_uuid()
        now_dt = datetime.now(timezone.utc)
        created_at = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        expires_at = _iso_after_seconds(int(cfg["confirmation_ttl_seconds"]), now_dt)

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO confirmations (
                    id, user_id, cart_id, fingerprint,
                    subtotal, delivery_fee, tax, total,
                    requires_extra_confirm, created_at, expires_at, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    confirmation_id, user_row["id"], cart["cart_id"], fp,
                    cart["subtotal"], cart["delivery_fee"], cart["tax"], cart["total"],
                    1 if extra_confirm else 0, created_at, expires_at,
                ),
            )

        lines_txt = ", ".join(f"{i['qty']}x {i['name']} (₹{i['line_total']})" for i in cart["items"])
        extra_note = ""
        if requires_extra_confirm(cart["total"], cfg):
            extra_note = f" [EXTRA CONFIRMATION REQUIRED: above ₹{cfg['confirm_threshold']}]"
        elif profile.budget is not None and cart["total"] > profile.budget:
            extra_note = f" [OVER BUDGET: profile budget is ₹{profile.budget}]"

        summary_text = (
            f"Order preview from {rest['name']}: {lines_txt}. "
            f"Subtotal ₹{cart['subtotal']} + delivery ₹{cart['delivery_fee']} + tax ₹{cart['tax']} = "
            f"Total ₹{cart['total']}. ETA ~{cart['eta_minutes']} min to {address_line}.{extra_note}"
        )

        return {
            "confirmation_id": confirmation_id,
            "expires_at": expires_at,
            "cart": cart,
            "address_line": address_line,
            "requires_extra_confirm": extra_confirm,
            "summary_text": summary_text,
            "warnings": self._cart_warnings(profile, cart, cfg),
        }

    def _order_dict(self, order_row: Any) -> dict[str, Any]:
        rest_row = self.db.query_one("SELECT name FROM restaurants WHERE id = ?", (order_row["restaurant_id"],))
        items_rows = self.db.query_all(
            """
            SELECT dish_id, name_snapshot, unit_price, qty, line_total, veg_type_snapshot, allergens_snapshot
            FROM order_items WHERE order_id = ? ORDER BY dish_id
            """,
            (order_row["id"],),
        )
        items = [
            {
                "dish_id": r["dish_id"],
                "name": r["name_snapshot"],
                "unit_price": int(r["unit_price"]),
                "qty": int(r["qty"]),
                "line_total": int(r["line_total"]),
                "veg_type": r["veg_type_snapshot"],
                "allergens": json.loads(r["allergens_snapshot"] or "[]"),
            }
            for r in items_rows
        ]
        return {
            "order_id": order_row["id"],
            "status": order_row["status"],
            "restaurant_id": order_row["restaurant_id"],
            "restaurant_name": rest_row["name"] if rest_row else order_row["restaurant_id"],
            "items": items,
            "subtotal": int(order_row["subtotal"]),
            "delivery_fee": int(order_row["delivery_fee"]),
            "tax": int(order_row["tax"]),
            "total": int(order_row["total"]),
            "address_line": order_row["address_line"],
            "eta_minutes": int(order_row["eta_minutes"]),
            "placed_at": order_row["placed_at"],
            "expected_delivery_at": order_row["expected_delivery_at"],
        }

    def _timeline(self, order_id: str) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT status, created_at, note FROM order_status_events WHERE order_id = ? ORDER BY id ASC",
            (order_id,),
        )
        return [{"status": r["status"], "at": r["created_at"], "note": r["note"]} for r in rows]

    def place_order(
        self,
        user_row: dict[str, Any],
        confirmation_id: str | None,
        acknowledged_total: int | None = None,
    ) -> dict[str, Any]:
        if not confirmation_id or not isinstance(confirmation_id, str):
            raise TwiggyError("CONFIRMATION_REQUIRED", "A valid confirmation_id from preview_order is required.")

        catalog = self.build_catalog()
        profile = self.get_profile(user_row)
        cfg = catalog.config
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        address_line = profile.address_line or f"{profile.city} (default drop point)"
        lat = profile.lat if profile.lat is not None else self.db.city_defaults()[profile.city]["lat"]
        lng = profile.lng if profile.lng is not None else self.db.city_defaults()[profile.city]["lng"]

        with self.db.transaction() as conn:
            # Gate 1 & 2: exists and belongs to caller (never leak another user's id).
            conf = conn.execute("SELECT * FROM confirmations WHERE id = ?", (confirmation_id,)).fetchone()
            if not conf or conf["user_id"] != user_row["id"]:
                raise TwiggyError(
                    "CONFIRMATION_REQUIRED",
                    "Invalid or missing confirmation_id. Call preview_order first and obtain user approval.",
                    {"confirmation_id": confirmation_id},
                )

            # Gate 3 & 4: unconsumed and unexpired.
            base_check = confirmation_usable(
                {
                    "fingerprint": conf["fingerprint"],
                    "current_fingerprint": conf["fingerprint"],
                    "consumed_at": _parse_iso(conf["consumed_at"]),
                    "expires_at": _parse_iso(conf["expires_at"]),
                },
                now=now_dt,
            )
            if not base_check.allowed:
                if base_check.code == "CONFIRMATION_CONSUMED":
                    raise TwiggyError("CONFIRMATION_CONSUMED", "This confirmation_id has already been used.")
                raise TwiggyError("CONFIRMATION_EXPIRED", "This confirmation_id has expired. Call preview_order again.")

            # Fetch caller's current open cart.
            cart_row = conn.execute(
                "SELECT * FROM carts WHERE user_id = ? AND status = 'open'",
                (user_row["id"],),
            ).fetchone()
            if not cart_row:
                raise TwiggyError("CART_EMPTY", "Your cart is empty.")

            line_rows = conn.execute(
                """
                SELECT ci.dish_id, ci.qty, d.name, d.price, d.veg_type,
                       d.jain_friendly, d.allergens, d.prep_minutes, d.restaurant_id
                FROM cart_items ci
                JOIN dishes d ON d.id = ci.dish_id
                WHERE ci.cart_id = ?
                ORDER BY ci.dish_id ASC
                """,
                (cart_row["id"],),
            ).fetchall()
            if not line_rows:
                raise TwiggyError("CART_EMPTY", "Your cart is empty.")

            rest_ids = {ln["restaurant_id"] for ln in line_rows}
            if len(rest_ids) != 1:
                raise TwiggyError("CART_RESTAURANT_CONFLICT", "Cart contains items from multiple restaurants.")
            rest_id = rest_ids.pop()
            rest_row = conn.execute("SELECT * FROM restaurants WHERE id = ?", (rest_id,)).fetchone()
            if not rest_row:
                raise TwiggyError("RESTAURANT_NOT_FOUND", f"Restaurant '{rest_id}' not found.")
            rest = _restaurant_dict(rest_row)

            # Gate 6: re-run every safety guardrail against today's live DB menu.
            if not rest["is_open"]:
                self.log_guardrail_event(user_row["id"], "place_order", "RESTAURANT_CLOSED", restaurant_id=rest_id)
                raise TwiggyError("RESTAURANT_CLOSED", f"{rest['name']} is currently closed.")

            subtotal = 0
            max_prep = 0
            items_pairs: list[tuple[str, int]] = []
            for ln in line_rows:
                dish = {
                    "id": ln["dish_id"],
                    "restaurant_id": ln["restaurant_id"],
                    "name": ln["name"],
                    "veg_type": ln["veg_type"],
                    "jain_friendly": bool(ln["jain_friendly"]),
                    "allergens": json.loads(ln["allergens"] or "[]"),
                    "price": int(ln["price"]),
                    "prep_minutes": int(ln["prep_minutes"]),
                }
                dec = check_dish(profile, dish, rest)
                if not dec.allowed:
                    self.log_guardrail_event(
                        user_row["id"], "place_order", dec.code,
                        dish_id=dish["id"], restaurant_id=rest_id, detail={"reasons": dec.reasons},
                    )
                    raise TwiggyError(
                        dec.code,
                        f"Order blocked at checkout: {dish['name']} violates {', '.join(dec.reasons)}.",
                        dec.detail,
                    )
                qty = int(ln["qty"])
                subtotal += int(ln["price"]) * qty
                max_prep = max(max_prep, int(ln["prep_minutes"]))
                items_pairs.append((ln["dish_id"], qty))

            money = totals(subtotal, cfg)

            # Gate 5: fingerprint must match the previewed cart, restaurant, total, and address.
            current_fp = cart_fingerprint(items_pairs, rest_id, money["total"], address_line)
            fp_check = confirmation_usable(
                {
                    "fingerprint": conf["fingerprint"],
                    "current_fingerprint": current_fp,
                    "consumed_at": _parse_iso(conf["consumed_at"]),
                    "expires_at": _parse_iso(conf["expires_at"]),
                },
                now=now_dt,
            )
            if not fp_check.allowed:
                raise TwiggyError(
                    fp_check.code,
                    "Your cart or delivery details changed after preview_order. Call preview_order again.",
                )

            # Gate 6b: extra-confirmation gate for orders above confirm_threshold or profile budget.
            if conf["requires_extra_confirm"]:
                ack_ok = (
                    acknowledged_total is not None
                    and not isinstance(acknowledged_total, bool)
                    and int(acknowledged_total) == int(money["total"])
                )
                if not ack_ok:
                    self.log_guardrail_event(
                        user_row["id"],
                        "place_order",
                        "CONFIRM_ABOVE_THRESHOLD",
                        restaurant_id=rest_id,
                        detail={
                            "total": int(money["total"]),
                            "threshold": int(cfg["confirm_threshold"]),
                            "profile_budget": profile.budget,
                            "acknowledged_total": acknowledged_total,
                        },
                    )
                    raise TwiggyError(
                        "CONFIRM_ABOVE_THRESHOLD",
                        f"Total is ₹{money['total']:,}. Explicit confirmation with acknowledged_total={money['total']} is required to place this order.",
                        {
                            "total": int(money["total"]),
                            "threshold": int(cfg["confirm_threshold"]),
                            "profile_budget": profile.budget,
                        },
                    )

            # Gate 7: atomically consume confirmation, insert order + items + PLACED event, convert cart.
            eta_minutes = max_prep + catalog.travel_minutes(rest, lat, lng)
            expected_delivery_at = _iso_after_minutes(eta_minutes, now_dt)
            order_id = new_uuid()

            conn.execute("UPDATE confirmations SET consumed_at = ? WHERE id = ?", (now_iso, confirmation_id))
            conn.execute(
                """
                INSERT INTO orders (
                    id, user_id, restaurant_id, cart_id, confirmation_id, status,
                    subtotal, delivery_fee, tax, total, currency,
                    address_line, lat, lng, eta_minutes,
                    placed_at, expected_delivery_at, cancelled_at, cancellation_reason
                ) VALUES (?, ?, ?, ?, ?, 'PLACED', ?, ?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, NULL, NULL)
                """,
                (
                    order_id, user_row["id"], rest_id, cart_row["id"], confirmation_id,
                    money["subtotal"], money["delivery_fee"], money["tax"], money["total"],
                    address_line, float(lat), float(lng), int(eta_minutes),
                    now_iso, expected_delivery_at,
                ),
            )
            for ln in line_rows:
                unit = int(ln["price"])
                qty = int(ln["qty"])
                conn.execute(
                    """
                    INSERT INTO order_items (
                        id, order_id, dish_id, name_snapshot, unit_price, qty, line_total,
                        veg_type_snapshot, allergens_snapshot
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_uuid(), order_id, ln["dish_id"], ln["name"], unit, qty, unit * qty,
                        ln["veg_type"], ln["allergens"],
                    ),
                )
            conn.execute(
                """
                INSERT INTO order_status_events (order_id, status, actor, note, created_at)
                VALUES (?, 'PLACED', 'user', ?, ?)
                """,
                (order_id, "Order placed after confirmation", now_iso),
            )
            conn.execute(
                "UPDATE carts SET status = 'converted', updated_at = ? WHERE id = ?",
                (now_iso, cart_row["id"]),
            )

        self._notify_order(order_id)
        order_row = self.db.query_one("SELECT * FROM orders WHERE id = ?", (order_id,))
        return {
            "order": self._order_dict(order_row),
            "timeline": self._timeline(order_id),
        }

    # ------------------------------------------------------------ track/cancel
    def track_order(self, user_row: dict[str, Any], order_id: str | None = None) -> dict[str, Any]:
        if order_id:
            row = self.db.query_one(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user_row["id"]),
            )
            if not row:
                raise TwiggyError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.", {"order_id": order_id})
        else:
            row = self.db.query_one(
                """
                SELECT * FROM orders
                WHERE user_id = ? AND status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY')
                ORDER BY placed_at DESC LIMIT 1
                """,
                (user_row["id"],),
            )
            if not row:
                row = self.db.query_one(
                    "SELECT * FROM orders WHERE user_id = ? ORDER BY placed_at DESC LIMIT 1",
                    (user_row["id"],),
                )
            if not row:
                raise TwiggyError("ORDER_NOT_FOUND", "You have no orders to track yet.")

        return {
            "order_id": row["id"],
            "status": row["status"],
            "eta_minutes": None if row["status"] in ("DELIVERED", "CANCELLED") else int(row["eta_minutes"]),
            "expected_delivery_at": row["expected_delivery_at"],
            "timeline": self._timeline(row["id"]),
        }

    def cancel_order(self, user_row: dict[str, Any], order_id: str, reason: str | None = None) -> dict[str, Any]:
        if not order_id:
            raise TwiggyError("INVALID_ARGUMENT", "order_id is required.")

        clean_reason = (str(reason).strip()[:200] if reason else None) or "Cancelled by user"

        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM orders WHERE id = ? AND user_id = ?",
                (order_id, user_row["id"]),
            ).fetchone()
            if not row:
                raise TwiggyError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.", {"order_id": order_id})

            # Idempotent on already cancelled orders.
            if row["status"] == "CANCELLED":
                order_obj = self._order_dict(row)
                return {
                    "order": order_obj,
                    "refund_note": "Order was already cancelled. No additional charge.",
                }

            if row["status"] not in CANCELLABLE_STATUSES:
                raise TwiggyError(
                    "CANCEL_NOT_ALLOWED",
                    f"Order cannot be cancelled once it is {row['status']}.",
                    {"order_id": order_id, "status": row["status"]},
                )

            now = utc_now_iso()
            conn.execute(
                "UPDATE orders SET status = 'CANCELLED', cancelled_at = ?, cancellation_reason = ? WHERE id = ?",
                (now, clean_reason, order_id),
            )
            conn.execute(
                "INSERT INTO order_status_events (order_id, status, actor, note, created_at) VALUES (?, 'CANCELLED', 'user', ?, ?)",
                (order_id, clean_reason, now),
            )

        self._notify_order(order_id)
        updated = self.db.query_one("SELECT * FROM orders WHERE id = ?", (order_id,))
        return {
            "order": self._order_dict(updated),
            "refund_note": f"Full refund of ₹{updated['total']} initiated to your original payment method.",
        }

    def list_orders(self, user_row: dict[str, Any], limit: int = 20) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            "SELECT * FROM orders WHERE user_id = ? ORDER BY placed_at DESC LIMIT ?",
            (user_row["id"], min(max(1, int(limit)), 50)),
        )
        out = []
        for r in rows:
            o = self._order_dict(r)
            o["timeline"] = self._timeline(r["id"])
            out.append(o)
        return out

    def advance_order(self, order_id: str, user_id: str | None = None, actor: str = "system") -> dict[str, Any]:
        """Advance an active order one step along PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED."""
        notes = {
            "ACCEPTED": "Restaurant accepted your order",
            "PREPARING": "Kitchen started preparing your dishes",
            "OUT_FOR_DELIVERY": "Delivery partner picked up your order",
            "DELIVERED": "Order delivered at your drop point",
        }
        with self.db.transaction() as conn:
            if user_id:
                row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user_id)).fetchone()
            else:
                row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not row:
                raise TwiggyError("ORDER_NOT_FOUND", f"Order '{order_id}' not found.")

            cur = row["status"]
            if cur in ("DELIVERED", "CANCELLED"):
                return {
                    "order": self._order_dict(row),
                    "timeline": self._timeline(order_id),
                }

            idx = ORDER_FLOW.index(cur)
            nxt = ORDER_FLOW[idx + 1]
            now = utc_now_iso()
            conn.execute("UPDATE orders SET status = ? WHERE id = ?", (nxt, order_id))
            conn.execute(
                "INSERT INTO order_status_events (order_id, status, actor, note, created_at) VALUES (?, ?, ?, ?, ?)",
                (order_id, nxt, actor, notes.get(nxt, f"Moved to {nxt}"), now),
            )

        self._notify_order(order_id)
        updated = self.db.query_one("SELECT * FROM orders WHERE id = ?", (order_id,))
        return {
            "order": self._order_dict(updated),
            "timeline": self._timeline(order_id),
        }

    # ------------------------------------------------- SSE order subscriptions
    def subscribe_order(self, order_id: str) -> threading.Event:
        ev = threading.Event()
        with self._order_subscribers_lock:
            self._order_subscribers.setdefault(order_id, []).append(ev)
        return ev

    def unsubscribe_order(self, order_id: str, ev: threading.Event) -> None:
        with self._order_subscribers_lock:
            subs = self._order_subscribers.get(order_id, [])
            if ev in subs:
                subs.remove(ev)
            if not subs and order_id in self._order_subscribers:
                del self._order_subscribers[order_id]

    def _notify_order(self, order_id: str) -> None:
        with self._order_subscribers_lock:
            for ev in list(self._order_subscribers.get(order_id, [])):
                ev.set()

    def start_simulator(self, interval_seconds: float) -> None:
        if interval_seconds <= 0 or self._sim_thread is not None:
            return

        def _loop() -> None:
            while not self._sim_stop.wait(interval_seconds):
                try:
                    active = self.db.query_all(
                        "SELECT id, status, placed_at FROM orders WHERE status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY')"
                    )
                    for row in active:
                        last_ev = self.db.query_one(
                            "SELECT created_at FROM order_status_events WHERE order_id = ? ORDER BY id DESC LIMIT 1",
                            (row["id"],),
                        )
                        last_dt = _parse_iso(last_ev["created_at"]) if last_ev else _parse_iso(row["placed_at"])
                        if last_dt and (datetime.now(timezone.utc) - last_dt).total_seconds() >= interval_seconds:
                            self.advance_order(row["id"], actor="restaurant" if row["status"] in ("PLACED", "ACCEPTED") else "system")
                except Exception:
                    pass

        self._sim_thread = threading.Thread(target=_loop, daemon=True, name="twiggy-order-simulator")
        self._sim_thread.start()

    def stop_simulator(self) -> None:
        self._sim_stop.set()

    # ---------------------------------------------- G2 preferences & suggestions
    def get_preferences(self, user_row: dict[str, Any]) -> dict[str, Any]:
        """Derive 'your usual' from past completed/placed orders (never from cancelled)."""
        top_rest = self.db.query_one(
            """
            SELECT o.restaurant_id, r.name, r.cuisine, COUNT(*) AS orders_count
            FROM orders o
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.user_id = ? AND o.status <> 'CANCELLED'
            GROUP BY o.restaurant_id, r.name, r.cuisine
            ORDER BY orders_count DESC, MAX(o.placed_at) DESC
            LIMIT 1
            """,
            (user_row["id"],),
        )
        top_dishes = self.db.query_all(
            """
            SELECT oi.dish_id, oi.name_snapshot AS name, o.restaurant_id, r.name AS restaurant_name,
                   SUM(oi.qty) AS total_qty, MAX(o.placed_at) AS last_ordered_at
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            JOIN restaurants r ON r.id = o.restaurant_id
            WHERE o.user_id = ? AND o.status <> 'CANCELLED'
            GROUP BY oi.dish_id, oi.name_snapshot, o.restaurant_id, r.name
            ORDER BY total_qty DESC, last_ordered_at DESC
            LIMIT 5
            """,
            (user_row["id"],),
        )
        return {
            "usual_restaurant": dict(top_rest) if top_rest else None,
            "usual_dishes": [dict(d) for d in top_dishes],
        }

    def get_suggestions(self, user_row: dict[str, Any]) -> dict[str, Any]:
        """Bonus: time-of-day safe suggestions respecting user diet/allergens/budget."""
        hour = datetime.now().hour
        if 5 <= hour < 11:
            slot, cuisines, label = "breakfast", ["South Indian", "Healthy"], "Morning South Indian & light bites"
        elif 11 <= hour < 16:
            slot, cuisines, label = "lunch", ["Biryani", "North Indian", "South Indian"], "Filling lunch picks under budget"
        elif 16 <= hour < 19:
            slot, cuisines, label = "snack", ["Street Food", "Healthy", "Desserts"], "Evening snacks & quick chai-time bites"
        elif 19 <= hour < 23:
            slot, cuisines, label = "dinner", ["North Indian", "Biryani", "South Indian"], "Dinner favourites in your city"
        else:
            slot, cuisines, label = "late_night", ["Biryani", "Street Food", "South Indian"], "Late-night cravings still open"

        profile = self.get_profile(user_row)
        picks: list[dict[str, Any]] = []
        for cuisine in cuisines:
            res = self.search_restaurants(
                user_row,
                cuisine=cuisine,
                max_total=profile.budget,
                limit=2,
            )
            for r in res["results"]:
                if r["matching_dishes"]:
                    d = r["matching_dishes"][0]
                    picks.append({
                        "restaurant_id": r["restaurant_id"],
                        "restaurant_name": r["name"],
                        "cuisine": r["cuisine"],
                        "dish_id": d["dish_id"],
                        "dish_name": d["name"],
                        "price": d["price"],
                        "total_estimate": d["total_estimate"],
                        "eta_minutes": d["eta_minutes"],
                    })
                if len(picks) >= 4:
                    break
            if len(picks) >= 4:
                break

        return {"slot": slot, "headline": label, "suggestions": picks}

    # ------------------------------------------------------ Bonus: group orders
    def create_group_order(self, user_row: dict[str, Any], title: str = "Group Order") -> dict[str, Any]:
        code = secrets.token_hex(3).upper()
        gid = new_uuid()
        now = utc_now_iso()
        clean_title = (str(title).strip()[:60] or "Group Order")
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO group_orders (id, share_code, host_user_id, restaurant_id, city, title, status, created_at)
                VALUES (?, ?, ?, NULL, ?, ?, 'open', ?)
                """,
                (gid, code, user_row["id"], user_row["city"], clean_title, now),
            )
        return self.get_group_order(code)

    def get_group_order(self, share_code: str) -> dict[str, Any]:
        code = share_code.strip().upper()
        go = self.db.query_one("SELECT * FROM group_orders WHERE share_code = ?", (code,))
        if not go:
            raise TwiggyError("ORDER_NOT_FOUND", f"Group order '{code}' not found.")
        items = self.db.query_all(
            """
            SELECT gi.id, gi.participant, gi.dish_id, gi.qty, gi.added_at,
                   d.name, d.price, d.veg_type, d.allergens, d.restaurant_id,
                   r.name AS restaurant_name
            FROM group_order_items gi
            JOIN dishes d ON d.id = gi.dish_id
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE gi.group_order_id = ?
            ORDER BY gi.added_at ASC
            """,
            (go["id"],),
        )
        subtotal = sum(int(i["price"]) * int(i["qty"]) for i in items)
        cfg = self.db.load_config()
        money = totals(subtotal, cfg) if items else {"subtotal": 0, "delivery_fee": 0, "tax": 0, "total": 0}
        return {
            "id": go["id"],
            "share_code": go["share_code"],
            "title": go["title"],
            "city": go["city"],
            "restaurant_id": go["restaurant_id"],
            "status": go["status"],
            "items": [
                {
                    "id": i["id"],
                    "participant": i["participant"],
                    "dish_id": i["dish_id"],
                    "name": i["name"],
                    "restaurant_id": i["restaurant_id"],
                    "restaurant_name": i["restaurant_name"],
                    "qty": int(i["qty"]),
                    "unit_price": int(i["price"]),
                    "line_total": int(i["price"]) * int(i["qty"]),
                    "veg_type": i["veg_type"],
                    "allergens": json.loads(i["allergens"] or "[]"),
                }
                for i in items
            ],
            **money,
        }

    def add_group_order_item(self, share_code: str, participant: str, dish_id: str, qty: int = 1) -> dict[str, Any]:
        code = share_code.strip().upper()
        go = self.db.query_one("SELECT * FROM group_orders WHERE share_code = ?", (code,))
        if not go:
            raise TwiggyError("ORDER_NOT_FOUND", f"Group order '{code}' not found.")
        if go["status"] != "open":
            raise TwiggyError("INVALID_ARGUMENT", "This group order is already merged or closed.")
        clean_name = str(participant or "Friend").strip()[:40] or "Friend"
        if not isinstance(qty, int) or qty < 1 or qty > 20:
            raise TwiggyError("INVALID_ARGUMENT", "qty must be between 1 and 20.")

        dish_row = self.db.query_one("SELECT * FROM dishes WHERE id = ?", (dish_id,))
        if not dish_row:
            raise TwiggyError("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")
        rest_row = self.db.query_one("SELECT * FROM restaurants WHERE id = ?", (dish_row["restaurant_id"],))
        if not rest_row["is_open"]:
            raise TwiggyError("RESTAURANT_CLOSED", f"{rest_row['name']} is currently closed.")

        # Enforce the HOST user's safety guardrails so no friend can smuggle an allergen into the host's cart.
        host_row = self.db.query_one("SELECT * FROM users WHERE id = ?", (go["host_user_id"],))
        host_profile = self.get_profile(host_row)
        dec = check_dish(host_profile, _dish_dict(dish_row), _restaurant_dict(rest_row))
        if not dec.allowed:
            raise TwiggyError(
                dec.code,
                f"Blocked by host safety rules: {dish_row['name']} violates {', '.join(dec.reasons)}.",
                dec.detail,
            )

        if go["restaurant_id"] and go["restaurant_id"] != rest_row["id"]:
            raise TwiggyError(
                "CART_RESTAURANT_CONFLICT",
                f"Group order is locked to restaurant {go['restaurant_id']}.",
            )

        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO group_order_items (id, group_order_id, participant, dish_id, qty, added_at) VALUES (?, ?, ?, ?, ?, ?)",
                (new_uuid(), go["id"], clean_name, dish_id, qty, utc_now_iso()),
            )
            if not go["restaurant_id"]:
                conn.execute("UPDATE group_orders SET restaurant_id = ? WHERE id = ?", (rest_row["id"], go["id"]))
        return self.get_group_order(code)

    def merge_group_order(self, user_row: dict[str, Any], share_code: str) -> dict[str, Any]:
        code = share_code.strip().upper()
        go = self.db.query_one("SELECT * FROM group_orders WHERE share_code = ?", (code,))
        if not go or go["host_user_id"] != user_row["id"]:
            raise TwiggyError("ORDER_NOT_FOUND", f"Group order '{code}' not found for your account.")
        items = self.db.query_all("SELECT dish_id, qty FROM group_order_items WHERE group_order_id = ?", (go["id"],))
        if not items:
            raise TwiggyError("CART_EMPTY", "Group order has no items to merge.")
        for it in items:
            self.add_to_cart(user_row, it["dish_id"], int(it["qty"]))
        self.db.execute("UPDATE group_orders SET status = 'merged' WHERE id = ?", (go["id"],))
        return self.view_cart(user_row)

    # ------------------------------------------------------------ observability
    def list_guardrail_events(self, user_row: dict[str, Any], limit: int = 25) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT id, tool, rule, dish_id, restaurant_id, detail, created_at
            FROM guardrail_events
            WHERE user_id = ?
            ORDER BY id DESC LIMIT ?
            """,
            (user_row["id"], min(max(1, int(limit)), 100)),
        )
        return [
            {
                "id": r["id"],
                "tool": r["tool"],
                "rule": r["rule"],
                "dish_id": r["dish_id"],
                "restaurant_id": r["restaurant_id"],
                "detail": json.loads(r["detail"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def list_tool_calls(self, user_row: dict[str, Any], limit: int = 30) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT id, tool, args, ok, error_code, latency_ms, order_id, created_at
            FROM tool_call_log
            WHERE user_id = ?
            ORDER BY id DESC LIMIT ?
            """,
            (user_row["id"], min(max(1, int(limit)), 100)),
        )
        return [
            {
                "id": r["id"],
                "tool": r["tool"],
                "args": json.loads(r["args"] or "{}"),
                "ok": bool(r["ok"]),
                "error_code": r["error_code"],
                "latency_ms": int(r["latency_ms"]),
                "order_id": r["order_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def chat_history(self, user_row: dict[str, Any], limit: int = 60) -> list[dict[str, Any]]:
        rows = self.db.query_all(
            """
            SELECT role, content, meta, created_at
            FROM chat_messages
            WHERE user_id = ?
            ORDER BY id ASC LIMIT ?
            """,
            (user_row["id"], min(max(1, int(limit)), 200)),
        )
        return [
            {
                "role": r["role"],
                "content": r["content"],
                "meta": json.loads(r["meta"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def save_chat_message(self, user_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> None:
        self.db.execute(
            "INSERT INTO chat_messages (user_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, role, content, json.dumps(meta or {}), utc_now_iso()),
        )
