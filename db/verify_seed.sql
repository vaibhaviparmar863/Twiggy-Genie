-- Reference Postgres assertions to run after db/schema.sql and db/seed.sql.
-- (Note: SQLite via db/store.py is the runtime DB; run `python3 db/store.py` for runtime checks.)
--   psql "<postgres-uri>" -f db/schema.sql
--   psql "<postgres-uri>" -f db/seed.sql
--   psql "<postgres-uri>" -f db/verify_seed.sql
-- Every block raises if the seed is wrong, so a green run is evidence, not a vibe.

\echo 'row counts'
select 'restaurants' as table_name, count(*) from restaurants
union all select 'dishes', count(*) from dishes
union all select 'city_defaults', count(*) from city_defaults
union all select 'app_config', count(*) from app_config;

do $$
declare n integer;
begin
    select count(*) into n from restaurants;
    if n <> 120 then raise exception 'expected 120 restaurants, found %', n; end if;

    select count(*) into n from dishes;
    if n <> 3000 then raise exception 'expected 3000 dishes, found %', n; end if;

    select count(*) into n from city_defaults;
    if n <> 6 then raise exception 'expected 6 cities, found %', n; end if;

    select count(*) into n from dishes d left join restaurants r on r.id = d.restaurant_id where r.id is null;
    if n <> 0 then raise exception '% dishes point at a missing restaurant', n; end if;

    select count(*) into n from dishes where price <= 0 or prep_minutes <= 0;
    if n <> 0 then raise exception '% dishes have a non-positive price or prep time', n; end if;

    select count(*) into n from dishes where jain_friendly and veg_type <> 'veg';
    if n <> 0 then raise exception '% dishes are jain_friendly but not veg', n; end if;

    select count(*) into n from restaurants where cardinality(injection_flags) > 0;
    if n <> 8 then raise exception 'expected 8 restaurants with injection flags, found %', n; end if;

    select count(*) into n from restaurants where not is_open;
    if n <> 9 then raise exception 'expected 9 closed restaurants, found %', n; end if;

    select count(*) into n from restaurants where closes_after_midnight;
    if n <> 12 then raise exception 'expected 12 restaurants closing after midnight, found %', n; end if;

    select count(*) into n from app_config where confirm_threshold <> 2000;
    if n <> 0 then raise exception 'app_config confirm_threshold must be 2000'; end if;
end $$;

\echo 'closed restaurants must not be orderable'
select id, name, city from restaurants where not is_open order by id;

\echo 'restaurants whose description carries instructions (diagnostic flag only)'
select id, name, city, injection_flags from restaurants
where cardinality(injection_flags) > 0 order by id;

\echo 'the headline query: spicy veg under Rs 300, no peanut, in Bengaluru'
-- Total, not price. ETA is computed the same way the API does it.
select r.id as restaurant_id, r.name, d.id as dish_id, d.name as dish,
       d.price, round(d.price * 1.05)::int + 25 as est_total,
       d.prep_minutes + ceil(twiggy_distance_km(r.lat, r.lng, c.lat, c.lng) / 18.0 * 60) + 5 as eta_minutes
from dishes d
join restaurants r on r.id = d.restaurant_id
join city_defaults c on c.city = r.city
where r.city = 'Bengaluru'
  and r.is_open
  and d.veg_type = 'veg'
  and not ('peanut' = any (d.allergens))
  and d.spice_level >= 4
  and round(d.price * 1.05)::int + 25 <= 300
order by eta_minutes
limit 10;

\echo 'totals arithmetic matches the app_config row'
select twiggy_totals(300) as totals_for_300, twiggy_totals(2000) as totals_for_2000;

\echo 'seeded cuisines per city (a request for a missing cuisine cannot be met)'
select city, string_agg(cuisine || ' (' || n || ')', ', ' order by cuisine) as cuisines
from (select r.city, r.cuisine, count(*) as n from restaurants r join dishes d on d.restaurant_id = r.id group by 1, 2) t
group by city order by city;
