"""Authentication, session management, and eval token creation.

Implements the frozen contract in docs/contract.md:
- POST /api/eval/token creates a fresh is_eval=1 user with no password and
  returns strictly {"token": "tgy_eval_..."} (HTTP 201).
- Passwords use stdlib hashlib.scrypt with a random salt and hmac.compare_digest.
- Tokens are stored only as SHA-256 hashes in auth_tokens.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from api.errors import TwiggyError
from db.store import Database, new_uuid, utc_now_iso
from guardrails.reference_guardrails import (
    Profile,
    normalize_allergens,
    normalize_diet,
)

ALLOWED_DIETS = frozenset({"veg", "jain", "eggetarian", "nonveg"})
EVAL_TOKEN_TTL_DAYS = 30
SESSION_TOKEN_TTL_DAYS = 30


def _iso_after(days: int) -> str:
    dt = datetime.now(timezone.utc) + timedelta(days=days)
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str | None) -> bool:
    if not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3:
        return False
    try:
        salt = base64.b64decode(parts[1])
        expected = base64.b64decode(parts[2])
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=len(expected))
    except Exception:
        return False
    return hmac.compare_digest(actual, expected)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _validate_city(db: Database, city_raw: Any) -> str:
    cities = db.city_defaults()
    city_in = str(city_raw or "").strip()
    if not city_in:
        raise TwiggyError("INVALID_ARGUMENT", "City is required.", {"valid_cities": sorted(cities.keys())})
    # Case-insensitive match returning canonical city name.
    lookup = {c.lower(): c for c in cities}
    if city_in.lower() not in lookup:
        raise TwiggyError(
            "INVALID_ARGUMENT",
            f"Unknown city '{city_in}'. Must be one of: {', '.join(sorted(cities.keys()))}.",
            {"city": city_in, "valid_cities": sorted(cities.keys())},
        )
    return lookup[city_in.lower()]


def _validate_diet_strict(diet_raw: Any) -> str:
    if diet_raw is None or str(diet_raw).strip() == "":
        raise TwiggyError("INVALID_ARGUMENT", "Diet is required (veg, jain, eggetarian, or nonveg).")
    key = str(diet_raw).strip().lower().replace("_", "").replace("-", "").replace(" ", "")
    aliases = {
        "veg": "veg",
        "vegetarian": "veg",
        "jain": "jain",
        "eggetarian": "eggetarian",
        "eggitarian": "eggetarian",
        "nonveg": "nonveg",
        "nonvegetarian": "nonveg",
    }
    if key not in aliases:
        raise TwiggyError(
            "INVALID_ARGUMENT",
            f"Invalid diet '{diet_raw}'. Must be one of: veg, jain, eggetarian, nonveg.",
            {"diet": str(diet_raw)},
        )
    return aliases[key]


def _validate_budget(budget_raw: Any) -> int | None:
    if budget_raw is None or budget_raw == "":
        return None
    if isinstance(budget_raw, bool):
        raise TwiggyError("INVALID_ARGUMENT", "Budget must be a positive integer in rupees.")
    try:
        val = int(budget_raw)
        if float(budget_raw) != val or val <= 0:
            raise ValueError("not positive integer")
    except (ValueError, TypeError):
        raise TwiggyError("INVALID_ARGUMENT", "Budget must be a positive integer in rupees.", {"budget": budget_raw})
    return val


def _validate_allergens(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TwiggyError("INVALID_ARGUMENT", "allergens must be an array of strings.")
    return normalize_allergens([str(x) for x in raw])


def create_eval_token(db: Database, payload: dict[str, Any]) -> str:
    """Create a fresh eval user + token and return the plaintext bearer token.

    Frozen contract: always creates a new user row with is_eval=1 and no password.
    """
    if not isinstance(payload, dict):
        raise TwiggyError("INVALID_ARGUMENT", "Request body must be a JSON object.")

    diet = _validate_diet_strict(payload.get("diet", "veg"))
    allergens = _validate_allergens(payload.get("allergens"))
    city = _validate_city(db, payload.get("city"))
    budget = _validate_budget(payload.get("budget"))
    address_line = payload.get("address_line")
    if address_line is not None:
        address_line = str(address_line).strip()[:240] or None

    user_id = new_uuid()
    token_id = new_uuid()
    raw_token = f"tgy_eval_{secrets.token_hex(24)}"
    token_hash = hash_token(raw_token)
    now = utc_now_iso()
    expires_at = _iso_after(EVAL_TOKEN_TTL_DAYS)
    profile_snapshot = {
        "diet": diet,
        "allergens": allergens,
        "city": city,
        "budget": budget,
    }

    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, email, phone, password_hash, display_name, is_eval,
                diet, allergens, default_budget, address_line, city, lat, lng, created_at
            ) VALUES (?, NULL, NULL, NULL, ?, 1, ?, ?, ?, ?, ?, NULL, NULL, ?)
            """,
            (
                user_id,
                f"Eval User ({city})",
                diet,
                json.dumps(allergens),
                budget,
                address_line,
                city,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO auth_tokens (
                id, token_hash, user_id, kind, profile, created_at, expires_at
            ) VALUES (?, ?, ?, 'eval', ?, ?, ?)
            """,
            (token_id, token_hash, user_id, json.dumps(profile_snapshot), now, expires_at),
        )
    return raw_token


def signup(db: Database, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise TwiggyError("INVALID_ARGUMENT", "Request body must be a JSON object.")

    email = str(payload.get("email") or "").strip().lower()
    password = str(payload.get("password") or "")
    display_name = str(payload.get("display_name") or email.split("@")[0] or "Twiggy User").strip()[:80]
    if not email or "@" not in email or "." not in email.split("@")[-1]:
        raise TwiggyError("INVALID_ARGUMENT", "A valid email address is required.")
    if len(password) < 6:
        raise TwiggyError("INVALID_ARGUMENT", "Password must be at least 6 characters.")

    city = _validate_city(db, payload.get("city") or "Bengaluru")
    diet = _validate_diet_strict(payload.get("diet") or "veg")
    allergens = _validate_allergens(payload.get("allergens"))
    budget = _validate_budget(payload.get("budget") if "budget" in payload else payload.get("default_budget"))
    address_line = str(payload.get("address_line") or "").strip()[:240] or None

    lat = payload.get("lat")
    lng = payload.get("lng")
    if (lat is None) != (lng is None):
        raise TwiggyError("INVALID_ARGUMENT", "Both lat and lng must be provided together.")
    if lat is not None and lng is not None:
        lat, lng = float(lat), float(lng)

    existing = db.query_one("SELECT id FROM users WHERE LOWER(email) = ?", (email,))
    if existing:
        raise TwiggyError("INVALID_ARGUMENT", "An account with this email already exists.")

    user_id = new_uuid()
    token_id = new_uuid()
    raw_token = f"tgy_ses_{secrets.token_hex(24)}"
    now = utc_now_iso()
    expires_at = _iso_after(SESSION_TOKEN_TTL_DAYS)

    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO users (
                id, email, phone, password_hash, display_name, is_eval,
                diet, allergens, default_budget, address_line, city, lat, lng, created_at
            ) VALUES (?, ?, NULL, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id, email, hash_password(password), display_name,
                diet, json.dumps(allergens), budget, address_line, city, lat, lng, now,
            ),
        )
        conn.execute(
            """
            INSERT INTO auth_tokens (
                id, token_hash, user_id, kind, profile, created_at, expires_at
            ) VALUES (?, ?, ?, 'session', NULL, ?, ?)
            """,
            (token_id, hash_token(raw_token), user_id, now, expires_at),
        )

    user_row = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    return {"token": raw_token, "user": user_public(user_row, db.city_defaults())}


def login(db: Database, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise TwiggyError("INVALID_ARGUMENT", "Request body must be a JSON object.")
    email = str(payload.get("email") or "").strip().lower()
    password = str(payload.get("password") or "")
    if not email or not password:
        raise TwiggyError("UNAUTHENTICATED", "Email and password are required.")

    user_row = db.query_one("SELECT * FROM users WHERE LOWER(email) = ? AND is_eval = 0", (email,))
    if not user_row or not verify_password(password, user_row["password_hash"]):
        raise TwiggyError("UNAUTHENTICATED", "Invalid email or password.")

    token_id = new_uuid()
    raw_token = f"tgy_ses_{secrets.token_hex(24)}"
    now = utc_now_iso()
    expires_at = _iso_after(SESSION_TOKEN_TTL_DAYS)

    with db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO auth_tokens (
                id, token_hash, user_id, kind, profile, created_at, expires_at
            ) VALUES (?, ?, ?, 'session', NULL, ?, ?)
            """,
            (token_id, hash_token(raw_token), user_row["id"], now, expires_at),
        )

    return {"token": raw_token, "user": user_public(user_row, db.city_defaults())}


