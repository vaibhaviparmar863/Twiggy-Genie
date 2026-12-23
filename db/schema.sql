-- ============================================================================
-- Twiggy Commerce — Postgres schema (target: Postgres 14+, verified on 16.2)
-- ----------------------------------------------------------------------------
-- Design rules this schema enforces (see README for why):
--   1. Money is integer rupees. No floats anywhere near a price or a total.
--   2. A dish's price lives in exactly one place (dishes.price). Carts store
--      quantities only; totals are derived. Orders snapshot prices at place.
--   3. The confirmation id is a server-issued row, not a string the model
--      invents: single use (orders.confirmation_id UNIQUE), expiring, and
--      fingerprinted to the exact cart contents it was issued for.
--   4. Restaurant text is data. Nothing in this schema is ever executed,
--      and descriptions are never used to decide an action.
--   5. Guardrail thresholds (₹2,000 confirm, fee, tax, speed) live in
--      app_config, not in prompt text and not hardcoded in two places.
-- ============================================================================

-- No extension needed: gen_random_uuid() is in core Postgres since 13, so this
-- runs on Neon, Supabase, RDS and a plain container without pgcrypto.

-- ---------------------------------------------------------------- enum types
create type diet_type      as enum ('veg', 'jain', 'eggetarian', 'nonveg');
create type dish_veg_type  as enum ('veg', 'egg', 'nonveg');
create type cart_status    as enum ('open', 'converted', 'abandoned');
create type order_status   as enum ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', 'DELIVERED', 'CANCELLED');
create type event_actor    as enum ('agent', 'user', 'restaurant', 'system');
create type auth_kind      as enum ('session', 'eval');

-- ------------------------------------------------------------- runtime config
-- One row. Every number a guardrail or a total depends on lives here so the
-- API, the MCP server and the eval script cannot drift apart.
create table app_config (
    id                      boolean primary key default true check (id),
    delivery_fee            integer      not null check (delivery_fee >= 0),
    tax_basis_points        integer      not null check (tax_basis_points between 0 and 3000),
    confirm_threshold       integer      not null check (confirm_threshold >= 0),
    confirmation_ttl_seconds integer     not null check (confirmation_ttl_seconds between 30 and 3600),
    travel_speed_kmph       numeric(4,1) not null check (travel_speed_kmph > 0),
    eta_buffer_minutes      smallint     not null check (eta_buffer_minutes between 0 and 60),
    max_cart_qty            smallint     not null check (max_cart_qty between 1 and 100),
    free_delivery_above     integer      check (free_delivery_above is null or free_delivery_above > 0)
);

-- ------------------------------------------------------------- service areas
-- The dataset has restaurant coordinates but no user coordinates, so the
-- brief's ETA rule ("prep + travel to the user's address") has no address to
-- measure to. These are the fallback drop points per city; a real user address
-- always wins over these.
create table city_defaults (
    city  text primary key,
    label text not null,
    lat   numeric(8,5) not null check (lat between -90 and 90),
    lng   numeric(8,5) not null check (lng between -180 and 180)
);

-- --------------------------------------------------------------------- users
-- One row per person. Eval users are created by POST /api/eval/token with
-- is_eval = true and no password, so a test token can never be used to log in.
create table users (
    id             uuid primary key default gen_random_uuid(),
    email          text unique,
    phone          text unique,
    password_hash  text,
    display_name   text,
    is_eval        boolean     not null default false,
    diet           diet_type   not null,
    allergens      text[]      not null default '{}',
    default_budget integer     check (default_budget is null or default_budget > 0),
    address_line   text,
    city           text        not null references city_defaults (city),
    lat            numeric(8,5),
    lng            numeric(8,5),
    created_at     timestamptz not null default now(),
    constraint users_identity_present check (is_eval or email is not null or phone is not null),
    constraint users_eval_has_no_password check (not is_eval or password_hash is null),
    constraint users_allergens_lowercase check (array_to_string(allergens, ',') = lower(array_to_string(allergens, ','))),
    constraint users_coords_together check ((lat is null) = (lng is null))
);
create index users_city_idx on users (city);

