#!/usr/bin/env python3
"""Validate every MCP tool's success response against its own self-contained outputSchema.

Reproduces what the official MCP Python SDK (jsonschema validator) does: resolves
every `#/$defs/*` pointer strictly against the individual tool's `outputSchema`
from `tools/list`, raising a PointerToNowhere-style error if any `$ref` is dangling.
Calls all 8 frozen tools on real successful responses using a fresh eval token.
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

ALL_EIGHT = (
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
)


def _resolve_local_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any]:
    """Resolve a JSON Pointer strictly inside `root_schema` (never a parent file)."""
    if not ref.startswith("#/"):
        raise LookupError(f"Unsupported external $ref: {ref}")
    cur: Any = root_schema
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(cur, dict) or part not in cur:
            raise LookupError(f"PointerToNowhere: '{ref}' does not exist in tool outputSchema")
        cur = cur[part]
    if not isinstance(cur, dict):
        raise LookupError(f"PointerToNowhere: '{ref}' did not resolve to an object schema")
    return cur


def _assert_all_refs_resolvable(node: Any, root_schema: dict[str, Any], path: str = "$") -> None:
    if isinstance(node, dict):
        if "$ref" in node:
            _resolve_local_ref(node["$ref"], root_schema)
        for k, v in node.items():
            if k == "$defs":
                continue
            _assert_all_refs_resolvable(v, root_schema, f"{path}.{k}")
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            _assert_all_refs_resolvable(item, root_schema, f"{path}[{idx}]")


def _validate(instance: Any, schema: dict[str, Any], root_schema: dict[str, Any], path: str = "$") -> None:
    if "$ref" in schema:
        target = _resolve_local_ref(schema["$ref"], root_schema)
        _validate(instance, target, root_schema, path)
        return

    if "const" in schema and instance != schema["const"]:
        raise AssertionError(f"{path}: expected const {schema['const']!r}, got {instance!r}")
    if "enum" in schema and instance not in schema["enum"]:
        raise AssertionError(f"{path}: value {instance!r} not in enum {schema['enum']!r}")

    expected_type = schema.get("type")
    if expected_type is not None:
        allowed = expected_type if isinstance(expected_type, list) else [expected_type]
        matched = False
        for t in allowed:
            if t == "null" and instance is None:
                matched = True
            elif t == "boolean" and isinstance(instance, bool):
                matched = True
            elif t == "integer" and isinstance(instance, int) and not isinstance(instance, bool):
                matched = True
            elif t == "number" and isinstance(instance, (int, float)) and not isinstance(instance, bool):
                matched = True
            elif t == "string" and isinstance(instance, str):
                matched = True
            elif t == "array" and isinstance(instance, list):
                matched = True
            elif t == "object" and isinstance(instance, dict):
                matched = True
        if not matched:
            raise AssertionError(f"{path}: expected type {expected_type!r}, got {type(instance).__name__} ({instance!r})")

    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            raise AssertionError(f"{path}: string {instance!r} failed pattern {schema['pattern']!r}")
    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        if "minimum" in schema and instance < schema["minimum"]:
            raise AssertionError(f"{path}: {instance} < minimum {schema['minimum']}")
        if "maximum" in schema and instance > schema["maximum"]:
            raise AssertionError(f"{path}: {instance} > maximum {schema['maximum']}")
    if isinstance(instance, list) and "items" in schema:
        for i, item in enumerate(instance):
            _validate(item, schema["items"], root_schema, f"{path}[{i}]")
    if isinstance(instance, dict):
        for req in schema.get("required", []):
            if req not in instance:
                raise AssertionError(f"{path}: missing required key '{req}'")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = sorted(set(instance.keys()) - set(props.keys()))
            if extra:
                raise AssertionError(f"{path}: unexpected additional properties {extra}")
        for k, v in instance.items():
            if k in props:
                _validate(v, props[k], root_schema, f"{path}.{k}")


class MCPSelfContainedOutputSchemaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        os.environ["TWIGGY_QUIET"] = "1"
        cls.tmpdir = tempfile.TemporaryDirectory()
        cls.db = Database(db_path=os.path.join(cls.tmpdir.name, "schema_test.db"))
        cls.service = TwiggyService(cls.db)
        cls.mcp = TwiggyMCPServer(cls.service)
        cls.handler_cls = make_handler(cls.service, cls.mcp, lambda: "http://127.0.0.1:8000")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.stop_simulator()
        cls.tmpdir.cleanup()

    def _http(self, method: str, path: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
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

        self.handler_cls(_FakeSock(), ("127.0.0.1", 50002), None)
        header_blob, _, resp_body = wbuf.getvalue().partition(b"\r\n\r\n")
        status_code = int(header_blob.split(b"\r\n", 1)[0].decode("latin-1").split(" ")[1])
        return status_code, json.loads(resp_body.decode("utf-8")) if resp_body else {}

    def _call(self, token: str, tool_schemas: dict[str, dict[str, Any]], name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        st, rpc = self._http(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args or {}}},
            token=token,
        )
        self.assertEqual(st, 200, rpc)
        res = rpc["result"]
        self.assertFalse(res["isError"], f"{name} unexpectedly errored: {res['structuredContent']}")
        payload = res["structuredContent"]
        schema = tool_schemas[name]
        # Must resolve and validate strictly inside this tool's own outputSchema.
        _assert_all_refs_resolvable(schema, schema)
        _validate(payload, schema, schema)
        return payload

    def test_all_eight_tool_success_outputs_validate_with_inlined_defs(self) -> None:
        st, tok_resp = self._http(
            "POST",
            "/api/eval/token",
            {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1000},
        )
        self.assertEqual(st, 201, tok_resp)
        token = tok_resp["token"]

        st_list, rpc_list = self._http("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, token=token)
        self.assertEqual(st_list, 200, rpc_list)
        tools = rpc_list["result"]["tools"]
        self.assertEqual({t["name"] for t in tools}, set(ALL_EIGHT))

        tool_schemas: dict[str, dict[str, Any]] = {}
        for t in tools:
            out_schema = t["outputSchema"]
            self.assertIsInstance(out_schema, dict)
            self.assertIn("$defs", out_schema, f"{t['name']}.outputSchema is missing inlined $defs")
            _assert_all_refs_resolvable(out_schema, out_schema)
            tool_schemas[t["name"]] = out_schema

        # 1. search_restaurants
        sr = self._call(token, tool_schemas, "search_restaurants", {"limit": 3})
        self.assertTrue(sr["results"])
        rest_id = sr["results"][0]["restaurant_id"]
        dish_id = sr["results"][0]["matching_dishes"][0]["dish_id"]

        # 2. get_menu
        gm = self._call(token, tool_schemas, "get_menu", {"restaurant_id": rest_id})
        self.assertEqual(gm["restaurant_id"], rest_id)

        # 3. add_to_cart
        atc = self._call(token, tool_schemas, "add_to_cart", {"dish_id": dish_id, "qty": 1})
        self.assertTrue(atc["cart"]["items"])

        # 4. view_cart
        vc = self._call(token, tool_schemas, "view_cart", {})
        self.assertTrue(vc["cart"]["items"])

        # 5. preview_order
        pv = self._call(token, tool_schemas, "preview_order", {})
        cid = pv["confirmation_id"]

        # 6. place_order
        po = self._call(token, tool_schemas, "place_order", {"confirmation_id": cid})
        oid = po["order"]["order_id"]
        self.assertEqual(po["order"]["status"], "PLACED")

        # 7. track_order
        tr = self._call(token, tool_schemas, "track_order", {"order_id": oid})
        self.assertEqual(tr["order_id"], oid)

        # 8. cancel_order
        co = self._call(token, tool_schemas, "cancel_order", {"order_id": oid, "reason": "Schema validation check"})
        self.assertEqual(co["order"]["status"], "CANCELLED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