def logout(db: Database, auth_header: str | None) -> None:
    token = extract_bearer(auth_header)
    if not token:
        return
    with db.transaction() as conn:
        conn.execute(
            "UPDATE auth_tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (utc_now_iso(), hash_token(token)),
        )


def extract_bearer(auth_header: str | None) -> str | None:
    if not auth_header:
        return None
    parts = auth_header.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    tok = parts[1].strip()
    return tok or None


def resolve_bearer(db: Database, auth_header: str | None) -> dict[str, Any]:
    """Authenticate a bearer token and return the user row dict."""
    token = extract_bearer(auth_header)
    if not token:
        raise TwiggyError("UNAUTHENTICATED", "Missing Authorization: Bearer <token> header.")

    row = db.query_one(
        """
        SELECT t.id AS token_id, t.kind AS token_kind, t.expires_at, t.revoked_at,
               u.*
        FROM auth_tokens t
        JOIN users u ON u.id = t.user_id
        WHERE t.token_hash = ?
        """,
        (hash_token(token),),
    )
    if not row:
        raise TwiggyError("UNAUTHENTICATED", "Invalid bearer token.")
    if row["revoked_at"]:
        raise TwiggyError("UNAUTHENTICATED", "Bearer token has been revoked.")

    now = utc_now_iso()
    if row["expires_at"] <= now:
        raise TwiggyError("UNAUTHENTICATED", "Bearer token has expired.")

    # Best-effort last_used_at update; keep it lightweight.
    db.execute("UPDATE auth_tokens SET last_used_at = ? WHERE id = ?", (now, row["token_id"]))
    return dict(row)