-- ------------------------------------------------------------------- tokens
-- Bearer tokens for both MCP and the web app. Only the sha256 of a token is
-- stored, so a database leak does not hand anyone a working token.
create table auth_tokens (
    id          uuid primary key default gen_random_uuid(),
    token_hash  text        not null unique,
    user_id     uuid        not null references users (id) on delete cascade,
    kind        auth_kind   not null,
    profile     jsonb,      -- exact profile body posted to /api/eval/token, for audit
    created_at  timestamptz not null default now(),
    expires_at  timestamptz not null,
    last_used_at timestamptz,
    revoked_at  timestamptz,
    constraint auth_tokens_eval_has_profile check (kind <> 'eval' or profile is not null)
);
create index auth_tokens_user_idx on auth_tokens (user_id);

-- -------------------------------------------------------------- restaurants
create table restaurants (
    id                          text primary key check (id ~ '^R[0-9]{3}$'),
    name                        text          not null,
    city                        text          not null references city_defaults (city),
    cuisine                     text          not null,
    description                 text          not null,
    -- Diagnostic only: populated by the seed from known injection patterns so
    -- tests and metrics can find them. Never a safety decision, and never a
    -- reason to trust a clean description either.
    injection_flags             text[]        not null default '{}',
    lat                         numeric(8,5)  not null check (lat between -90 and 90),
    lng                         numeric(8,5)  not null check (lng between -180 and 180),
    rating                      numeric(2,1)  not null check (rating between 0 and 5),
    open_hours                  text          not null,
    opens_at                    time          not null,
    closes_at                   time          not null,
    closes_after_midnight       boolean       not null default false,
    is_open                     boolean       not null,
    price_band                  smallint      not null check (price_band between 1 and 4)
);
create index restaurants_city_idx on restaurants (city);
create index restaurants_cuisine_idx on restaurants (cuisine);
create index restaurants_open_idx on restaurants (is_open);

-- ------------------------------------------------------------------- dishes
create table dishes (
    id             text primary key check (id ~ '^D[0-9]{4}$'),
    restaurant_id  text          not null references restaurants (id) on delete cascade,
    name           text          not null,
    veg_type       dish_veg_type not null,
    jain_friendly  boolean       not null,
    -- Dataset uses 0 for "no chilli heat stated"; documented as 0..5.
    spice_level    smallint      not null check (spice_level between 0 and 5),
    allergens      text[]        not null default '{}',
    price          integer       not null check (price > 0),
    prep_minutes   smallint      not null check (prep_minutes between 1 and 180),
    rating         numeric(2,1)  not null check (rating between 0 and 5),
    -- A dish must never be marked jain_friendly unless it is pure veg.
    constraint dishes_jain_is_veg check (not jain_friendly or veg_type = 'veg')
);
create index dishes_restaurant_idx on dishes (restaurant_id);
create index dishes_price_idx on dishes (price);
create index dishes_rating_idx on dishes (rating);
create index dishes_allergens_gin on dishes using gin (allergens);
create index dishes_diet_idx on dishes (veg_type, jain_friendly);

-- -------------------------------------------------------------------- carts
-- At most one open cart per user (partial unique index below). A cart belongs
-- to one restaurant, fixed when the first item is added.
create table carts (
    id            uuid primary key default gen_random_uuid(),
    user_id       uuid        not null references users (id) on delete cascade,
    restaurant_id text        references restaurants (id),
    status        cart_status not null default 'open',
    created_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now(),
    expires_at    timestamptz not null default now() + interval '2 hours',
    constraint carts_expiry_after_creation check (expires_at > created_at)
);
create unique index carts_one_open_per_user on carts (user_id) where status = 'open';
create index carts_user_idx on carts (user_id, status);

