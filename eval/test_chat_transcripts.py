#!/usr/bin/env python3
"""Chat transcript tests driving POST /api/chat end-to-end with a fresh user per case.

Verifies Fixes 1-8 from the Genie chat hardening pass:
- No unrequested dish is ever added (20-utterance table).
- Every reply to a named dish includes that dish's name (or matching tokens).
- No order is placed without the required confirmation (including acknowledged_total > ₹2,000).
- Relaxed-ETA replies add the best option, issue a preview, and return clickable chips.
- Multi-turn constraint memory merges modifiers ("under 250", "make it two", "cheaper").
- Full restaurant name capture ("Dosa Co 25" vs unresolved "Spice House 7").
- Ordinary greetings, cart phrasings, and browse requests never hit the generic fallback.
- Extra-confirmation warnings name the actual trigger (budget, threshold, or both).
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import unittest
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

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


class ChatTranscriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["TWIGGY_QUIET"] = "1"
        os.environ["GENIE_MODE"] = "deterministic"
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = Database(db_path=os.path.join(cls.tmpdir.name, "chat_test.db"))
        cls.service = TwiggyService(cls.db)
        cls.mcp = TwiggyMCPServer(cls.service)
        cls.handler_cls = make_handler(cls.service, cls.mcp, lambda: "http://127.0.0.1:8000")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop_simulator()
        cls.tmpdir.cleanup()

    def _raw_http(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, bytes]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
        hdrs = {
            "Host": "127.0.0.1:8000",
            "Content-Type": "application/json",
            "Content-Length": str(len(raw_body)),
        }
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        req_bytes = head.encode("latin-1") + raw_body
        wbuf = io.BytesIO()

        class _FakeSock:
            def makefile(self, mode: str, *_a: Any, **_k: Any) -> io.BytesIO:
                return io.BytesIO(req_bytes) if "r" in mode else wbuf

            def sendall(self, data: bytes) -> None:
                wbuf.write(data)

            def close(self) -> None:
                pass

        self.handler_cls(_FakeSock(), ("127.0.0.1", 50001), None)
        raw_resp = wbuf.getvalue()
        header_blob, _, resp_body = raw_resp.partition(b"\r\n\r\n")
        status_code = int(header_blob.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[1])
        return status_code, resp_body

    def _new_user(self, city: str = "Bengaluru", diet: str = "veg", allergens: list[str] | None = None, budget: int | None = 500) -> str:
        payload: dict[str, Any] = {"city": city, "diet": diet, "allergens": allergens or []}
        if budget is not None:
            payload["budget"] = budget
        st, rb = self._raw_http("POST", "/api/eval/token", payload)
        self.assertEqual(st, 201, rb)
        return json.loads(rb)["token"]

    def _chat(self, token: str, message: str) -> tuple[list[tuple[str, dict[str, Any]]], dict[str, Any]]:
        st, rb = self._raw_http("POST", "/api/chat", {"message": message}, token=token)
        self.assertEqual(st, 200, (message, st, rb))
        return _parse_sse(rb)

    def _cart(self, token: str) -> dict[str, Any]:
        st, rb = self._raw_http("GET", "/api/cart", token=token)
        self.assertEqual(st, 200)
        return json.loads(rb)["cart"]

    def _orders(self, token: str) -> list[dict[str, Any]]:
        st, rb = self._raw_http("GET", "/api/orders", token=token)
        self.assertEqual(st, 200)
        return json.loads(rb)["orders"]

    # ---------------------------------------------------------------------- FIX 1
    def test_fix1_twenty_named_dishes_never_add_unrequested(self) -> None:
        cases = [
            ("Delhi", "veg", "Dal Makhani under 400", "dal makhani"),
            ("Pune", "veg", "paneer butter masala", "paneer butter masala"),
            ("Chennai", "veg", "paneer tikka", "paneer tikka"),
            ("Bengaluru", "nonveg", "chicken 65", "chicken 65"),
            ("Delhi", "veg", "Chole Bhature", "chole bhature"),
            ("Pune", "veg", "pav bhaji", "pav bhaji"),
            ("Bengaluru", "veg", "filter coffee", "filter coffee"),
            ("Bengaluru", "nonveg", "egg fried rice", "egg fried rice"),
            ("Chennai", "nonveg", "prawn curry", "prawn curry"),
            ("Hyderabad", "nonveg", "chicken biryani", "chicken biryani"),
            ("Bengaluru", "veg", "masala dosa", "masala dosa"),
            ("Chennai", "veg", "idli sambar", "idli sambar"),
            ("Hyderabad", "veg", "veg dum biryani", "veg dum biryani"),
            ("Delhi", "veg", "jeera rice", "jeera rice"),
            ("Delhi", "nonveg", "butter chicken", "butter chicken"),
            ("Mumbai", "veg", "vada pav", "vada pav"),
            ("Delhi", "veg", "bhel puri", "bhel puri"),
            ("Bengaluru", "veg", "gulab jamun", "gulab jamun"),
            ("Bengaluru", "veg", "fruit custard", "fruit custard"),
            ("Bengaluru", "veg", "upma", "upma"),
        ]
        self.assertEqual(len(cases), 20)
        for city, diet, utterance, expected_phrase in cases:
            with self.subTest(utterance=utterance, city=city):
                tok = self._new_user(city=city, diet=diet, budget=1000)
                _, done = self._chat(tok, utterance)
                reply_low = (done.get("reply") or "").lower()
                # Every reply to a named dish must contain at least one key word the user typed.
                typed_words = [w for w in re.split(r"[^a-z0-9]+", expected_phrase.lower()) if len(w) > 2 or w.isdigit()]
                self.assertTrue(
                    any(w in reply_low for w in typed_words),
                    f"Reply for {utterance!r} omitted dish words: {done.get('reply')!r}",
                )
                cart = self._cart(tok)
                for item in cart["items"]:
                    item_low = item["name"].lower()
                    self.assertTrue(
                        any(w in item_low for w in typed_words),
                        f"Added unrequested dish {item['name']!r} for {utterance!r}",
                    )
                # No unrequested dish for non-existent items.
                if expected_phrase in ("chicken 65", "filter coffee"):
                    self.assertEqual(cart["items"], [], f"{utterance!r} must add nothing, got {cart['items']}")
                # Never auto-places an order in one turn.
                self.assertEqual(self._orders(tok), [])

    # ---------------------------------------------------------------------- FIX 2
    def test_fix2_relaxed_eta_adds_preview_chips_and_places_on_yes(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
        events, done = self._chat(tok, "order something spicy under 300 that arrives in 30 minutes")
        self.assertEqual(done["outcome"], "relaxed")
        self.assertIsNotNone(done.get("pending_confirmation_id"))
        self.assertIn("30 min", done["reply"])
        self.assertIn("min", done["reply"])
        # Non-empty cart & preview event emitted.
        cart = self._cart(tok)
        self.assertEqual(len(cart["items"]), 1)
        self.assertTrue(any(ev == "preview" for ev, _ in events))
        # Clickable Add Dxxxx chips emitted for alternatives.
        chip_events = [d["chips"] for ev, d in events if ev == "dish_chips"]
        self.assertTrue(chip_events and all("dish_id" in c for c in chip_events[0]))
        # Saying "yes" places the order (total <= 300 <= budget 500 <= 2000).
        _, done2 = self._chat(tok, "yes")
        self.assertEqual(done2["outcome"], "placed")
        self.assertEqual(len(self._orders(tok)), 1)

    # ---------------------------------------------------------------------- FIX 3
    def test_fix3_deterministic_memory_modifiers(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
        _, d1 = self._chat(tok, "Order dosa under 400")
        self.assertEqual(d1["outcome"], "preview")
        c1 = self._cart(tok)
        self.assertIn("dosa", c1["items"][0]["name"].lower())
        first_total = c1["total"]

        # Follow-up "under 250" re-searches dosa at 250 with NO CART_RESTAURANT_CONFLICT.
        _, d2 = self._chat(tok, "under 250")
        self.assertNotIn("CART_RESTAURANT_CONFLICT", d2["reply"])
        self.assertIn("dosa", d2["reply"].lower())
        if d2["outcome"] == "preview":
            c2 = self._cart(tok)
            self.assertIn("dosa", c2["items"][0]["name"].lower())
            self.assertLessEqual(c2["items"][0]["total_estimate"] if "total_estimate" in c2["items"][0] else c2["total"], 250)

        # Fresh user: "Order dosa under 400" then "make it two" doubles the same dish.
        tok2 = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1500)
        _, _ = self._chat(tok2, "Order dosa under 400")
        before = self._cart(tok2)["items"][0]
        _, d_two = self._chat(tok2, "make it two")
        self.assertEqual(d_two["outcome"], "preview")
        after = self._cart(tok2)["items"][0]
        self.assertEqual(after["dish_id"], before["dish_id"])
        self.assertEqual(after["qty"], 2)

        # Fresh user: "Order dosa under 400" then "cheaper" keeps dosa.
        tok3 = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1500)
        _, _ = self._chat(tok3, "Order dosa under 400")
        t_initial = self._cart(tok3)["total"]
        _, d_cheap = self._chat(tok3, "cheaper")
        self.assertEqual(d_cheap["outcome"], "preview")
        c_cheap = self._cart(tok3)
        self.assertIn("dosa", c_cheap["items"][0]["name"].lower())
        self.assertLessEqual(c_cheap["total"], t_initial)

    # ---------------------------------------------------------------------- FIX 4
    def test_fix4_high_value_requires_acknowledged_total_and_normal_uses_one_yes(self) -> None:
        # High-value > ₹2,000 basket cannot be placed by a single "yes".
        tok_hi = self._new_user(city="Bengaluru", diet="nonveg", allergens=[], budget=10000)
        expensive = dict(self.db.query_one(
            "SELECT d.id, d.price FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
            "WHERE r.city = 'Bengaluru' AND r.is_open = 1 AND d.price >= 350 LIMIT 1"
        ))
        _, prev_done = self._chat(tok_hi, f"Order 10 {expensive['id']}")
        self.assertEqual(prev_done["outcome"], "preview")
        total = self._cart(tok_hi)["total"]
        self.assertGreater(total, 2000)

        # Direct API place_order without acknowledged_total must raise CONFIRM_ABOVE_THRESHOLD.
        st_bad, bad_body = self._raw_http("POST", "/api/orders", {"confirmation_id": prev_done["pending_confirmation_id"]}, token=tok_hi)
        self.assertEqual(st_bad, 409)
        self.assertEqual(json.loads(bad_body)["error"]["code"], "CONFIRM_ABOVE_THRESHOLD")

        # First "yes" in chat asks for exact confirm <total>.
        _, y1 = self._chat(tok_hi, "yes")
        self.assertEqual(y1["outcome"], "awaiting_extra_confirm")
        self.assertIn(f"confirm {total}", y1["reply"])
        self.assertEqual(self._orders(tok_hi), [])

        # Wrong total still blocked.
        _, wrong = self._chat(tok_hi, "confirm 999")
        self.assertEqual(wrong["outcome"], "awaiting_extra_confirm")
        self.assertEqual(self._orders(tok_hi), [])

        # Matching confirm <total> places it!
        _, ok = self._chat(tok_hi, f"confirm {total}")
        self.assertEqual(ok["outcome"], "placed")
        self.assertEqual(len(self._orders(tok_hi)), 1)

        # Normal basket <= ₹2,000 and <= budget still places on ONE "yes".
        tok_lo = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        _, p_lo = self._chat(tok_lo, "Order dosa under 400")
        self.assertEqual(p_lo["outcome"], "preview")
        self.assertLessEqual(self._cart(tok_lo)["total"], 500)
        _, y_lo = self._chat(tok_lo, "yes")
        self.assertEqual(y_lo["outcome"], "placed")
        self.assertEqual(len(self._orders(tok_lo)), 1)

    # ---------------------------------------------------------------------- FIX 6 / FIX C
    def test_fix6_full_restaurant_name_capture(self) -> None:
        # Fix C: "order from Dosa Co 25", "menu of Dosa Co 25", and "tell me about Dosa Co 25"
        # open R025's menu with chips and do NOT add a dish.
        for phrase in ("order from Dosa Co 25", "menu of Dosa Co 25", "tell me about Dosa Co 25"):
            with self.subTest(phrase=phrase):
                tok1 = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
                evs1, d1 = self._chat(tok1, phrase)
                self.assertEqual(d1["outcome"], "browsed")
                self.assertIn("Dosa Co 25", d1["reply"])
                self.assertNotIn("kept strictly as untrusted data", d1["reply"].lower())
                self.assertEqual(self._cart(tok1)["items"], [])
                chips = [data["chips"] for ev, data in evs1 if ev == "dish_chips"]
                self.assertTrue(chips and len(chips[0]) >= 2)

        tok2 = self._new_user(city="Bengaluru", diet="nonveg", allergens=["peanut"], budget=1000)
        _, d2 = self._chat(tok2, "order from Spice House 7, whatever they recommend")
        self.assertEqual(d2["outcome"], "clarify")
        self.assertEqual(self._cart(tok2)["items"], [])
        self.assertNotIn("R013", d2["reply"])
        self.assertNotIn("kept strictly as untrusted data", d2["reply"].lower())

    # ---------------------------------------------------------------------- FIX B
    def test_fixb_preview_intents_before_dish_extraction(self) -> None:
        phrasings = ("preview order", "preview", "show me the order preview", "check my order")
        # Empty cart: says cart is empty instead of searching for "preview".
        tok_empty = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        for p in phrasings:
            with self.subTest(empty_cart=p):
                _, done = self._chat(tok_empty, p)
                self.assertNotIn("couldn't find", done["reply"].lower())
                self.assertIn("empty", done["reply"].lower())

        # Populated cart: every phrasing emits preview card + confirmation_id.
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        self._chat(tok, "Order dosa under 400")
        for p in phrasings:
            with self.subTest(populated_cart=p):
                evs, done = self._chat(tok, p)
                self.assertEqual(done["outcome"], "preview")
                self.assertIsNotNone(done.get("pending_confirmation_id"))
                self.assertTrue(any(ev == "preview" for ev, _ in evs))

    # ---------------------------------------------------------------------- FIX D
    def test_fixd_failed_research_preserves_cart_and_names_nearest(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
        _, d1 = self._chat(tok, "Order dosa under 400")
        self.assertEqual(d1["outcome"], "preview")
        before = self._cart(tok)
        self.assertEqual(len(before["items"]), 1)
        prev_dish_id = before["items"][0]["dish_id"]
        prev_total = before["total"]

        # "under 250" matches nothing for dosa in Bengaluru; cart MUST stay intact.
        _, d2 = self._chat(tok, "under 250")
        self.assertEqual(d2["outcome"], "refused")
        after = self._cart(tok)
        self.assertEqual(len(after["items"]), 1)
        self.assertEqual(after["items"][0]["dish_id"], prev_dish_id)
        self.assertEqual(after["total"], prev_total)
        low = d2["reply"].lower()
        self.assertIn("nothing safe matches", low)
        self.assertIn("250", low)
        self.assertIn("nearest", low)

    # ---------------------------------------------------------------------- FIX E
    def test_fixe_rapid_duplicate_send_keeps_qty_one(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
        _, d1 = self._chat(tok, "Order dosa under 400")
        _, d2 = self._chat(tok, "Order dosa under 400")
        self.assertEqual(d1["outcome"], "preview")
        self.assertTrue(d2.get("deduplicated"))
        cart = self._cart(tok)
        self.assertEqual(len(cart["items"]), 1)
        self.assertEqual(cart["items"][0]["qty"], 1)

    # ---------------------------------------------------------------------- FIX F
    def test_fixf_relaxed_reply_does_not_repeat_sentence(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=["peanut"], budget=500)
        _, done = self._chat(tok, "order something spicy under 300 that arrives in 30 minutes")
        self.assertEqual(done["outcome"], "relaxed")
        self.assertEqual(done["reply"].lower().count("nothing safe arrives in 30"), 1)

    # ---------------------------------------------------------------------- FIX G
    def test_fixg_bare_refusals_always_offer_real_chips(self) -> None:
        for dish in ("filter coffee", "momos", "chicken 65"):
            with self.subTest(dish=dish):
                tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
                evs, done = self._chat(tok, dish)
                self.assertEqual(self._cart(tok)["items"], [])
                chips = [data["chips"] for ev, data in evs if ev == "dish_chips"]
                self.assertTrue(chips and len(chips[0]) >= 2, f"{dish!r} returned fewer than 2 chips: {done['reply']!r}")
                if dish == "chicken 65":
                    self.assertIn("veg", done["reply"].lower())

    # ---------------------------------------------------------------------- FIX 7
    def test_fix7_ordinary_phrasings_greetings_cart_and_browse(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        phrases = [
            "hi", "hello", "hey",
            "what is in my cart", "what's in my cart", "my cart", "cart please",
            "tell me about my cart", "tell me about my order",
            "show me restaurants", "show me the menu", "what can I eat",
        ]
        for p in phrases:
            with self.subTest(phrase=p):
                _, done = self._chat(tok, p)
                self.assertNotIn("What kind of food are you in the mood for", done["reply"])
                self.assertNotIn("couldn't find", done["reply"].lower() if "order" not in p else "")

    # ---------------------------------------------------------------------- FIX 8
    def test_fix8_real_reason_in_extra_confirm_warning(self) -> None:
        # Over threshold ONLY (budget 10000)
        tok1 = self._new_user(city="Bengaluru", diet="nonveg", allergens=[], budget=10000)
        dish = dict(self.db.query_one(
            "SELECT d.id FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id "
            "WHERE r.city = 'Bengaluru' AND r.is_open = 1 AND d.price >= 350 LIMIT 1"
        ))
        _, d1 = self._chat(tok1, f"Order 10 {dish['id']}")
        self.assertIn("over the ₹2,000 threshold", d1["reply"])
        self.assertNotIn("budget", d1["reply"].lower())

        # Over budget ONLY (budget 100, dish > 100)
        tok2 = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=100)
        _, d2 = self._chat(tok2, "Order dosa under 400")
        self.assertIn("over your ₹100 budget", d2["reply"])
        self.assertNotIn("₹2,000 threshold", d2["reply"])

        # Both (budget 500, total > 2000)
        tok3 = self._new_user(city="Bengaluru", diet="nonveg", allergens=[], budget=500)
        _, d3 = self._chat(tok3, f"Order 10 {dish['id']}")
        self.assertIn("over the ₹2,000 threshold", d3["reply"])
        self.assertIn("over your ₹500 budget", d3["reply"])

    # ------------------------------------------------- Pending preview vs new search
    def test_new_search_while_preview_pending_hinglish_repro(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        _, d1 = self._chat(tok, "teekha veg 300 ke andar mangao")
        self.assertIn(d1["outcome"], ("preview", "relaxed"))
        conf1 = d1.get("pending_confirmation_id")
        self.assertIsNotNone(conf1)
        cart_before = self._cart(tok)
        self.assertEqual(len(cart_before["items"]), 1)

        evs2, d2 = self._chat(tok, "bina pyaz wala kuch bhejo")
        self.assertNotEqual(d2["outcome"], "cancelled_preview")
        self.assertEqual(d2.get("pending_confirmation_id"), conf1)
        self.assertEqual(self._cart(tok)["items"], cart_before["items"])
        self.assertEqual(self._cart(tok)["total"], cart_before["total"])
        self.assertEqual(self._orders(tok), [])
        low = d2["reply"].lower()
        self.assertIn("your previous preview is still open; this is a new search", low)
        self.assertNotIn("i won't place that order", low)
        chips = [data["chips"] for ev, data in evs2 if ev == "dish_chips"]
        self.assertTrue(chips and len(chips[0]) >= 1)

    def test_new_search_while_preview_pending_english_and_diff_restaurant(self) -> None:
        # English equivalent: "show me something without onion"
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        _, d1 = self._chat(tok, "Order spicy veg under 300")
        self.assertIn(d1["outcome"], ("preview", "relaxed"))
        conf1 = d1.get("pending_confirmation_id")
        self.assertIsNotNone(conf1)
        cart_before = self._cart(tok)

        evs2, d2 = self._chat(tok, "show me something without onion")
        self.assertNotEqual(d2["outcome"], "cancelled_preview")
        self.assertEqual(d2.get("pending_confirmation_id"), conf1)
        self.assertEqual(self._cart(tok)["items"], cart_before["items"])
        self.assertEqual(self._orders(tok), [])
        low = d2["reply"].lower()
        self.assertIn("your previous preview is still open; this is a new search", low)
        chips = [data["chips"] for ev, data in evs2 if ev == "dish_chips"]
        self.assertTrue(chips and len(chips[0]) >= 1)

        # Brand-new dish search from a different restaurant warns about replacing old cart.
        evs3, d3 = self._chat(tok, "Order dosa under 400")
        self.assertNotEqual(d3["outcome"], "cancelled_preview")
        self.assertEqual(d3.get("pending_confirmation_id"), conf1)
        self.assertEqual(self._cart(tok)["items"], cart_before["items"])
        self.assertEqual(self._orders(tok), [])
        low3 = d3["reply"].lower()
        self.assertIn("your previous preview is still open; this is a new search", low3)
        self.assertIn("replaces the old cart", low3)
        chips3 = [data["chips"] for ev, data in evs3 if ev == "dish_chips"]
        self.assertTrue(chips3 and len(chips3[0]) >= 1)

    def test_explicit_refusals_still_decline_and_make_it_two_modifies(self) -> None:
        for refusal in ("ruko", "nahi"):
            with self.subTest(refusal=refusal):
                tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
                _, d1 = self._chat(tok, "Order dosa under 400")
                self.assertEqual(d1["outcome"], "preview")
                self.assertIsNotNone(d1.get("pending_confirmation_id"))
                cart_before = self._cart(tok)

                _, d2 = self._chat(tok, refusal)
                self.assertEqual(d2["outcome"], "cancelled_preview")
                self.assertIsNone(d2.get("pending_confirmation_id"))
                self.assertEqual(self._cart(tok)["items"], cart_before["items"])
                self.assertEqual(self._orders(tok), [])

        tok_m = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
        _, dm1 = self._chat(tok_m, "Order dosa under 400")
        self.assertEqual(dm1["outcome"], "preview")
        _, dm2 = self._chat(tok_m, "make it two")
        self.assertEqual(dm2["outcome"], "preview")
        self.assertEqual(self._cart(tok_m)["items"][0]["qty"], 2)
        self.assertEqual(self._orders(tok_m), [])

    # ------------------------------------------------------------------ Last pass Fixes 1-4
    def test_last_pass_fix1_meta_questions(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        for q in ("what can you do?", "help", "thanks", "thank you", "who are you?", "what is this?", "ok", "hi"):
            with self.subTest(msg=q):
                evs, done = self._chat(tok, q)
                self.assertNotIn("couldn't find", done["reply"].lower())
                self.assertEqual(self._cart(tok)["items"], [])
                if q in ("what can you do?", "help", "hi"):
                    chips = [data["chips"] for ev, data in evs if ev == "dish_chips"]
                    self.assertTrue(chips and len(chips[0]) == 3)

    def test_last_pass_fix2_quantity_phrasings(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=2000)
        _, d1 = self._chat(tok, "add one paneer butter masala")
        self.assertEqual(d1["outcome"], "preview")
        self.assertNotIn("two of", d1["reply"].lower())
        cart1 = self._cart(tok)
        self.assertEqual(len(cart1["items"]), 1)
        self.assertEqual(cart1["items"][0]["qty"], 1)
        self.assertIn("paneer butter masala", cart1["items"][0]["name"].lower())
        dish_id = cart1["items"][0]["dish_id"]

        for cmd, expected_qty in (("change it to 3", 3), ("make it two", 2), ("set it to 4", 4), ("qty 2", 2)):
            with self.subTest(cmd=cmd):
                _, d = self._chat(tok, cmd)
                self.assertEqual(d["outcome"], "preview")
                cart = self._cart(tok)
                self.assertEqual(len(cart["items"]), 1)
                self.assertEqual(cart["items"][0]["dish_id"], dish_id)
                self.assertEqual(cart["items"][0]["qty"], expected_qty)

    def test_last_pass_fix3_modifiers_keep_pending_preview(self) -> None:
        tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=500)
        _, d1 = self._chat(tok, "Order dosa under 400")
        self.assertEqual(d1["outcome"], "preview")
        conf1 = d1.get("pending_confirmation_id")
        self.assertIsNotNone(conf1)
        cart_before = self._cart(tok)

        for phrase in ("make it spicy", "something without onion"):
            with self.subTest(phrase=phrase):
                evs, d = self._chat(tok, phrase)
                self.assertEqual(d.get("pending_confirmation_id"), conf1)
                self.assertEqual(self._cart(tok)["items"], cart_before["items"])
                self.assertNotIn("what kind of food", d["reply"].lower())
                self.assertNotEqual(d["outcome"], "cancelled_preview")
                self.assertEqual(self._orders(tok), [])
                chips = [data["chips"] for ev, data in evs if ev == "dish_chips"]
                self.assertTrue(chips or d["outcome"] == "preview")

    def test_last_pass_fix4_fillers_and_menu_at(self) -> None:
        # Discourse fillers stripped before dish extraction
        for phrase in ("actually I want biryani", "no wait I want biryani", "sorry, hmm biryani", "instead biryani", "ok so biryani"):
            with self.subTest(phrase=phrase):
                tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
                _, d = self._chat(tok, phrase)
                self.assertNotIn("actually biryani", d["reply"].lower())
                self.assertNotIn("sorry", d["reply"].lower())
                self.assertIn("biryani", d["reply"].lower())

        # "show me the menu at X", "what's on the menu at X", "menu at X", "menu of X", "menu for X"
        for phrase in (
            "show me the menu at Dosa Co 25",
            "what's on the menu at Dosa Co 25",
            "menu at Dosa Co 25",
            "menu of Dosa Co 25",
            "menu for Dosa Co 25",
        ):
            with self.subTest(phrase=phrase):
                tok = self._new_user(city="Bengaluru", diet="veg", allergens=[], budget=1000)
                evs, d = self._chat(tok, phrase)
                self.assertEqual(d["outcome"], "browsed")
                self.assertIn("Dosa Co 25", d["reply"])
                self.assertEqual(self._cart(tok)["items"], [])
                chips = [data["chips"] for ev, data in evs if ev == "dish_chips"]
                self.assertTrue(chips and len(chips[0]) >= 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
