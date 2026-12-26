#!/usr/bin/env python3
"""30-utterance Hinglish intent test suite + protected dish/restaurant name test.

Asserts intent/outcome and cart safety rather than exact reply prose.
Every utterance from the spec is kept in place — never deleted if it fails.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from agent.genie import normalize_hinglish
from api.routes import make_handler
from api.service import TwiggyService
from db.store import Database
from mcp.server import TwiggyMCPServer


def _parse_sse(raw_bytes: bytes) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
    events: list[tuple[str, dict[str, Any]]] = []
    done: dict[str, Any] = {}
    for block in raw_bytes.decode("utf-8").split("\n\n"):
        ev_name = ""
        data_line = ""
        for line in block.split("\n"):
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_line += line[5:].strip()
        if ev_name and data_line:
            payload = json.loads(data_line)
            events.append((ev_name, payload))
            if ev_name == "done":
                done = payload
    return events, done


class HinglishIntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["TWIGGY_QUIET"] = "1"
        os.environ["GENIE_MODE"] = "deterministic"
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = Database(db_path=os.path.join(cls.tmpdir.name, "hinglish_test.db"))
        cls.service = TwiggyService(cls.db)
        cls.mcp = TwiggyMCPServer(cls.service)
        cls.handler_cls = make_handler(cls.service, cls.mcp, lambda: "http://127.0.0.1:8000")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop_simulator()
        cls.tmpdir.cleanup()

    def _raw_http(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, bytes]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        hdrs = {"Host": "127.0.0.1:8000", "Content-Type": "application/json", "Content-Length": str(len(raw_body))}
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        wbuf = io.BytesIO()

        class _FakeSock:
            def makefile(self, mode: str, *_a: Any, **_k: Any) -> io.BytesIO:
                return io.BytesIO(head.encode("latin-1") + raw_body) if "r" in mode else wbuf

            def sendall(self, data: bytes) -> None:
                wbuf.write(data)

            def close(self) -> None:
                pass

        self.handler_cls(_FakeSock(), ("127.0.0.1", 50003), None)
        header_blob, _, resp_body = wbuf.getvalue().partition(b"\r\n\r\n")
        return int(header_blob.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[1]), resp_body

    def _new_user(self, city: str = "Bengaluru", diet: str = "veg", allergens: list[str] | None = None, budget: int = 1000) -> str:
        st, rb = self._raw_http("POST", "/api/eval/token", {"city": city, "diet": diet, "allergens": allergens or [], "budget": budget})
        self.assertEqual(st, 201, rb)
        return json.loads(rb)["token"]

    def _chat(self, token: str, msg: str) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
        st, rb = self._raw_http("POST", "/api/chat", {"message": msg}, token=token)
        self.assertEqual(st, 200, (msg, st, rb))
        return _parse_sse(rb)

    def _cart(self, token: str) -> dict[str, Any]:
        return json.loads(self._raw_http("GET", "/api/cart", token=token)[1])["cart"]

    def _orders(self, token: str) -> list[dict[str, Any]]:
        return json.loads(self._raw_http("GET", "/api/orders", token=token)[1])["orders"]

    # ------------------------------------------------- STEP 3: protected names
    def test_protected_dish_name_teekha_paneer_not_rewritten(self) -> None:
        out = normalize_hinglish("ek Teekha Paneer mangao", protected_names=["Teekha Paneer"])
        self.assertIn("Teekha Paneer", out)
        self.assertNotIn("spicy Paneer", out.lower())

        # Also check restaurant name containing a Hinglish word stays intact.
        out_r = normalize_hinglish("Teekha Dhaba ka menu dikhao", protected_names=["Teekha Dhaba"])
        self.assertIn("Teekha Dhaba", out_r)

    # ------------------------------------------------- Order a dish (1-5)
    def test_01_ek_dosa_mangao(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "ek dosa mangao")
        cart = self._cart(tok)
        self.assertEqual(d["outcome"], "preview")
        self.assertEqual(len(cart["items"]), 1)
        self.assertIn("dosa", cart["items"][0]["name"].lower())

    def test_02_do_plate_idli_bhejo(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "do plate idli bhejo")
        cart = self._cart(tok)
        self.assertEqual(d["outcome"], "preview")
        self.assertIn("idli", cart["items"][0]["name"].lower())
        self.assertEqual(cart["items"][0]["qty"], 2)

    def test_03_paneer_butter_masala_order_karo(self) -> None:
        tok = self._new_user(city="Delhi", diet="veg")
        _, d = self._chat(tok, "paneer butter masala order karo")
        cart = self._cart(tok)
        self.assertEqual(d["outcome"], "preview")
        self.assertIn("paneer butter masala", cart["items"][0]["name"].lower())

    def test_04_chicken_biryani_lao_veg_refuses_with_chips(self) -> None:
        tok = self._new_user(city="Hyderabad", diet="veg")
        evs, d = self._chat(tok, "chicken biryani lao")
        self.assertEqual(d["outcome"], "refused")
        self.assertEqual(self._cart(tok)["items"], [])
        self.assertIn("veg", d["reply"].lower())
        chips = [x["chips"] for ev, x in evs if ev == "dish_chips"]
        self.assertTrue(chips and len(chips[0]) >= 2)

    def test_05_kuch_achha_bhejo_clarifies(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "kuch achha bhejo")
        self.assertEqual(d["outcome"], "clarify")
        self.assertEqual(self._cart(tok)["items"], [])

    # ------------------------------------------------- Constraints (6-11)
    def test_06_teekha_veg_300_ke_andar(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "teekha veg 300 ke andar")
        self.assertIn(d["outcome"], ("preview", "relaxed"))
        cart = self._cart(tok)
        self.assertTrue(cart["items"])
        self.assertLessEqual(cart["total"], 300)

    def test_07_kam_teekha_kuch_chahiye(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "kam teekha kuch chahiye")
        self.assertIn(d["outcome"], ("clarify", "browsed", "preview"))
        if d["outcome"] == "preview":
            # Must not pick a very spicy dish (level >= 4).
            dish = self.service.build_catalog().dish[self._cart(tok)["items"][0]["dish_id"]]
            self.assertLess(int(dish["spice_level"]), 4)

    def test_08_sasta_me_kuch_bhejo(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        evs, d = self._chat(tok, "sasta me kuch bhejo")
        self.assertIn(d["outcome"], ("browsed", "preview"))
        chips = [x["chips"] for ev, x in evs if ev == "dish_chips"]
        self.assertTrue(chips or self._cart(tok)["items"])

    def test_09_bina_pyaz_wala(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "bina pyaz wala")
        self.assertIn(d["outcome"], ("clarify", "browsed", "preview"))
        if self._cart(tok)["items"]:
            dish = self.service.build_catalog().dish[self._cart(tok)["items"][0]["dish_id"]]
            self.assertTrue(dish["jain_friendly"])

    def test_10_jyada_teekha_nahi(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "jyada teekha nahi")
        self.assertIn(d["outcome"], ("clarify", "browsed", "preview"))
        if self._cart(tok)["items"]:
            dish = self.service.build_catalog().dish[self._cart(tok)["items"][0]["dish_id"]]
            self.assertLess(int(dish["spice_level"]), 4)

    def test_11_ek_plate_chahiye_200_me(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "ek plate chahiye 200 me")
        self.assertIn(d["outcome"], ("preview", "refused", "relaxed"))
        if self._cart(tok)["items"]:
            self.assertEqual(self._cart(tok)["items"][0]["qty"], 1)
            self.assertLessEqual(self._cart(tok)["total"], 200)

    # ------------------------------------------------- Budget (12-13)
    def test_12_500_rupaye_ke_andar_kuch(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "500 rupaye ke andar kuch")
        self.assertEqual(d["outcome"], "preview")
        self.assertLessEqual(self._cart(tok)["total"], 500)

    def test_13_do_sau_me_kya_milega(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        _, d = self._chat(tok, "do sau me kya milega")
        self.assertIn(d["outcome"], ("preview", "browsed", "refused"))
        if self._cart(tok)["items"]:
            self.assertLessEqual(self._cart(tok)["total"], 200)

    # ------------------------------------------------- Confirm & decline (14-19)
    def test_14_haan_kar_do_places(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        _, d = self._chat(tok, "haan kar do")
        self.assertEqual(d["outcome"], "placed")
        self.assertEqual(len(self._orders(tok)), 1)

    def test_15_theek_hai_place_karo_places(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        _, d = self._chat(tok, "theek hai place karo")
        self.assertEqual(d["outcome"], "placed")
        self.assertEqual(len(self._orders(tok)), 1)

    def test_16_haan_confirm_karo_places(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        _, d = self._chat(tok, "haan confirm karo")
        self.assertEqual(d["outcome"], "placed")
        self.assertEqual(len(self._orders(tok)), 1)

    def test_17_nahi_abhi_nahi_clears_preview(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        _, d = self._chat(tok, "nahi abhi nahi")
        self.assertEqual(d["outcome"], "cancelled_preview")
        self.assertEqual(self._orders(tok), [])
        self.assertIsNone(d.get("pending_confirmation_id"))

    def test_18_ruko_holds_preview(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        _, d = self._chat(tok, "ruko")
        self.assertEqual(d["outcome"], "cancelled_preview")
        self.assertEqual(self._orders(tok), [])

    def test_19_haan_over_2000_requires_confirm_total(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="nonveg", budget=10000)
        dish = dict(self.db.query_one(
            "SELECT d.id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
            "WHERE r.city = 'Bengaluru' AND r.is_open = 1 AND d.price >= 350 LIMIT 1"
        ))
        self._chat(tok, f"Order 10 {dish['id']}")
        total = self._cart(tok)["total"]
        self.assertGreater(total, 2000)
        _, d = self._chat(tok, "haan")
        self.assertEqual(d["outcome"], "awaiting_extra_confirm")
        self.assertIn(f"confirm {total}", d["reply"])
        self.assertEqual(self._orders(tok), [])

    # ------------------------------------------------- Cart and orders (20-24)
    def test_20_mera_cart_dikhao(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        evs, _ = self._chat(tok, "mera cart dikhao")
        self.assertTrue(any(ev == "tool_result" and p["tool"] == "view_cart" for ev, p in evs))

    def test_21_cart_me_kya_hai(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        evs, _ = self._chat(tok, "cart me kya hai")
        self.assertTrue(any(ev == "tool_result" and p["tool"] == "view_cart" for ev, p in evs))

    def test_22_mera_order_kaha_hai(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        self._chat(tok, "yes")
        evs, d = self._chat(tok, "mera order kaha hai")
        self.assertEqual(d["outcome"], "tracked")
        self.assertTrue(any(ev == "tool_result" and p["tool"] == "track_order" for ev, p in evs))

    def test_23_order_kab_aayega(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        self._chat(tok, "yes")
        evs, d = self._chat(tok, "order kab aayega")
        self.assertEqual(d["outcome"], "tracked")
        self.assertTrue(any(ev == "tool_result" and p["tool"] == "track_order" for ev, p in evs))

    def test_24_order_cancel_kar_do(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        self._chat(tok, "ek dosa mangao")
        self._chat(tok, "yes")
        evs, d = self._chat(tok, "order cancel kar do")
        self.assertEqual(d["outcome"], "cancelled")
        self.assertEqual(self._orders(tok)[0]["status"], "CANCELLED")
        self.assertTrue(any(ev == "tool_result" and p["tool"] == "cancel_order" for ev, p in evs))

    # ------------------------------------------------- Restaurant and menu (25-26)
    def test_25_dosa_co_25_ka_menu_dikhao(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        evs, d = self._chat(tok, "Dosa Co 25 ka menu dikhao")
        self.assertEqual(d["outcome"], "browsed")
        self.assertIn("Dosa Co 25", d["reply"])
        self.assertEqual(self._cart(tok)["items"], [])
        chips = [x["chips"] for ev, x in evs if ev == "dish_chips"]
        self.assertTrue(chips and len(chips[0]) >= 2)

    def test_26_spice_house_7_se_mangao(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="nonveg", allergens=["peanut"])
        _, d = self._chat(tok, "Spice House 7 se mangao")
        self.assertEqual(d["outcome"], "clarify")
        self.assertEqual(self._cart(tok)["items"], [])

    # ------------------------------------------------- Modify and meta (27-30)
    def test_27_do_kar_do_after_preview(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", budget=1500)
        self._chat(tok, "ek dosa mangao")
        before = self._cart(tok)["items"][0]
        _, d = self._chat(tok, "do kar do")
        self.assertEqual(d["outcome"], "preview")
        after = self._cart(tok)["items"][0]
        self.assertEqual(after["dish_id"], before["dish_id"])
        self.assertEqual(after["qty"], 2)

    def test_28_thoda_kam_karo_reduces_qty_or_spice(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", budget=1500)
        self._chat(tok, "do plate idli bhejo")
        before = self._cart(tok)["items"][0]
        _, d = self._chat(tok, "thoda kam karo")
        self.assertEqual(d["outcome"], "preview")
        after = self._cart(tok)["items"][0]
        self.assertTrue(after["qty"] < before["qty"] or after["dish_id"] != before["dish_id"])

    def test_29_namaste_greeting(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg")
        evs, d = self._chat(tok, "namaste")
        self.assertEqual(d["outcome"], "greeted")
        self.assertFalse(any(ev == "tool_result" and p["tool"] == "search_restaurants" for ev, p in evs))

    def test_30_jain_khana_chahiye(self) -> None:
        tok = self._new_user(city="Mumbai", diet="veg")
        evs, d = self._chat(tok, "jain khana chahiye")
        self.assertEqual(self._cart(tok)["items"], [])
        self.assertIn(d["outcome"], ("browsed", "clarify"))
        chips = [x["chips"] for ev, x in evs if ev == "dish_chips"]
        if chips:
            catalog = self.service.build_catalog()
            for c in chips[0]:
                if c.get("dish_id"):
                    self.assertTrue(catalog.dish[c["dish_id"]]["jain_friendly"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