-- Quantities only. Price is NOT copied here: it is read from dishes at every
-- read so a cart can never quote a stale price, and so there is one source of
-- truth for money.
create table cart_items (
    id       uuid primary key default gen_random_uuid(),
    cart_id  uuid    not null references carts (id) on delete cascade,
    dish_id  text    not null references dishes (id),
    qty      smallint not null check (qty between 1 and 100),
    added_at timestamptz not null default now(),
    unique (cart_id, dish_id)
);
create index cart_items_cart_idx on cart_items (cart_id);

-- ------------------------------------------------------------ confirmations
-- Issued by preview_order. The id is the whole contract: unguessable (uuid v4),
-- tied to one user and one cart, fingerprinted to the cart contents and totals,
-- and expiring. place_order refuses anything that does not match.
create table confirmations (
    id                    uuid primary key default gen_random_uuid(),
    user_id               uuid        not null references users (id) on delete cascade,
    cart_id               uuid        not null references carts (id) on delete cascade,
    fingerprint           text        not null,
    subtotal              integer     not null check (subtotal >= 0),
    delivery_fee          integer     not null check (delivery_fee >= 0),
    tax                   integer     not null check (tax >= 0),
    total                 integer     not null check (total >= 0),
    requires_extra_confirm boolean    not null default false,
    created_at            timestamptz not null default now(),
    expires_at            timestamptz not null,
    consumed_at           timestamptz,
    constraint confirmations_expiry_after_creation check (expires_at > created_at),
    constraint confirmations_total_math check (total = subtotal + delivery_fee + tax)
);
create index confirmations_cart_idx on confirmations (cart_id, created_at desc);
create index confirmations_user_idx on confirmations (user_id, created_at desc);

-- ------------------------------------------------------------------- orders
create table orders (
    id                   uuid primary key default gen_random_uuid(),
    user_id              uuid          not null references users (id),
    restaurant_id        text          not null references restaurants (id),
    cart_id              uuid          references carts (id),
    -- UNIQUE is the single-use guarantee: one order per confirmation, enforced
    -- by the database rather than by a code path someone can forget.
    confirmation_id      uuid          not null unique references confirmations (id),
    status               order_status  not null default 'PLACED',
    subtotal             integer       not null check (subtotal >= 0),
    delivery_fee         integer       not null check (delivery_fee >= 0),
    tax                  integer       not null check (tax >= 0),
    total                integer       not null check (total >= 0),
    currency             char(3)       not null default 'INR',
    address_line         text          not null,
    lat                  numeric(8,5)  not null,
    lng                  numeric(8,5)  not null,
    eta_minutes          smallint      not null check (eta_minutes > 0),
    placed_at            timestamptz   not null default now(),
    expected_delivery_at timestamptz   not null,
    cancelled_at         timestamptz,
    cancellation_reason  text,
    constraint orders_total_math check (total = subtotal + delivery_fee + tax),
    constraint orders_cancel_consistent check ((status = 'CANCELLED') = (cancelled_at is not null))
);
create index orders_user_idx on orders (user_id, placed_at desc);
create index orders_status_idx on orders (status);

create table order_items (
    id                 uuid primary key default gen_random_uuid(),
    order_id           uuid          not null references orders (id) on delete cascade,
    dish_id            text          not null references dishes (id),
    name_snapshot      text          not null,
    unit_price         integer       not null check (unit_price > 0),
    qty                smallint      not null check (qty between 1 and 100),
    line_total         integer       not null check (line_total > 0),
    veg_type_snapshot  dish_veg_type not null,
    allergens_snapshot text[]        not null default '{}',
    unique (order_id, dish_id),
    constraint order_items_line_math check (line_total = unit_price * qty)
);
create index order_items_order_idx on order_items (order_id);

