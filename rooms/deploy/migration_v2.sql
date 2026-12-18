-- ContextBridge Rooms: schema addition for the security fix round (14.12.2026). Apply AFTER deploy/migration.sql
-- and BEFORE the function version that contains the fixes (the function fails closed on create and join without
-- public.cbr_rate_hit). Idempotent: safe to apply twice. Not executed on a Postgres on the build machine (none there);
-- tests/deploy/fake_postgrest.ts emulates the function below.
--
-- What it adds: one small table of counters for the abuse limits (rooms created and joined per caller inside a
-- window). A row holds a bucket name, the start of its window and a count. The bucket of a caller is the first
-- 24 hex characters of the SHA-256 of its network address, never the address itself. Rows of earlier windows are
-- deleted by every call, so nothing older than one window (10 minutes by default) stays.
--
-- No change to the first migration's tables. The function already has the privileges it needs for the other fixes:
-- DELETE on public.cbr_answers (answer rows are deleted when a room closes) and SELECT on public.cbr_rooms with a
-- filter on doc->>'purged_at' (the purge sweep).

create table if not exists public.cbr_rate (
  bucket       text    not null,
  window_start bigint  not null,
  n            integer not null,
  primary key (bucket, window_start)
);
create index if not exists cbr_rate_window_idx on public.cbr_rate (window_start);

alter table public.cbr_rate enable row level security; -- no policy: anon and authenticated reach nothing

-- Adds one to (p_bucket, p_window) and returns true while the count is <= p_limit. One statement per count,
-- so two concurrent calls cannot both read the same number.
create or replace function public.cbr_rate_hit(p_bucket text, p_window bigint, p_limit integer)
returns boolean
language plpgsql
volatile
set search_path = ''
as $$
declare
  v_n integer;
begin
  delete from public.cbr_rate where window_start < p_window;
  insert into public.cbr_rate (bucket, window_start, n)
  values (p_bucket, p_window, 1)
  on conflict (bucket, window_start) do update set n = public.cbr_rate.n + 1
  returning n into v_n;
  return v_n <= p_limit;
end;
$$;

revoke all on table public.cbr_rate from anon, authenticated, public;
revoke all on function public.cbr_rate_hit(text, bigint, integer) from anon, authenticated, public;
grant select, insert, update, delete on table public.cbr_rate to service_role;
grant execute on function public.cbr_rate_hit(text, bigint, integer) to service_role;

-- Optional settings (defaults in code when a row is absent): calls per caller inside one window.
--   insert into public.cbr_config (key, value) values ('rate_window_seconds', '600'), ('create_per_caller', '10'),
--     ('create_global', '60'), ('join_per_caller', '30'), ('join_per_caller_room', '8') on conflict (key) do nothing;
-- Optional passphrase for creating rooms (stage use): store only its SHA-256, in lower-case hex.
--   insert into public.cbr_config (key, value) values ('create_key_hash', '<sha256 hex of the passphrase>')
--     on conflict (key) do update set value = excluded.value;
