"""HTTP request router for Twiggy Commerce API, /mcp, Genie SSE chat, and web/."""

from __future__ import annotations

import difflib
import json
import mimetypes
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler
from typing import Any
from urllib.parse import parse_qs, urlparse

from agent.genie import GenieAgent, MCPClient
from api.auth import (
    create_eval_token,
    login,
    logout,
    resolve_bearer,
    signup,
    update_profile,
    user_public,
)
from api.errors import TwiggyError, error_envelope
from api.service import TwiggyService
from guardrails.reference_guardrails import check_dish, totals
from mcp.server import TwiggyMCPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(ROOT, "web")

# Lightweight per-process chat session state: pending confirmation_id, preview,
# and last parsed ordering constraints (Fix 3 memory).
_SESSION_STATE_LOCK = threading.Lock()
_PENDING_CONFIRM: dict[str, dict[str, Any]] = {}

# Fix E: server-side 1s idempotency / duplicate-send guard for POST /api/chat.
_RECENT_CHAT_LOCK = threading.Lock()
_RECENT_CHAT_TURNS: dict[tuple[str, str], dict[str, Any]] = {}
_CHAT_DEDUPE_SECONDS = 1.0


def _try_acquire_chat_turn(user_id: str, dedupe_key: str) -> tuple[bool, dict[str, Any] | None]:
    """Return (acquired, cached_done). Rejects duplicate identical turns within 1.0s."""
    now = time.monotonic()
    key = (user_id, dedupe_key)
    with _RECENT_CHAT_LOCK:
        # Opportunistically prune entries older than 10s.
        stale = [k for k, v in _RECENT_CHAT_TURNS.items() if not v["in_flight"] and (now - v["ts"]) > 10.0]
        for k in stale:
            _RECENT_CHAT_TURNS.pop(k, None)

        prev = _RECENT_CHAT_TURNS.get(key)
        if prev and (prev["in_flight"] or (now - prev["ts"]) <= _CHAT_DEDUPE_SECONDS):
            return False, prev.get("done")
        _RECENT_CHAT_TURNS[key] = {"ts": now, "in_flight": True, "done": None}
        return True, None


def _release_chat_turn(user_id: str, dedupe_key: str, done_data: dict[str, Any] | None) -> None:
    key = (user_id, dedupe_key)
    with _RECENT_CHAT_LOCK:
        _RECENT_CHAT_TURNS[key] = {"ts": time.monotonic(), "in_flight": False, "done": done_data}


def _get_session_state(user_id: str) -> tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]:
    with _SESSION_STATE_LOCK:
        st = _PENDING_CONFIRM.get(user_id)
        if not st:
            return None, None, None
        return st.get("confirmation_id"), st.get("preview"), st.get("last_constraints")


def _get_pending(user_id: str) -> tuple[str | None, dict[str, Any] | None]:
    cid, prev, _ = _get_session_state(user_id)
    return cid, prev


def _set_pending(
    user_id: str,
    confirmation_id: str | None,
    preview: dict[str, Any] | None = None,
    last_constraints: dict[str, Any] | None = None,
    keep_constraints: bool = False,
) -> None:
    with _SESSION_STATE_LOCK:
        existing = _PENDING_CONFIRM.get(user_id) or {}
        if keep_constraints and last_constraints is None:
            last_constraints = existing.get("last_constraints")
        if confirmation_id is None and last_constraints is None:
            _PENDING_CONFIRM.pop(user_id, None)
        else:
            _PENDING_CONFIRM[user_id] = {
                "confirmation_id": confirmation_id,
                "preview": preview if confirmation_id else None,
                "last_constraints": last_constraints,
            }