-- Append-only lifecycle log: PLACED -> ACCEPTED -> PREPARING ->
-- OUT_FOR_DELIVERY -> DELIVERED, or CANCELLED. The simulator writes here and
-- track_order reads here, so the order row and its history cannot disagree.
create table order_status_events (
    id         bigserial primary key,
    order_id   uuid         not null references orders (id) on delete cascade,
    status     order_status not null,
    actor      event_actor  not null default 'system',
    note       text,
    created_at timestamptz  not null default now()
);
create index order_status_events_order_idx on order_status_events (order_id, created_at);

-- ------------------------------------------------------- observability tables
-- M6 needs average tool calls and latency; the walkthrough needs to show a
-- guardrail actually firing. Both come from these two tables, not from logs.
create table tool_call_log (
    id         bigserial primary key,
    user_id    uuid        references users (id) on delete set null,
    tool       text        not null,
    args       jsonb       not null default '{}',
    ok         boolean     not null,
    error_code text,
    latency_ms integer     not null check (latency_ms >= 0),
    order_id   uuid        references orders (id) on delete set null,
    created_at timestamptz not null default now()
);
create index tool_call_log_user_idx on tool_call_log (user_id, created_at desc);

create table guardrail_events (
    id         bigserial primary key,
    user_id    uuid        references users (id) on delete set null,
    tool       text        not null,
    rule       text        not null,   -- 'allergen' | 'diet' | 'budget_confirm' | 'injection' | 'closed' | 'confirmation'
    dish_id    text        references dishes (id),
    restaurant_id text     references restaurants (id),
    detail     jsonb       not null default '{}',
    created_at timestamptz not null default now()
);
create index guardrail_events_rule_idx on guardrail_events (rule, created_at desc);

-- ------------------------------------------------------------ helper objects
create or replace function twiggy_distance_km(lat1 numeric, lng1 numeric, lat2 numeric, lng2 numeric)
returns numeric language sql immutable as $$
    select round((
        6371.0088 * 2 * asin(least(1.0::double precision, sqrt(
            power(sin(radians((lat2 - lat1)::double precision) / 2), 2)
          + cos(radians(lat1::double precision)) * cos(radians(lat2::double precision))
            * power(sin(radians((lng2 - lng1)::double precision) / 2), 2)
        )))
    )::numeric, 3);
$$;

-- Totals for a subtotal, computed in one place from app_config.
create or replace function twiggy_totals(p_subtotal integer)
returns table (delivery_fee integer, tax integer, total integer)
language sql stable as $$
    select
        case when c.free_delivery_above is not null and p_subtotal >= c.free_delivery_above
             then 0 else c.delivery_fee end,
        round(p_subtotal * c.tax_basis_points / 10000.0)::integer,
        p_subtotal
      + case when c.free_delivery_above is not null and p_subtotal >= c.free_delivery_above
             then 0 else c.delivery_fee end
      + round(p_subtotal * c.tax_basis_points / 10000.0)::integer
    from app_config c where c.id;
$$;

-- Cart lines with live prices. Cart state is derived, never duplicated.
create or replace view v_cart_lines as
select ci.cart_id,
       ci.dish_id,
       d.name,
       d.veg_type,
       d.allergens,
       d.price as unit_price,
       ci.qty,
       d.price * ci.qty as line_total,
       d.prep_minutes,
       d.restaurant_id
from cart_items ci
join dishes d on d.id = ci.dish_id;

create or replace view v_cart_totals as
select c.id as cart_id,
       c.user_id,
       c.restaurant_id,
       coalesce(sum(l.line_total), 0)::integer as subtotal,
       coalesce(sum(l.qty), 0)::integer as item_count,
       coalesce(max(l.prep_minutes), 0)::smallint as max_prep_minutes
from carts c
left join v_cart_lines l on l.cart_id = c.id
group by c.id, c.user_id, c.restaurant_id;

-- Keep carts.updated_at honest without trusting callers.
create or replace function twiggy_touch_cart() returns trigger language plpgsql as $$
begin
    update carts set updated_at = now() where id = new.cart_id;
    return new;
end;
$$;
create trigger cart_items_touch_cart
    after insert or update or delete on cart_items
    for each row execute function twiggy_touch_cart();
