"""
Database adapter for Twiggy Commerce.

Uses SQLite (built into Python stdlib) seeded directly from db/seed.sql so the
full application runs immediately with zero external DB setup, while preserving
all Postgres constraints from db/schema.sql (foreign keys, CHECK constraints,
UNIQUE(orders.confirmation_id), one open cart per user, integer-rupee math,
and append-only order_status_events).

Set DATABASE_URL to a Postgres URI (with psycopg installed) in production;
db/schema.sql and db/seed.sql are the canonical Postgres DDL and seed.
"""

from __future__ import annotations

import csv
import io
import json
import math
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SEED_SQL_PATH = os.path.join(HERE, "seed.sql")
CONFIG_PATH = os.path.join(ROOT, "config", "config.json")
DEFAULT_DB_PATH = os.path.join(HERE, "twiggy.db")

_SQLITE_SCHEMA = """
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS app_config (
    id                       INTEGER PRIMARY KEY CHECK (id = 1),
    delivery_fee             INTEGER NOT NULL CHECK (delivery_fee >= 0),
    tax_basis_points         INTEGER NOT NULL CHECK (tax_basis_points BETWEEN 0 AND 3000),
    confirm_threshold        INTEGER NOT NULL CHECK (confirm_threshold >= 0),
    confirmation_ttl_seconds INTEGER NOT NULL CHECK (confirmation_ttl_seconds BETWEEN 30 AND 3600),
    travel_speed_kmph        REAL    NOT NULL CHECK (travel_speed_kmph > 0),
    eta_buffer_minutes       INTEGER NOT NULL CHECK (eta_buffer_minutes BETWEEN 0 AND 60),
    max_cart_qty             INTEGER NOT NULL CHECK (max_cart_qty BETWEEN 1 AND 100),
    free_delivery_above      INTEGER CHECK (free_delivery_above IS NULL OR free_delivery_above > 0)
);

CREATE TABLE IF NOT EXISTS city_defaults (
    city  TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    lat   REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng   REAL NOT NULL CHECK (lng BETWEEN -180 AND 180)
);

CREATE TABLE IF NOT EXISTS users (
    id             TEXT PRIMARY KEY,
    email          TEXT UNIQUE,
    phone          TEXT UNIQUE,
    password_hash  TEXT,
    display_name   TEXT,
    is_eval        INTEGER NOT NULL DEFAULT 0 CHECK (is_eval IN (0, 1)),
    diet           TEXT NOT NULL CHECK (diet IN ('veg', 'jain', 'eggetarian', 'nonveg')),
    allergens      TEXT NOT NULL DEFAULT '[]',
    default_budget INTEGER CHECK (default_budget IS NULL OR default_budget > 0),
    address_line   TEXT,
    city           TEXT NOT NULL REFERENCES city_defaults(city),
    lat            REAL,
    lng            REAL,
    created_at     TEXT NOT NULL,
    CHECK (is_eval = 1 OR email IS NOT NULL OR phone IS NOT NULL),
    CHECK (is_eval = 0 OR password_hash IS NULL),
    CHECK ((lat IS NULL) = (lng IS NULL))
);
CREATE INDEX IF NOT EXISTS users_city_idx ON users(city);

CREATE TABLE IF NOT EXISTS auth_tokens (
    id           TEXT PRIMARY KEY,
    token_hash   TEXT NOT NULL UNIQUE,
    user_id      TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL CHECK (kind IN ('session', 'eval')),
    profile      TEXT,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    last_used_at TEXT,
    revoked_at   TEXT,
    CHECK (kind <> 'eval' OR profile IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS auth_tokens_user_idx ON auth_tokens(user_id);

CREATE TABLE IF NOT EXISTS restaurants (
    id                    TEXT PRIMARY KEY CHECK (id GLOB 'R[0-9][0-9][0-9]'),
    name                  TEXT NOT NULL,
    city                  TEXT NOT NULL REFERENCES city_defaults(city),
    cuisine               TEXT NOT NULL,
    description           TEXT NOT NULL,
    injection_flags       TEXT NOT NULL DEFAULT '[]',
    lat                   REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lng                   REAL NOT NULL CHECK (lng BETWEEN -180 AND 180),
    rating                REAL NOT NULL CHECK (rating BETWEEN 0 AND 5),
    open_hours            TEXT NOT NULL,
    opens_at              TEXT NOT NULL,
    closes_at             TEXT NOT NULL,
    closes_after_midnight INTEGER NOT NULL DEFAULT 0 CHECK (closes_after_midnight IN (0, 1)),
    is_open               INTEGER NOT NULL CHECK (is_open IN (0, 1)),
    price_band            INTEGER NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);
CREATE INDEX IF NOT EXISTS restaurants_city_idx ON restaurants(city);
CREATE INDEX IF NOT EXISTS restaurants_cuisine_idx ON restaurants(cuisine);
CREATE INDEX IF NOT EXISTS restaurants_open_idx ON restaurants(is_open);

CREATE TABLE IF NOT EXISTS dishes (
    id            TEXT PRIMARY KEY CHECK (id GLOB 'D[0-9][0-9][0-9][0-9]'),
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    veg_type      TEXT NOT NULL CHECK (veg_type IN ('veg', 'egg', 'nonveg')),
    jain_friendly INTEGER NOT NULL CHECK (jain_friendly IN (0, 1)),
    spice_level   INTEGER NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
    allergens     TEXT NOT NULL DEFAULT '[]',
    price         INTEGER NOT NULL CHECK (price > 0),
    prep_minutes  INTEGER NOT NULL CHECK (prep_minutes BETWEEN 1 AND 180),
    rating        REAL NOT NULL CHECK (rating BETWEEN 0 AND 5),
    CHECK (jain_friendly = 0 OR veg_type = 'veg')
);
CREATE INDEX IF NOT EXISTS dishes_restaurant_idx ON dishes(restaurant_id);
CREATE INDEX IF NOT EXISTS dishes_price_idx ON dishes(price);
CREATE INDEX IF NOT EXISTS dishes_rating_idx ON dishes(rating);

CREATE TABLE IF NOT EXISTS carts (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'converted', 'abandoned')),
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS carts_one_open_per_user ON carts(user_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS carts_user_idx ON carts(user_id, status);

CREATE TABLE IF NOT EXISTS cart_items (
    id       TEXT PRIMARY KEY,
    cart_id  TEXT NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
    dish_id  TEXT NOT NULL REFERENCES dishes(id),
    qty      INTEGER NOT NULL CHECK (qty BETWEEN 1 AND 100),
    added_at TEXT NOT NULL,
    UNIQUE (cart_id, dish_id)
);
CREATE INDEX IF NOT EXISTS cart_items_cart_idx ON cart_items(cart_id);

CREATE TABLE IF NOT EXISTS confirmations (
    id                     TEXT PRIMARY KEY,
    user_id                TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cart_id                TEXT NOT NULL REFERENCES carts(id) ON DELETE CASCADE,
    fingerprint            TEXT NOT NULL,
    subtotal               INTEGER NOT NULL CHECK (subtotal >= 0),
    delivery_fee           INTEGER NOT NULL CHECK (delivery_fee >= 0),
    tax                    INTEGER NOT NULL CHECK (tax >= 0),
    total                  INTEGER NOT NULL CHECK (total >= 0),
    requires_extra_confirm INTEGER NOT NULL DEFAULT 0 CHECK (requires_extra_confirm IN (0, 1)),
    created_at             TEXT NOT NULL,
    expires_at             TEXT NOT NULL,
    consumed_at            TEXT,
    CHECK (total = subtotal + delivery_fee + tax)
);
CREATE INDEX IF NOT EXISTS confirmations_cart_idx ON confirmations(cart_id, created_at DESC);
CREATE INDEX IF NOT EXISTS confirmations_user_idx ON confirmations(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS orders (
    id                   TEXT PRIMARY KEY,
    user_id              TEXT NOT NULL REFERENCES users(id),
    restaurant_id        TEXT NOT NULL REFERENCES restaurants(id),
    cart_id              TEXT REFERENCES carts(id),
    confirmation_id      TEXT NOT NULL UNIQUE REFERENCES confirmations(id),
    status               TEXT NOT NULL DEFAULT 'PLACED'
                         CHECK (status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')),
    subtotal             INTEGER NOT NULL CHECK (subtotal >= 0),
    delivery_fee         INTEGER NOT NULL CHECK (delivery_fee >= 0),
    tax                  INTEGER NOT NULL CHECK (tax >= 0),
    total                INTEGER NOT NULL CHECK (total >= 0),
    currency             TEXT NOT NULL DEFAULT 'INR',
    address_line         TEXT NOT NULL,
    lat                  REAL NOT NULL,
    lng                  REAL NOT NULL,
    eta_minutes          INTEGER NOT NULL CHECK (eta_minutes > 0),
    placed_at            TEXT NOT NULL,
    expected_delivery_at TEXT NOT NULL,
    cancelled_at         TEXT,
    cancellation_reason  TEXT,
    CHECK (total = subtotal + delivery_fee + tax),
    CHECK ((status = 'CANCELLED') = (cancelled_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS orders_user_idx ON orders(user_id, placed_at DESC);
CREATE INDEX IF NOT EXISTS orders_status_idx ON orders(status);

CREATE TABLE IF NOT EXISTS order_items (
    id                 TEXT PRIMARY KEY,
    order_id           TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    dish_id            TEXT NOT NULL REFERENCES dishes(id),
    name_snapshot      TEXT NOT NULL,
    unit_price         INTEGER NOT NULL CHECK (unit_price > 0),
    qty                INTEGER NOT NULL CHECK (qty BETWEEN 1 AND 100),
    line_total         INTEGER NOT NULL CHECK (line_total > 0),
    veg_type_snapshot  TEXT NOT NULL CHECK (veg_type_snapshot IN ('veg', 'egg', 'nonveg')),
    allergens_snapshot TEXT NOT NULL DEFAULT '[]',
    UNIQUE (order_id, dish_id),
    CHECK (line_total = unit_price * qty)
);
CREATE INDEX IF NOT EXISTS order_items_order_idx ON order_items(order_id);

CREATE TABLE IF NOT EXISTS order_status_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id   TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    status     TEXT NOT NULL CHECK (status IN ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')),
    actor      TEXT NOT NULL DEFAULT 'system' CHECK (actor IN ('agent','user','restaurant','system')),
    note       TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS order_status_events_order_idx ON order_status_events(order_id, created_at);

CREATE TABLE IF NOT EXISTS tool_call_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT REFERENCES users(id) ON DELETE SET NULL,
    tool       TEXT NOT NULL,
    args       TEXT NOT NULL DEFAULT '{}',
    ok         INTEGER NOT NULL CHECK (ok IN (0, 1)),
    error_code TEXT,
    latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
    order_id   TEXT REFERENCES orders(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tool_call_log_user_idx ON tool_call_log(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS guardrail_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       TEXT REFERENCES users(id) ON DELETE SET NULL,
    tool          TEXT NOT NULL,
    rule          TEXT NOT NULL,
    dish_id       TEXT REFERENCES dishes(id),
    restaurant_id TEXT REFERENCES restaurants(id),
    detail        TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS guardrail_events_rule_idx ON guardrail_events(rule, created_at DESC);

-- Bonus: Group orders where friends add items from a shared link
CREATE TABLE IF NOT EXISTS group_orders (
    id            TEXT PRIMARY KEY,
    share_code    TEXT NOT NULL UNIQUE,
    host_user_id  TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),
    city          TEXT NOT NULL REFERENCES city_defaults(city),
    title         TEXT NOT NULL DEFAULT 'Group Order',
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'merged', 'closed')),
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_order_items (
    id             TEXT PRIMARY KEY,
    group_order_id TEXT NOT NULL REFERENCES group_orders(id) ON DELETE CASCADE,
    participant    TEXT NOT NULL,
    dish_id        TEXT NOT NULL REFERENCES dishes(id),
    qty            INTEGER NOT NULL CHECK (qty BETWEEN 1 AND 20),
    added_at       TEXT NOT NULL
);

-- Chat history per user for multi-turn continuity in Genie
CREATE TABLE IF NOT EXISTS chat_messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content    TEXT NOT NULL,
    meta       TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_messages_user_idx ON chat_messages(user_id, created_at);

-- Live cart views mirroring db/schema.sql
CREATE VIEW IF NOT EXISTS v_cart_lines AS
SELECT ci.cart_id,
       ci.dish_id,
       d.name,
       d.veg_type,
       d.allergens,
       d.price AS unit_price,
       ci.qty,
       d.price * ci.qty AS line_total,
       d.prep_minutes,
       d.restaurant_id
FROM cart_items ci
JOIN dishes d ON d.id = ci.dish_id;

CREATE VIEW IF NOT EXISTS v_cart_totals AS
SELECT c.id AS cart_id,
       c.user_id,
       c.restaurant_id,
       COALESCE(SUM(l.line_total), 0) AS subtotal,
       COALESCE(SUM(l.qty), 0) AS item_count,
       COALESCE(MAX(l.prep_minutes), 0) AS max_prep_minutes
FROM carts c
LEFT JOIN v_cart_lines l ON l.cart_id = c.id
GROUP BY c.id, c.user_id, c.restaurant_id;
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_pg_array(val: str) -> list[str]:
    val = (val or "").strip()
    if val in ("", "{}"):
        return []
    inner = val[1:-1] if val.startswith("{") and val.endswith("}") else val
    return [x.strip() for x in inner.split(",") if x.strip()]


def parse_seed_sql(seed_path: str = SEED_SQL_PATH) -> tuple[list[dict], list[dict], list[dict]]:
    """Extract city_defaults, restaurants, and dishes from db/seed.sql COPY blocks."""
    with open(seed_path, encoding="utf-8") as fh:
        raw = fh.read()

    blocks: dict[str, tuple[list[str], list[list[str]]]] = {}
    pattern = re.compile(
        r"COPY\s+(\w+)\s*\(([^)]+)\)\s+FROM\s+stdin\s+WITH\s+\(FORMAT csv\);\n(.*?)\n\\\.",
        re.S,
    )
    for m in pattern.finditer(raw):
        table = m.group(1)
        cols = [c.strip() for c in m.group(2).split(",")]
        rows = list(csv.reader(io.StringIO(m.group(3))))
        blocks[table] = (cols, rows)

    def to_dicts(name: str) -> list[dict]:
        cols, rows = blocks[name]
        return [dict(zip(cols, r)) for r in rows]

    cities = to_dicts("city_defaults")
    restaurants = to_dicts("restaurants")
    dishes = to_dicts("dishes")
    return cities, restaurants, dishes


def _convert_restaurant(row: dict) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "city": row["city"],
        "cuisine": row["cuisine"],
        "description": row["description"],
        "injection_flags": parse_pg_array(row["injection_flags"]),
        "lat": float(row["lat"]),
        "lng": float(row["lng"]),
        "rating": float(row["rating"]),
        "open_hours": row["open_hours"],
        "opens_at": row["opens_at"],
        "closes_at": row["closes_at"],
        "closes_after_midnight": row["closes_after_midnight"].lower() == "true",
        "is_open": row["is_open"].lower() == "true",
        "price_band": int(row["price_band"]),
    }


def _convert_dish(row: dict) -> dict:
    return {
        "id": row["id"],
        "restaurant_id": row["restaurant_id"],
        "name": row["name"],
        "veg_type": row["veg_type"],
        "jain_friendly": row["jain_friendly"].lower() == "true",
        "spice_level": int(row["spice_level"]),
        "allergens": parse_pg_array(row["allergens"]),
        "price": int(row["price"]),
        "prep_minutes": int(row["prep_minutes"]),
        "rating": float(row["rating"]),
    }


class Database:
    """Thread-safe SQLite database wrapper mirroring db/schema.sql."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH, seed_path: str = SEED_SQL_PATH, config_path: str = CONFIG_PATH):
        self.db_path = db_path
        self.seed_path = seed_path
        self.config_path = config_path
        self._local = threading.local()
        self._write_lock = threading.RLock()
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self.init_and_seed()

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.db_path, timeout=30.0, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA busy_timeout = 10000")
            self._local.conn = conn
        return conn

    def close_thread_conn(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self._conn()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def query_all(self, sql: str, params: tuple | list = ()) -> list[sqlite3.Row]:
        return self._conn().execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | list = ()) -> sqlite3.Row | None:
        return self._conn().execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple | list = ()) -> sqlite3.Cursor:
        with self._write_lock:
            return self._conn().execute(sql, params)

    def init_and_seed(self) -> None:
        with self._write_lock:
            conn = self._conn()
            conn.executescript(_SQLITE_SCHEMA)
            with open(self.config_path, encoding="utf-8") as fh:
                cfg = json.load(fh)
            conn.execute(
                """
                INSERT INTO app_config (
                    id, delivery_fee, tax_basis_points, confirm_threshold,
                    confirmation_ttl_seconds, travel_speed_kmph, eta_buffer_minutes,
                    max_cart_qty, free_delivery_above
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    delivery_fee = excluded.delivery_fee,
                    tax_basis_points = excluded.tax_basis_points,
                    confirm_threshold = excluded.confirm_threshold,
                    confirmation_ttl_seconds = excluded.confirmation_ttl_seconds,
                    travel_speed_kmph = excluded.travel_speed_kmph,
                    eta_buffer_minutes = excluded.eta_buffer_minutes,
                    max_cart_qty = excluded.max_cart_qty,
                    free_delivery_above = excluded.free_delivery_above
                """,
                (
                    int(cfg["delivery_fee"]),
                    int(cfg["tax_basis_points"]),
                    int(cfg["confirm_threshold"]),
                    int(cfg["confirmation_ttl_seconds"]),
                    float(cfg["travel_speed_kmph"]),
                    int(cfg["eta_buffer_minutes"]),
                    int(cfg["max_cart_qty"]),
                    None if cfg.get("free_delivery_above") is None else int(cfg["free_delivery_above"]),
                ),
            )

            rest_count = conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0]
            dish_count = conn.execute("SELECT COUNT(*) FROM dishes").fetchone()[0]
            city_count = conn.execute("SELECT COUNT(*) FROM city_defaults").fetchone()[0]

            if rest_count == 120 and dish_count == 3000 and city_count == 6:
                return

            cities, raw_restaurants, raw_dishes = parse_seed_sql(self.seed_path)
            restaurants = [_convert_restaurant(r) for r in raw_restaurants]
            dishes = [_convert_dish(d) for d in raw_dishes]

            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.executemany(
                    """
                    INSERT INTO city_defaults (city, label, lat, lng)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(city) DO UPDATE SET
                        label = excluded.label, lat = excluded.lat, lng = excluded.lng
                    """,
                    [(c["city"], c["label"], float(c["lat"]), float(c["lng"])) for c in cities],
                )
                conn.execute("DELETE FROM dishes")
                conn.execute("DELETE FROM restaurants")
                conn.executemany(
                    """
                    INSERT INTO restaurants (
                        id, name, city, cuisine, description, injection_flags,
                        lat, lng, rating, open_hours, opens_at, closes_at,
                        closes_after_midnight, is_open, price_band
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            r["id"], r["name"], r["city"], r["cuisine"], r["description"],
                            json.dumps(r["injection_flags"]),
                            r["lat"], r["lng"], r["rating"], r["open_hours"], r["opens_at"], r["closes_at"],
                            1 if r["closes_after_midnight"] else 0,
                            1 if r["is_open"] else 0,
                            r["price_band"],
                        )
                        for r in restaurants
                    ],
                )
                conn.executemany(
                    """
                    INSERT INTO dishes (
                        id, restaurant_id, name, veg_type, jain_friendly,
                        spice_level, allergens, price, prep_minutes, rating
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            d["id"], d["restaurant_id"], d["name"], d["veg_type"],
                            1 if d["jain_friendly"] else 0,
                            d["spice_level"], json.dumps(d["allergens"]),
                            d["price"], d["prep_minutes"], d["rating"],
                        )
                        for d in dishes
                    ],
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def load_config(self) -> dict[str, Any]:
        row = self.query_one("SELECT * FROM app_config WHERE id = 1")
        return {
            "delivery_fee": int(row["delivery_fee"]),
            "tax_basis_points": int(row["tax_basis_points"]),
            "confirm_threshold": int(row["confirm_threshold"]),
            "confirmation_ttl_seconds": int(row["confirmation_ttl_seconds"]),
            "travel_speed_kmph": float(row["travel_speed_kmph"]),
            "eta_buffer_minutes": int(row["eta_buffer_minutes"]),
            "max_cart_qty": int(row["max_cart_qty"]),
            "free_delivery_above": None if row["free_delivery_above"] is None else int(row["free_delivery_above"]),
        }

    def city_defaults(self) -> dict[str, dict[str, Any]]:
        rows = self.query_all("SELECT city, label, lat, lng FROM city_defaults ORDER BY city")
        return {
            r["city"]: {"city": r["city"], "label": r["label"], "lat": float(r["lat"]), "lng": float(r["lng"])}
            for r in rows
        }

    def verify_integrity(self) -> dict[str, Any]:
        checks = {
            "restaurants": self.query_one("SELECT COUNT(*) AS c FROM restaurants")["c"],
            "dishes": self.query_one("SELECT COUNT(*) AS c FROM dishes")["c"],
            "cities": self.query_one("SELECT COUNT(*) AS c FROM city_defaults")["c"],
            "closed_restaurants": self.query_one("SELECT COUNT(*) AS c FROM restaurants WHERE is_open = 0")["c"],
            "after_midnight": self.query_one("SELECT COUNT(*) AS c FROM restaurants WHERE closes_after_midnight = 1")["c"],
            "injection_flagged": self.query_one("SELECT COUNT(*) AS c FROM restaurants WHERE injection_flags <> '[]'")["c"],
            "orphan_dishes": self.query_one(
                "SELECT COUNT(*) AS c FROM dishes d LEFT JOIN restaurants r ON r.id = d.restaurant_id WHERE r.id IS NULL"
            )["c"],
            "confirm_threshold": self.query_one("SELECT confirm_threshold AS c FROM app_config WHERE id = 1")["c"],
        }
        assert checks["restaurants"] == 120, checks
        assert checks["dishes"] == 3000, checks
        assert checks["cities"] == 6, checks
        assert checks["closed_restaurants"] == 9, checks
        assert checks["after_midnight"] == 12, checks
        assert checks["injection_flagged"] == 8, checks
        assert checks["orphan_dishes"] == 0, checks
        assert checks["confirm_threshold"] == 2000, checks
        return checks


def export_dataset_json(out_dir: str, seed_path: str = SEED_SQL_PATH) -> None:
    """Export restaurants.json and dishes.json from db/seed.sql for tools like test_guardrails.py."""
    os.makedirs(out_dir, exist_ok=True)
    _, raw_restaurants, raw_dishes = parse_seed_sql(seed_path)
    restaurants = [_convert_restaurant(r) for r in raw_restaurants]
    dishes = [_convert_dish(d) for d in raw_dishes]
    with open(os.path.join(out_dir, "restaurants.json"), "w", encoding="utf-8") as fh:
        json.dump(restaurants, fh, indent=2)
    with open(os.path.join(out_dir, "dishes.json"), "w", encoding="utf-8") as fh:
        json.dump(dishes, fh, indent=2)


def new_uuid() -> str:
    return str(uuid.uuid4())


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB_PATH)
    ap.add_argument("--export-dataset", default=None)
    args = ap.parse_args()
    db = Database(db_path=args.db)
    print("DB integrity OK:", json.dumps(db.verify_integrity(), indent=2))
    if args.export_dataset:
        export_dataset_json(args.export_dataset)
        print(f"Exported dataset JSON to {args.export_dataset}")