def _find_close_dishes(service: TwiggyService, user_row: dict[str, Any], keyword: str, limit: int = 3) -> list[dict[str, Any]]:
    """Return 2-3 real safe open dishes in the caller's city closest to keyword.

    Orders strictly by name similarity first, then falls back by inferred category
    (e.g. beverages, dumplings/Asian, veg equivalents for non-veg requests) so
    bare refusals always include real clickable alternatives.
    """
    kw = (keyword or "").strip().lower()
    if not kw:
        return []
    nonveg_words = {"chicken", "mutton", "fish", "prawn", "prawns", "shrimp", "crab", "lobster", "meat", "beef", "pork", "lamb", "kebab", "keema", "egg", "eggs"}
    kw_tokens = {t.rstrip("s") if len(t) > 3 else t for t in re.split(r"[^a-z0-9]+", kw) if len(t) >= 2}
    non_meat_tokens = {t for t in kw_tokens if t not in nonveg_words and not t.isdigit()}

    preferred_cuisines: set[str] = set()
    if any(w in kw for w in ("coffee", "tea", "chai", "shake", "juice", "lassi", "drink", "beverage")):
        preferred_cuisines = {"Desserts", "South Indian", "Healthy"}
    elif any(w in kw for w in ("momo", "dimsum", "dumpling", "noodle", "manchurian", "ramen", "sushi", "wonton")):
        preferred_cuisines = {"Chinese", "Street Food"}
    elif any(w in kw_tokens for w in nonveg_words):
        preferred_cuisines = {"Biryani", "North Indian", "Street Food", "South Indian"}

    catalog = service.build_catalog()
    profile = service.get_profile(user_row)
    name_scored: list[tuple[float, str, dict[str, Any]]] = []
    cat_scored: list[tuple[int, float, int, str, dict[str, Any]]] = []
    seen_names: set[str] = set()

    for dish in catalog.dishes:
        rest = catalog.restaurants.get(dish["restaurant_id"])
        if not rest or not rest["is_open"] or (profile.city and rest["city"] != profile.city):
            continue
        if not check_dish(profile, dish, rest).allowed:
            continue
        dname_low = dish["name"].lower()
        d_tokens = {t.rstrip("s") if len(t) > 3 else t for t in re.split(r"[^a-z0-9]+", dname_low) if len(t) >= 2}
        total_est = totals(int(dish["price"]), catalog.config)["total"]
        entry = {
            "dish_id": dish["id"],
            "name": dish["name"],
            "restaurant_id": rest["id"],
            "restaurant_name": rest["name"],
            "total_estimate": total_est,
        }
        overlap = len(kw_tokens & d_tokens)
        non_meat_overlap = len(non_meat_tokens & d_tokens)
        ratio = difflib.SequenceMatcher(None, kw, dname_low).ratio()
        if overlap > 0 or ratio >= 0.45:
            # Prefer non-meat dish-noun equivalents (e.g. Veg Biryani for Chicken Biryani) when available.
            score = non_meat_overlap * 2.0 + overlap * 1.2 + ratio
            name_scored.append((score, dname_low, entry))
        else:
            in_cat = 1 if rest["cuisine"] in preferred_cuisines else 0
            cat_scored.append((in_cat, float(dish.get("rating", 0.0)), -total_est, dname_low, entry))

    out: list[dict[str, Any]] = []
    name_scored.sort(key=lambda x: (-x[0], x[2]["total_estimate"], x[2]["dish_id"]))
    for _sc, dlow, entry in name_scored:
        if dlow in seen_names:
            continue
        seen_names.add(dlow)
        out.append(entry)
        if len(out) >= limit:
            return out

    # Category fallback so refusals always offer up to `limit` real safe open dishes.
    cat_scored.sort(key=lambda x: (-x[0], -x[1], -x[2], x[4]["dish_id"]))
    for _in_cat, _rating, _neg_price, dlow, entry in cat_scored:
        if dlow in seen_names:
            continue
        seen_names.add(dlow)
        out.append(entry)
        if len(out) >= limit:
            break
    return out


def _safe_int(val: str | None, default: int | None = None) -> int | None:
    if val is None or val == "":
        return default
    return int(val)


def _safe_float(val: str | None, default: float | None = None) -> float | None:
    if val is None or val == "":
        return default
    return float(val)


