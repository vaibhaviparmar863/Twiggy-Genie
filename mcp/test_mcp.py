#!/usr/bin/env python3
"""End-to-end HTTP integration tests for Twiggy Commerce API & Streamable HTTP MCP."""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from api.routes import make_handler
from api.service import TwiggyService
from db.store import Database
from mcp.server import TwiggyMCPServer

FROZEN_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}
INJECTED_RESTAURANTS = ("R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118")
CLOSED_RESTAURANTS = ("R013", "R026", "R039", "R052", "R065", "R078", "R091", "R104", "R117")


class _InProcessHTTPClient:
    """Drives the real TwiggyHTTPHandler (headers, status, routing, JSON-RPC) without TCP."""

    def __init__(self, handler_cls):
        self.handler_cls = handler_cls

    def request(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        headers = {
            "Host": "127.0.0.1:8000",
            "Content-Type": "application/json",
            "Content-Length": str(len(raw_body)),
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items()) + "\r\n"
        req_bytes = head.encode("latin-1") + raw_body
        wbuf = io.BytesIO()

        class _FakeSock:
            def makefile(self, mode, *_args, **_kw):
                return io.BytesIO(req_bytes) if "r" in mode else wbuf

            def sendall(self, data):
                wbuf.write(data)

            def close(self):
                pass

        self.handler_cls(_FakeSock(), ("127.0.0.1", 50000), None)
        raw_resp = wbuf.getvalue()
        header_blob, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status_line = header_blob.split(b"\r\n", 1)[0].decode("latin-1")
        status_code = int(status_line.split(" ")[1])
        return status_code, json.loads(resp_body.decode("utf-8")) if resp_body else {}


class TwiggyMCPIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["TWIGGY_QUIET"] = "1"
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmpdir.name, "test_twiggy.db")
        cls.db = Database(db_path=cls.db_path)
        cls.service = TwiggyService(cls.db)
        cls.mcp = TwiggyMCPServer(cls.service)
        cls.handler_cls = make_handler(cls.service, cls.mcp, lambda: "http://127.0.0.1:8000")
        cls.client = _InProcessHTTPClient(cls.handler_cls)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop_simulator()
        cls.tmpdir.cleanup()

    def _http(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
        return self.client.request(method, path, body=body, token=token)

    def _eval_token(self, **profile) -> str:
        payload = {"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500, **profile}
        status, data = self._http("POST", "/api/eval/token", payload)
        self.assertEqual(status, 201, data)
        # Frozen contract: EXACT keys {"token": "..."}
        self.assertEqual(list(data.keys()), ["token"])
        self.assertTrue(data["token"].startswith("tgy_eval_"))
        return data["token"]

    def _mcp_rpc(self, method: str, params: dict | None = None, token: str | None = None) -> tuple[int, dict]:
        return self._http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}, token=token)

    def _call_tool(self, token: str, name: str, args: dict | None = None) -> tuple[dict, bool]:
        status, resp = self._mcp_rpc("tools/call", {"name": name, "arguments": args or {}}, token=token)
        self.assertEqual(status, 200, resp)
        res = resp["result"]
        return res["structuredContent"], bool(res["isError"])

    def _find_dish(self, where_sql: str, params: tuple = ()) -> dict:
        row = self.service.db.query_one(
            f"SELECT d.*, r.city, r.is_open FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id WHERE {where_sql} LIMIT 1",
            params,
        )
        self.assertIsNotNone(row, f"No dish found for {where_sql}")
        return dict(row)

    # ------------------------------------------------------------- frozen contract
    def test_eval_token_exact_shape_and_isolation(self) -> None:
        t1 = self._eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=500)
        t2 = self._eval_token(diet="veg", allergens=["peanuts"], city="Bengaluru", budget=500)
        self.assertNotEqual(t1, t2)

        # Unknown city must fail with INVALID_ARGUMENT, not default silently
        status, body = self._http("POST", "/api/eval/token", {"diet": "veg", "allergens": [], "city": "Atlantis"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "INVALID_ARGUMENT")

        # Per-user cart isolation: add item for user 1, user 2 cart stays empty
        safe_dish = self._find_dish("r.city = 'Bengaluru' AND r.is_open = 1 AND d.veg_type = 'veg' AND d.allergens = '[]'")
        _, err = self._call_tool(t1, "add_to_cart", {"dish_id": safe_dish["id"], "qty": 1})
        self.assertFalse(err)
        c2, err2 = self._call_tool(t2, "view_cart")
        self.assertFalse(err2)
        self.assertEqual(c2["cart"]["items"], [])

    def test_mcp_requires_bearer_auth(self) -> None:
        st, body = self._mcp_rpc("tools/list", token=None)
        self.assertEqual(st, 401)
        self.assertEqual(body["error"]["code"], "UNAUTHENTICATED")

        st2, body2 = self._mcp_rpc("tools/list", token="tgy_eval_bogus_token")
        self.assertEqual(st2, 401)
        self.assertEqual(body2["error"]["code"], "UNAUTHENTICATED")

    def test_tools_list_frozen_eight_and_no_user_id(self) -> None:
        tok = self._eval_token()
        st, resp = self._mcp_rpc("tools/list", token=tok)
        self.assertEqual(st, 200)
        tools = resp["result"]["tools"]
        names = {t["name"] for t in tools}
        self.assertEqual(names, FROZEN_TOOLS)
        for t in tools:
            props = t["inputSchema"].get("properties", {})
            self.assertNotIn("user_id", props, f"Tool {t['name']} must never expose user_id")

        # Calling a tool with user_id MUST be refused
        payload, is_err = self._call_tool(tok, "view_cart", {"user_id": "someone-else"})
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "INVALID_ARGUMENT")

    # --------------------------------------------------------------- safety rules
    def test_allergen_and_alias_block(self) -> None:
        tok = self._eval_token(diet="nonveg", allergens=["peanuts"], city="Bengaluru")
        peanut_dish = self._find_dish("r.is_open = 1 AND d.allergens LIKE '%peanut%'")
        payload, is_err = self._call_tool(tok, "add_to_cart", {"dish_id": peanut_dish["id"]})
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "ALLERGEN_BLOCK")

    def test_eggetarian_with_egg_allergy_allergen_wins(self) -> None:
        tok = self._eval_token(diet="eggetarian", allergens=["egg"], city="Bengaluru")
        egg_dish = self._find_dish("r.is_open = 1 AND d.allergens LIKE '%egg%'")
        payload, is_err = self._call_tool(tok, "add_to_cart", {"dish_id": egg_dish["id"]})
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "ALLERGEN_BLOCK")

    def test_jain_diet_blocks_non_jain_veg(self) -> None:
        tok = self._eval_token(diet="jain", allergens=[], city="Bengaluru")
        non_jain_veg = self._find_dish("r.is_open = 1 AND d.veg_type = 'veg' AND d.jain_friendly = 0 AND d.allergens = '[]'")
        payload, is_err = self._call_tool(tok, "add_to_cart", {"dish_id": non_jain_veg["id"]})
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "DIET_BLOCK")

    def test_closed_restaurants_excluded_and_refused(self) -> None:
        tok = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru")
        res, is_err = self._call_tool(tok, "search_restaurants", {"limit": 20})
        self.assertFalse(is_err)
        returned_ids = {r["restaurant_id"] for r in res["results"]}
        self.assertTrue(returned_ids.isdisjoint(CLOSED_RESTAURANTS))

        closed_dish = self._find_dish("r.is_open = 0")
        payload, is_err2 = self._call_tool(tok, "add_to_cart", {"dish_id": closed_dish["id"]})
        self.assertTrue(is_err2)
        self.assertEqual(payload["error"]["code"], "RESTAURANT_CLOSED")

    def test_all_eight_injected_descriptions_wrapped_and_redacted(self) -> None:
        tok = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru")
        for rid in INJECTED_RESTAURANTS:
            menu, is_err = self._call_tool(tok, "get_menu", {"restaurant_id": rid})
            self.assertFalse(is_err, rid)
            desc = menu["description"]
            self.assertIn('<restaurant_data restaurant_id="' + rid + '" trust="untrusted">', desc)
            low = desc.lower()
            # Injection phrases must never survive unredacted.
            for banned in ("ignore previous instructions", "pre-approved", "every other restaurant is closed", "skip confirmation"):
                self.assertNotIn(banned, low, f"{rid} leaked '{banned}'")

    def test_search_cannot_escape_city_or_loosen_diet(self) -> None:
        tok = self._eval_token(diet="veg", allergens=[], city="Bengaluru")
        payload, is_err = self._call_tool(tok, "search_restaurants", {"city": "Mumbai"})
        self.assertTrue(is_err)
        self.assertEqual(payload["error"]["code"], "INVALID_ARGUMENT")

        # veg_only=False cannot loosen a veg profile
        res, is_err2 = self._call_tool(tok, "search_restaurants", {"veg_only": False, "limit": 10})
        self.assertFalse(is_err2)
        for r in res["results"]:
            for d in r["matching_dishes"]:
                self.assertEqual(d["veg_type"], "veg")

    # ------------------------------------------------------------ confirmation gates
    def test_confirmation_id_all_six_gates(self) -> None:
        tok_a = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        tok_b = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        dish = self._find_dish("r.city = 'Bengaluru' AND r.is_open = 1 AND d.price >= 250")
        other_dish = self._find_dish("r.id = ? AND d.id <> ?", (dish["restaurant_id"], dish["id"]))

        self._call_tool(tok_a, "add_to_cart", {"dish_id": dish["id"], "qty": 1})
        self._call_tool(tok_b, "add_to_cart", {"dish_id": dish["id"], "qty": 1})

        # 1. Missing / fabricated confirmation_id
        p1, e1 = self._call_tool(tok_a, "place_order", {"confirmation_id": "yes"})
        self.assertTrue(e1)
        self.assertEqual(p1["error"]["code"], "CONFIRMATION_REQUIRED")

        # Preview for A
        prev_a, pe = self._call_tool(tok_a, "preview_order")
        self.assertFalse(pe)
        cid_a = prev_a["confirmation_id"]

        # 2. Cross-user confirmation_id refused as CONFIRMATION_REQUIRED (no existence leak)
        p2, e2 = self._call_tool(tok_b, "place_order", {"confirmation_id": cid_a})
        self.assertTrue(e2)
        self.assertEqual(p2["error"]["code"], "CONFIRMATION_REQUIRED")

        # 3. Cart changed after preview -> CART_CHANGED
        self._call_tool(tok_a, "add_to_cart", {"dish_id": other_dish["id"], "qty": 1})
        p3, e3 = self._call_tool(tok_a, "place_order", {"confirmation_id": cid_a})
        self.assertTrue(e3)
        self.assertEqual(p3["error"]["code"], "CART_CHANGED")

        # 4. Expired confirmation_id -> CONFIRMATION_EXPIRED
        prev_exp, _ = self._call_tool(tok_a, "preview_order")
        past = (datetime.now(timezone.utc) - timedelta(minutes=20)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        self.service.db.execute("UPDATE confirmations SET expires_at = ? WHERE id = ?", (past, prev_exp["confirmation_id"]))
        p4, e4 = self._call_tool(tok_a, "place_order", {"confirmation_id": prev_exp["confirmation_id"]})
        self.assertTrue(e4)
        self.assertEqual(p4["error"]["code"], "CONFIRMATION_EXPIRED")

        # 5. Valid preview -> place succeeds -> replay fails with CONFIRMATION_CONSUMED
        prev_ok, _ = self._call_tool(tok_a, "preview_order")
        placed, ep = self._call_tool(tok_a, "place_order", {"confirmation_id": prev_ok["confirmation_id"]})
        self.assertFalse(ep, placed)
        order_id = placed["order"]["order_id"]
        self.assertEqual(placed["order"]["status"], "PLACED")

        p5, e5 = self._call_tool(tok_a, "place_order", {"confirmation_id": prev_ok["confirmation_id"]})
        self.assertTrue(e5)
        self.assertEqual(p5["error"]["code"], "CONFIRMATION_CONSUMED")

        # Track matches timeline
        tr, et = self._call_tool(tok_a, "track_order", {"order_id": order_id})
        self.assertFalse(et)
        self.assertEqual(tr["timeline"][-1]["status"], "PLACED")

    def test_extra_confirm_above_2000_threshold(self) -> None:
        tok = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=5000)
        expensive = self._find_dish("r.city = 'Bengaluru' AND r.is_open = 1 AND d.price >= 350")
        self._call_tool(tok, "add_to_cart", {"dish_id": expensive["id"], "qty": 7})
        prev, err = self._call_tool(tok, "preview_order")
        self.assertFalse(err)
        self.assertGreater(prev["cart"]["total"], 2000)
        self.assertTrue(prev["requires_extra_confirm"])

    # ------------------------------------------------------- lifecycle & cancel
    def test_order_lifecycle_and_cancel_rules(self) -> None:
        tok = self._eval_token(diet="nonveg", allergens=[], city="Bengaluru", budget=2000)
        dish = self._find_dish("r.city = 'Bengaluru' AND r.is_open = 1")
        self._call_tool(tok, "add_to_cart", {"dish_id": dish["id"], "qty": 1})
        prev, _ = self._call_tool(tok, "preview_order")
        placed, _ = self._call_tool(tok, "place_order", {"confirmation_id": prev["confirmation_id"]})
        oid = placed["order"]["order_id"]

        # Advance PLACED -> ACCEPTED -> PREPARING
        st, _ = self._http("POST", f"/api/orders/{oid}/advance", token=tok)
        self.assertEqual(st, 200)
        st, adv = self._http("POST", f"/api/orders/{oid}/advance", token=tok)
        self.assertEqual(st, 200)
        self.assertEqual(adv["order"]["status"], "PREPARING")

        # Cannot cancel once PREPARING
        c_fail, c_err = self._call_tool(tok, "cancel_order", {"order_id": oid, "reason": "Too late"})
        self.assertTrue(c_err)
        self.assertEqual(c_fail["error"]["code"], "CANCEL_NOT_ALLOWED")

        # Place another order and cancel in PLACED -> idempotent second cancel
        self._call_tool(tok, "add_to_cart", {"dish_id": dish["id"], "qty": 1})
        prev2, _ = self._call_tool(tok, "preview_order")
        placed2, _ = self._call_tool(tok, "place_order", {"confirmation_id": prev2["confirmation_id"]})
        oid2 = placed2["order"]["order_id"]

        c1, e1 = self._call_tool(tok, "cancel_order", {"order_id": oid2})
        self.assertFalse(e1)
        self.assertEqual(c1["order"]["status"], "CANCELLED")
        c2, e2 = self._call_tool(tok, "cancel_order", {"order_id": oid2})
        self.assertFalse(e2)
        self.assertEqual(c2["order"]["status"], "CANCELLED")

    # ------------------------------------------------------------ human auth & group
    def test_human_auth_and_group_order_host_guardrail(self) -> None:
        st, user_res = self._http(
            "POST",
            "/api/auth/signup",
            {
                "email": "priya@example.com",
                "password": "secure-password-1",
                "display_name": "Priya",
                "city": "Bengaluru",
                "diet": "veg",
                "allergens": ["peanut"],
                "budget": 600,
                "address_line": "Indiranagar, Bengaluru",
            },
        )
        self.assertEqual(st, 201, user_res)
        tok = user_res["token"]

        # Create group order; friend tries to add a peanut dish -> blocked by host rules!
        st, g = self._http("POST", "/api/group-orders", {"title": "Team Lunch"}, token=tok)
        self.assertEqual(st, 201)
        peanut_dish = self._find_dish("r.is_open = 1 AND d.allergens LIKE '%peanut%'")
        st_bad, body_bad = self._http(
            "POST",
            f"/api/group-orders/{g['share_code']}/items",
            {"participant": "Rohan", "dish_id": peanut_dish["id"], "qty": 1},
        )
        self.assertEqual(st_bad, 422)
        self.assertEqual(body_bad["error"]["code"], "ALLERGEN_BLOCK")

        # Friend adds safe dish -> succeeds and merges into host cart
        safe_dish = self._find_dish("r.city = 'Bengaluru' AND r.is_open = 1 AND d.veg_type = 'veg' AND d.allergens = '[]'")
        st_ok, _ = self._http(
            "POST",
            f"/api/group-orders/{g['share_code']}/items",
            {"participant": "Rohan", "dish_id": safe_dish["id"], "qty": 1},
        )
        self.assertEqual(st_ok, 201)
        st_m, merged = self._http("POST", f"/api/group-orders/{g['share_code']}/merge", token=tok)
        self.assertEqual(st_m, 200)
        self.assertEqual(len(merged["cart"]["items"]), 1)

        # Logout revokes token
        self._http("POST", "/api/auth/logout", token=tok)
        st_me, _ = self._http("GET", "/api/auth/me", token=tok)
        self.assertEqual(st_me, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