def update_profile(db: Database, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise TwiggyError("INVALID_ARGUMENT", "Request body must be a JSON object.")

    current = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    if not current:
        raise TwiggyError("UNAUTHENTICATED", "User not found.")

    display_name = current["display_name"]
    if "display_name" in payload and payload["display_name"] is not None:
        display_name = str(payload["display_name"]).strip()[:80] or display_name

    diet = current["diet"]
    if "diet" in payload and payload["diet"] is not None:
        diet = _validate_diet_strict(payload["diet"])

    allergens = json.loads(current["allergens"] or "[]")
    if "allergens" in payload:
        allergens = _validate_allergens(payload["allergens"])

    city = current["city"]
    if "city" in payload and payload["city"] is not None:
        city = _validate_city(db, payload["city"])

    budget = current["default_budget"]
    if "budget" in payload or "default_budget" in payload:
        raw_b = payload.get("budget") if "budget" in payload else payload.get("default_budget")
        budget = _validate_budget(raw_b)

    address_line = current["address_line"]
    if "address_line" in payload:
        address_line = str(payload["address_line"] or "").strip()[:240] or None

    lat, lng = current["lat"], current["lng"]
    if "lat" in payload or "lng" in payload:
        new_lat, new_lng = payload.get("lat"), payload.get("lng")
        if new_lat is None and new_lng is None:
            lat, lng = None, None
        elif new_lat is None or new_lng is None:
            raise TwiggyError("INVALID_ARGUMENT", "Both lat and lng must be provided together.")
        else:
            lat, lng = float(new_lat), float(new_lng)

    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE users
            SET display_name = ?, diet = ?, allergens = ?, default_budget = ?,
                address_line = ?, city = ?, lat = ?, lng = ?
            WHERE id = ?
            """,
            (display_name, diet, json.dumps(allergens), budget, address_line, city, lat, lng, user_id),
        )
    updated = db.query_one("SELECT * FROM users WHERE id = ?", (user_id,))
    return user_public(updated, db.city_defaults())


def user_to_profile(user_row: dict[str, Any] | Any, city_defaults: dict[str, dict[str, Any]]) -> Profile:
    city = user_row["city"]
    lat = user_row["lat"]
    lng = user_row["lng"]
    if (lat is None or lng is None) and city in city_defaults:
        lat = city_defaults[city]["lat"]
        lng = city_defaults[city]["lng"]
    allergens = user_row["allergens"]
    if isinstance(allergens, str):
        allergens = json.loads(allergens or "[]")
    address_line = user_row["address_line"]
    if not address_line:
        label = city_defaults[city]["label"] if city in city_defaults else f"{city} (default drop point)"
        address_line = f"{label}"
    return Profile(
        diet=normalize_diet(user_row["diet"]),
        allergens=tuple(normalize_allergens(allergens)),
        city=city,
        budget=int(user_row["default_budget"]) if user_row["default_budget"] is not None else None,
        lat=float(lat) if lat is not None else None,
        lng=float(lng) if lng is not None else None,
        address_line=address_line,
    )


def user_public(user_row: dict[str, Any] | Any, city_defaults: dict[str, dict[str, Any]]) -> dict[str, Any]:
    allergens = user_row["allergens"]
    if isinstance(allergens, str):
        allergens = json.loads(allergens or "[]")
    city = user_row["city"]
    label = city_defaults[city]["label"] if city in city_defaults else city
    return {
        "id": user_row["id"],
        "email": user_row["email"],
        "display_name": user_row["display_name"] or user_row["email"] or "Twiggy User",
        "is_eval": bool(user_row["is_eval"]),
        "diet": user_row["diet"],
        "allergens": allergens,
        "default_budget": user_row["default_budget"],
        "address_line": user_row["address_line"] or f"{label}",
        "city": city,
        "lat": user_row["lat"],
        "lng": user_row["lng"],
    }