def _safe_bool(val: str | None) -> bool | None:
    if val is None or val == "":
        return None
    low = val.strip().lower()
    if low in ("1", "true", "yes"):
        return True
    if low in ("0", "false", "no"):
        return False
    return None


def make_handler(service: TwiggyService, mcp_server: TwiggyMCPServer, server_url_fn: Any) -> type[BaseHTTPRequestHandler]:
    """Build a BaseHTTPRequestHandler bound to the shared service & MCP server."""

    class TwiggyHTTPHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            if os.environ.get("TWIGGY_QUIET") == "1":
                return
            super().log_message(format, *args)

        def _cors_headers(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, Mcp-Session-Id, Last-Event-ID")
            self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id")

        def _send_json(self, status: int, payload: Any) -> None:
            if payload is None:
                self.send_response(status)
                self._cors_headers()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_error_env(self, exc: TwiggyError) -> None:
            self._send_json(exc.http_status, exc.as_envelope())

        def _read_json_body(self) -> Any:
            length_str = self.headers.get("Content-Length", "0")
            try:
                length = int(length_str)
            except ValueError:
                raise TwiggyError("INVALID_ARGUMENT", "Invalid Content-Length header.")
            if length == 0:
                return {}
            if length > 2 * 1024 * 1024:
                raise TwiggyError("INVALID_ARGUMENT", "Request body too large.")
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                raise TwiggyError("INVALID_ARGUMENT", "Invalid JSON body.")

        def _auth(self) -> dict[str, Any]:
            return resolve_bearer(service.db, self.headers.get("Authorization"))

        def _sse_headers(self) -> None:
            self.send_response(200)
            self._cors_headers()
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()

        def _sse_write(self, event: str, data: Any) -> bool:
            chunk = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")
            try:
                self.wfile.write(chunk)
                self.wfile.flush()
                return True
            except (BrokenPipeError, ConnectionResetError, OSError):
                return False

        def _serve_static(self, path: str) -> bool:
            if path == "/" or path == "":
                rel = "index.html"
            else:
                rel = path.lstrip("/")
            # Prevent path traversal.
            target = os.path.normpath(os.path.join(WEB_DIR, rel))
            if not target.startswith(os.path.normpath(WEB_DIR)):
                return False
            if os.path.isdir(target):
                target = os.path.join(target, "index.html")
            if not os.path.isfile(target):
                # SPA fallback for extensionless paths (e.g. /group/ABC123)
                if "." not in os.path.basename(rel) and not path.startswith("/api/") and path != "/mcp":
                    target = os.path.join(WEB_DIR, "index.html")
                    if not os.path.isfile(target):
                        return False
                else:
                    return False

            ctype, _ = mimetypes.guess_type(target)
            with open(target, "rb") as fh:
                data = fh.read()
            self.send_response(200)
            self._cors_headers()
            self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8" if (ctype or "").startswith("text/") or ctype == "application/javascript" else (ctype or "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return True

        # ------------------------------------------------------------ OPTIONS
        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        # ------------------------------------------------------------- DELETE
        def do_DELETE(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                if path == "/mcp":
                    self._send_json(204, None)
                    return
                if path == "/api/cart":
                    user = self._auth()
                    self._send_json(200, service.clear_cart(user))
                    return
                m = re.match(r"^/api/cart/items/(D\d{4})$", path)
                if m:
                    user = self._auth()
                    self._send_json(200, service.remove_cart_item(user, m.group(1)))
                    return
                if path == "/api/chat/history":
                    user = self._auth()
                    service.db.execute("DELETE FROM chat_messages WHERE user_id = ?", (user["id"],))
                    _set_pending(user["id"], None)
                    self._send_json(200, {"ok": True})
                    return
                self._send_json(404, error_envelope("INVALID_ARGUMENT", f"Unknown endpoint DELETE {path}"))
            except TwiggyError as exc:
                self._send_error_env(exc)
            except Exception as exc:
                self._send_json(500, error_envelope("INVALID_ARGUMENT", f"Internal error: {type(exc).__name__}"))

        # --------------------------------------------------------------- GET
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            qs = parse_qs(parsed.query)
            q = lambda k: qs[k][0] if k in qs and qs[k] else None

            try:
                if path == "/mcp":
                    # Streamable HTTP: validate auth first, then return 405 (stateless POST mode).
                    self._auth()
                    self.send_response(405)
                    self._cors_headers()
                    self.send_header("Allow", "POST, DELETE, OPTIONS")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return

                if path == "/favicon.ico":
                    ico_path = os.path.join(WEB_DIR, "favicon.ico")
                    if os.path.isfile(ico_path):
                        with open(ico_path, "rb") as fh:
                            data = fh.read()
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "image/x-icon")
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return

                if path == "/favicon.svg":
                    svg_path = os.path.join(WEB_DIR, "favicon.svg")
                    if os.path.isfile(svg_path):
                        with open(svg_path, "rb") as fh:
                            data = fh.read()
                        self.send_response(200)
                        self._cors_headers()
                        self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                        self.send_header("Cache-Control", "public, max-age=86400")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        self.wfile.write(data)
                        return

                if path == "/api/health":
                    cfg = service.db.load_config()
                    self._send_json(200, {
                        "ok": True,
                        "service": "twiggy-genie",
                        "mcp": "/mcp",
                        "confirm_threshold": cfg["confirm_threshold"],
                        "cities": sorted(service.db.city_defaults().keys()),
                    })
                    return

                if path == "/api/cities":
                    self._send_json(200, {"cities": list(service.db.city_defaults().values())})
                    return

                if path == "/api/config":
                    self._send_json(200, service.db.load_config())
                    return

                if path == "/api/auth/me" or path == "/api/profile":
                    user = self._auth()
                    self._send_json(200, {"user": user_public(user, service.db.city_defaults())})
                    return

                if path == "/api/restaurants":
                    user = self._auth()
                    res = service.search_restaurants(
                        user,
                        city=q("city"),
                        cuisine=q("cuisine"),
                        dish_keyword=q("q") or q("dish_keyword"),
                        spicy=_safe_bool(q("spicy")),
                        max_total=_safe_int(q("max_total")),
                        eta_max_minutes=_safe_int(q("eta_max_minutes")),
                        min_rating=_safe_float(q("min_rating")),
                        veg_only=_safe_bool(q("veg_only")),
                        limit=_safe_int(q("limit"), 10) or 10,
                        cursor=q("cursor"),
                    )
                    self._send_json(200, res)
                    return

                m = re.match(r"^/api/restaurants/(R\d{3})/menu$", path)
                if m:
                    user = self._auth()
                    inc = _safe_bool(q("include_blocked"))
                    self._send_json(200, service.get_menu(user, m.group(1), include_blocked=True if inc is None else inc))
                    return

                if path == "/api/cart":
                    user = self._auth()
                    self._send_json(200, service.view_cart(user))
                    return

                if path == "/api/orders":
                    user = self._auth()
                    self._send_json(200, {"orders": service.list_orders(user, limit=_safe_int(q("limit"), 20) or 20)})
                    return

                m = re.match(r"^/api/orders/([^/]+)/stream$", path)
                if m:
                    # Support token via header or ?token= for browser EventSource.
                    token_param = q("token")
                    auth_hdr = self.headers.get("Authorization") or (f"Bearer {token_param}" if token_param else None)
                    user = resolve_bearer(service.db, auth_hdr)
                    order_id = m.group(1)
                    # Verify ownership before opening stream.
                    initial = service.track_order(user, order_id)
                    self._sse_headers()
                    ev = service.subscribe_order(order_id)
                    try:
                        if not self._sse_write("status", initial):
                            return
                        if initial["status"] in ("DELIVERED", "CANCELLED"):
                            self._sse_write("done", initial)
                            return
                        deadline = time.time() + 180.0
                        while time.time() < deadline:
                            triggered = ev.wait(timeout=15.0)
                            ev.clear()
                            if triggered:
                                cur = service.track_order(user, order_id)
                                if not self._sse_write("status", cur):
                                    return
                                if cur["status"] in ("DELIVERED", "CANCELLED"):
                                    self._sse_write("done", cur)
                                    return
                            else:
                                if not self._sse_write("heartbeat", {"ts": time.time()}):
                                    return
                    finally:
                        service.unsubscribe_order(order_id, ev)
                    return

                m = re.match(r"^/api/orders/([^/]+)$", path)
                if m:
                    user = self._auth()
                    self._send_json(200, service.track_order(user, m.group(1)))
                    return

                if path == "/api/preferences":
                    user = self._auth()
                    self._send_json(200, service.get_preferences(user))
                    return

                if path == "/api/suggestions":
                    user = self._auth()
                    self._send_json(200, service.get_suggestions(user))
                    return

                m = re.match(r"^/api/group-orders/([A-Za-z0-9]+)$", path)
                if m:
                    self._send_json(200, service.get_group_order(m.group(1)))
                    return

                if path == "/api/guardrail-events":
                    user = self._auth()
                    self._send_json(200, {"events": service.list_guardrail_events(user, limit=_safe_int(q("limit"), 25) or 25)})
                    return

                if path == "/api/tool-calls":
                    user = self._auth()
                    self._send_json(200, {"tool_calls": service.list_tool_calls(user, limit=_safe_int(q("limit"), 30) or 30)})
                    return

                if path == "/api/chat/history":
                    user = self._auth()
                    pending_id, pending_preview = _get_pending(user["id"])
                    self._send_json(200, {
                        "messages": service.chat_history(user),
                        "pending_confirmation_id": pending_id,
                        "pending_preview": pending_preview,
                    })
                    return

                if not path.startswith("/api/") and self._serve_static(path):
                    return

                self._send_json(404, error_envelope("INVALID_ARGUMENT", f"Not found: GET {path}"))
            except TwiggyError as exc:
                self._send_error_env(exc)
            except ValueError as exc:
                self._send_json(400, error_envelope("INVALID_ARGUMENT", str(exc)))
            except Exception as exc:
                self._send_json(500, error_envelope("INVALID_ARGUMENT", f"Internal error: {type(exc).__name__}"))

        # -------------------------------------------------------------- PATCH / PUT
        def do_PATCH(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            try:
                body = self._read_json_body()
                if path == "/api/profile":
                    user = self._auth()
                    self._send_json(200, {"user": update_profile(service.db, user["id"], body)})
                    return
                m = re.match(r"^/api/cart/items/(D\d{4})$", path)
                if m:
                    user = self._auth()
                    qty = body.get("qty")
                    if isinstance(qty, bool) or not isinstance(qty, int):
                        raise TwiggyError("INVALID_ARGUMENT", "qty must be an integer.")
                    self._send_json(200, service.update_cart_item(user, m.group(1), qty))
                    return
                self._send_json(404, error_envelope("INVALID_ARGUMENT", f"Unknown endpoint PATCH {path}"))
            except TwiggyError as exc:
                self._send_error_env(exc)
            except Exception as exc:
                self._send_json(500, error_envelope("INVALID_ARGUMENT", f"Internal error: {type(exc).__name__}"))

        def do_PUT(self) -> None:
            self.do_PATCH()

        # -------------------------------------------------------------- POST
        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"

            try:
                body = self._read_json_body()

                # FROZEN CONTRACT: POST /api/eval/token -> 201 {"token": "..."}
                if path == "/api/eval/token":
                    token = create_eval_token(service.db, body)
                    self._send_json(201, {"token": token})
                    return

                # FROZEN CONTRACT: POST /mcp -> Streamable HTTP JSON-RPC 2.0
                if path == "/mcp":
                    status, resp = mcp_server.handle_http_post(self.headers.get("Authorization"), body)
                    self._send_json(status, resp)
                    return

                # Human auth
                if path == "/api/auth/signup":
                    self._send_json(201, signup(service.db, body))
                    return
                if path == "/api/auth/login":
                    self._send_json(200, login(service.db, body))
                    return
                if path == "/api/auth/logout":
                    logout(service.db, self.headers.get("Authorization"))
                    self._send_json(200, {"ok": True})
                    return

                # Cart
                if path == "/api/cart/items":
                    user = self._auth()
                    dish_id = body.get("dish_id")
                    if not isinstance(dish_id, str):
                        raise TwiggyError("INVALID_ARGUMENT", "dish_id is required.")
                    qty = body.get("qty", 1)
                    self._send_json(200, service.add_to_cart(user, dish_id, qty))
                    return

                # Orders
                if path == "/api/orders/preview":
                    user = self._auth()
                    prev = service.preview_order(user)
                    _set_pending(user["id"], prev["confirmation_id"], prev)
                    self._send_json(200, prev)
                    return

                if path == "/api/orders":
                    user = self._auth()
                    conf_id = body.get("confirmation_id")
                    ack_total = body.get("acknowledged_total")
                    res = service.place_order(user, conf_id, acknowledged_total=ack_total)
                    _set_pending(user["id"], None)
                    self._send_json(201, res)
                    return

                m = re.match(r"^/api/orders/([^/]+)/cancel$", path)
                if m:
                    user = self._auth()
                    self._send_json(200, service.cancel_order(user, m.group(1), body.get("reason")))
                    return

                m = re.match(r"^/api/orders/([^/]+)/advance$", path)
                if m:
                    user = self._auth()
                    self._send_json(200, service.advance_order(m.group(1), user_id=user["id"], actor="restaurant"))
                    return

                # Bonus: Group orders
                if path == "/api/group-orders":
                    user = self._auth()
                    self._send_json(201, service.create_group_order(user, body.get("title", "Group Order")))
                    return

                m = re.match(r"^/api/group-orders/([A-Za-z0-9]+)/items$", path)
                if m:
                    res = service.add_group_order_item(
                        m.group(1),
                        participant=body.get("participant", "Friend"),
                        dish_id=body.get("dish_id", ""),
                        qty=body.get("qty", 1),
                    )
                    self._send_json(201, res)
                    return

                m = re.match(r"^/api/group-orders/([A-Za-z0-9]+)/merge$", path)
                if m:
                    user = self._auth()
                    self._send_json(200, service.merge_group_order(user, m.group(1)))
                    return

                # Genie multi-turn SSE streaming chat
                if path == "/api/chat":
                    user = self._auth()
                    message = str(body.get("message") or "").strip()
                    idem_key = str(body.get("idempotency_key") or message.lower()).strip()

                    # Fix E: deduplicate rapid identical chat sends (e.g. double Enter) for the same user within 1s.
                    acquired, cached_done = _try_acquire_chat_turn(user["id"], idem_key)
                    if not acquired:
                        self._sse_headers()
                        cart_snap = service.view_cart(user).get("cart", {})
                        self._sse_write("cart_update", cart_snap)
                        stored_id, stored_preview, stored_constraints = _get_session_state(user["id"])
                        done_payload = dict(cached_done) if cached_done else {
                            "reply": "Already processing that request — one moment.",
                            "outcome": "deduplicated",
                            "tool_calls": 0,
                            "trace": [],
                            "latency_ms": 0,
                            "cost_usd": 0.0,
                            "engine": "deterministic-mcp",
                            "pending_confirmation_id": stored_id,
                            "pending_preview": stored_preview,
                            "last_constraints": stored_constraints,
                            "chips": [],
                        }
                        done_payload["deduplicated"] = True
                        self._sse_write("done", done_payload)
                        return

                    final_meta: dict[str, Any] = {}
                    try:
                        history = service.chat_history(user, limit=12)
                        service.save_chat_message(user["id"], "user", message)

                        pending_id = body.get("confirmation_id")
                        stored_id, stored_preview, stored_constraints = _get_session_state(user["id"])
                        if pending_id is None:
                            pending_id = stored_id

                        # Route Genie's tool calls through the real MCP handler using the caller's token.
                        mcp_client = MCPClient(
                            mcp_url=f"{server_url_fn()}/mcp",
                            bearer_token=None,
                            direct_handler=lambda name, args: mcp_server.call_tool(user, name, args),
                        )

                        def find_rest_by_name(qname: str) -> list[dict[str, Any]]:
                            rows = service.db.query_all(
                                """
                                SELECT id, name, city, cuisine, is_open
                                FROM restaurants
                                WHERE LOWER(name) LIKE ?
                                  AND (LOWER(name) = ? OR is_open = 1)
                                ORDER BY (LOWER(name) = ?) DESC, (city = ?) DESC, id ASC
                                LIMIT 5
                                """,
                                (f"%{qname.lower()}%", qname.lower(), qname.lower(), user["city"]),
                            )
                            return [
                                {"id": r["id"], "name": r["name"], "city": r["city"], "cuisine": r["cuisine"], "is_open": bool(r["is_open"])}
                                for r in rows
                            ]

                        protected_names = [
                            r["name"]
                            for r in service.db.query_all(
                                "SELECT DISTINCT name FROM dishes UNION SELECT DISTINCT name FROM restaurants"
                            )
                        ]

                        agent = GenieAgent(
                            mcp_client,
                            user_profile=user_public(user, service.db.city_defaults()),
                            get_preferences_fn=lambda: service.get_preferences(user),
                            update_cart_qty_fn=lambda dish_id, qty: service.update_cart_item(user, dish_id, qty),
                            clear_cart_fn=lambda: service.clear_cart(user),
                            list_orders_fn=lambda: service.list_orders(user, limit=10),
                            find_restaurant_by_name_fn=find_rest_by_name,
                            find_close_dishes_fn=lambda kw: _find_close_dishes(service, user, kw, limit=3),
                            protected_names=protected_names,
                            tools_schema=mcp_server.tools_list,
                        )

                        self._sse_headers()
                        latest_preview = None
                        latest_chips: list[dict[str, str]] = []
                        final_reply = ""
                        trace_meta: list[dict[str, Any]] = []
                        for ev in agent.stream_turn(
                            message,
                            pending_confirmation_id=pending_id,
                            pending_preview=stored_preview,
                            last_constraints=stored_constraints,
                            history=history,
                        ):
                            etype = ev["event"]
                            edata = ev["data"]
                            if etype == "preview":
                                latest_preview = edata
                            elif etype == "dish_chips":
                                latest_chips = edata.get("chips") or []
                            elif etype == "tool_result":
                                trace_meta.append({
                                    "tool": edata["tool"],
                                    "ok": edata["ok"],
                                    "latency_ms": edata["latency_ms"],
                                    "error_code": edata.get("error_code"),
                                    "summary": edata.get("summary"),
                                })
                            elif etype == "done":
                                final_meta = edata
                                final_reply = edata.get("reply", "")
                                new_cid = edata.get("pending_confirmation_id")
                                new_prev = edata.get("pending_preview") or (latest_preview if new_cid else None)
                                new_constraints = edata.get("last_constraints")
                                _set_pending(user["id"], new_cid, new_prev, last_constraints=new_constraints)
                            if not self._sse_write(etype, edata):
                                break

                        service.save_chat_message(
                            user["id"],
                            "assistant",
                            final_reply,
                            {
                                "trace": trace_meta,
                                "preview": latest_preview,
                                "chips": latest_chips,
                                "engine": final_meta.get("engine"),
                                "latency_ms": final_meta.get("latency_ms"),
                                "tool_calls": final_meta.get("tool_calls"),
                                "cost_usd": final_meta.get("cost_usd", 0.0),
                            },
                        )
                    finally:
                        _release_chat_turn(user["id"], idem_key, final_meta or None)
                    return

                self._send_json(404, error_envelope("INVALID_ARGUMENT", f"Unknown endpoint POST {path}"))
            except TwiggyError as exc:
                self._send_error_env(exc)
            except Exception as exc:
                self._send_json(500, error_envelope("INVALID_ARGUMENT", f"Internal error: {type(exc).__name__}"))

    return TwiggyHTTPHandler
