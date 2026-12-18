-- ContextBridge Rooms: Supabase schema (DESIGN.md section 8). Idempotent: safe to apply twice.
-- Never executed on a Postgres before deployment (none on the build machine); see deploy/DEPLOY.md.
--
-- Access model: row level security is enabled on every table and there is NO policy, so the
-- anon and authenticated roles (the public API keys) can read and write nothing. Only the
-- service role (BYPASSRLS), used by the Edge Function, reaches these tables and functions.
--
-- Ordering: every write that takes a number from public.cbr_seq runs inside a function that
-- first takes one transaction-scoped advisory lock (exclusive). public.cbr_changes takes the same
-- lock shared. So numbers are committed in the order they are taken, and a reader never sees
-- number N+1 while N is still uncommitted: the mediator's cursor never skips a change.

create sequence if not exists public.cbr_seq as bigint start with 1 increment by 1;

create table if not exists public.cbr_rooms (
  code       text primary key,
  version    integer not null,
  seq        bigint  not null,
  state      text    not null,
  closed_at  bigint,
  doc        jsonb   not null,
  created    timestamptz not null default now()
);
create index if not exists cbr_rooms_seq_idx   on public.cbr_rooms (seq);
create index if not exists cbr_rooms_state_idx on public.cbr_rooms (state);

create table if not exists public.cbr_seats (
  token_hash text primary key,
  code       text not null references public.cbr_rooms (code) on delete cascade,
  seat_id    text not null
);
create index if not exists cbr_seats_code_idx on public.cbr_seats (code);

create table if not exists public.cbr_answers (
  seq         bigint primary key,
  code        text   not null references public.cbr_rooms (code) on delete cascade,
  seat_id     text   not null,
  question_id text   not null,
  envelope    jsonb  not null,
  received_at bigint not null,
  constraint cbr_answers_code_question_key unique (code, question_id)
);

create table if not exists public.cbr_config (
  key   text primary key,
  value text not null
);

-- ---------- row level security: on, no policy ----------
alter table public.cbr_rooms   enable row level security;
alter table public.cbr_seats   enable row level security;
alter table public.cbr_answers enable row level security;
alter table public.cbr_config  enable row level security;

-- ---------- functions (security invoker; called by the service role through /rest/v1/rpc) ----------

-- Row shape returned to the store: {code, version, seq, doc}.
create or replace function public.cbr_create_room(p_doc jsonb)
returns jsonb
language plpgsql
volatile
set search_path = ''
as $$
declare
  r public.cbr_rooms;
begin
  perform pg_catalog.pg_advisory_xact_lock(7262012);
  insert into public.cbr_rooms (code, version, seq, state, closed_at, doc)
  values (
    p_doc->>'code', 1, pg_catalog.nextval('public.cbr_seq'),
    coalesce(p_doc->>'state', 'open'), (p_doc->>'closed_at')::bigint, p_doc
  )
  on conflict (code) do nothing
  returning * into r;
  if r.code is null then
    return null;
  end if;
  return pg_catalog.jsonb_build_object('code', r.code, 'version', r.version, 'seq', r.seq, 'doc', r.doc);
end;
$$;

-- Compare-and-set on version; bumps version and takes the next global number. null on conflict.
create or replace function public.cbr_update_room(p_code text, p_version integer, p_doc jsonb)
returns jsonb
language plpgsql
volatile
set search_path = ''
as $$
declare
  r public.cbr_rooms;
begin
  perform pg_catalog.pg_advisory_xact_lock(7262012);
  update public.cbr_rooms
     set version   = version + 1,
         seq       = pg_catalog.nextval('public.cbr_seq'),
         state     = coalesce(p_doc->>'state', state),
         closed_at = (p_doc->>'closed_at')::bigint,
         doc       = p_doc
   where code = p_code and version = p_version
  returning * into r;
  if r.code is null then
    return null;
  end if;
  return pg_catalog.jsonb_build_object('code', r.code, 'version', r.version, 'seq', r.seq, 'doc', r.doc);
end;
$$;

-- All-or-nothing insert of answer rows (a JSON array of {code, seat_id, question_id, envelope, received_at}).
-- Returns the stored rows with their numbers, in input order; null when any (code, question_id) exists
-- or repeats inside the batch.
create or replace function public.cbr_insert_answers(p_rows jsonb)
returns jsonb
language plpgsql
volatile
set search_path = ''
as $$
declare
  out_rows jsonb := '[]'::jsonb;
  item jsonb;
  s bigint;
begin
  perform pg_catalog.pg_advisory_xact_lock(7262012);
  begin
    for item in select value from pg_catalog.jsonb_array_elements(p_rows) with ordinality as t(value, n) order by n loop
      s := pg_catalog.nextval('public.cbr_seq');
      insert into public.cbr_answers (seq, code, seat_id, question_id, envelope, received_at)
      values (s, item->>'code', item->>'seat_id', item->>'question_id', item->'envelope', (item->>'received_at')::bigint);
      out_rows := out_rows || pg_catalog.jsonb_build_array(pg_catalog.jsonb_build_object(
        'seq', s, 'code', item->>'code', 'seat_id', item->>'seat_id', 'question_id', item->>'question_id',
        'envelope', item->'envelope', 'received_at', (item->>'received_at')::bigint));
    end loop;
  exception when unique_violation then
    return null; -- the block's inserts are rolled back with it
  end;
  return out_rows;
end;
$$;

-- Rooms with seq > p_since or with an answer seq > p_since; p_since = 0: rooms not closed or closed
-- at/after p_closed_after. Answers: seq > p_since of the returned rooms. cursor: highest number stored.
create or replace function public.cbr_changes(p_since bigint, p_closed_after bigint)
returns jsonb
language plpgsql
volatile
set search_path = ''
as $$
declare
  v_rooms jsonb;
  v_answers jsonb;
  v_cursor bigint;
begin
  perform pg_catalog.pg_advisory_xact_lock_shared(7262012);
  with codes as (
    select r.code from public.cbr_rooms r
     where p_since = 0 and (r.state <> 'closed' or coalesce(r.closed_at, 0) >= p_closed_after)
    union
    select r.code from public.cbr_rooms r where p_since <> 0 and r.seq > p_since
    union
    select a.code from public.cbr_answers a where p_since <> 0 and a.seq > p_since
  ), picked as (
    select r.* from public.cbr_rooms r where r.code in (select code from codes)
  )
  select
    (select coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
              'code', p.code, 'version', p.version, 'seq', p.seq, 'doc', p.doc) order by p.seq), '[]'::jsonb)
       from picked p),
    (select coalesce(pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
              'seq', a.seq, 'code', a.code, 'seat_id', a.seat_id, 'question_id', a.question_id,
              'envelope', a.envelope, 'received_at', a.received_at) order by a.seq), '[]'::jsonb)
       from public.cbr_answers a
      where a.seq > p_since and a.code in (select code from picked))
    into v_rooms, v_answers;
  select greatest(
           coalesce((select max(r.seq) from public.cbr_rooms r), 0),
           coalesce((select max(a.seq) from public.cbr_answers a), 0))
    into v_cursor;
  return pg_catalog.jsonb_build_object('rooms', v_rooms, 'answers', v_answers, 'cursor', v_cursor);
end;
$$;

-- ---------- privileges: nothing for anon and authenticated; the service role only ----------
revoke all on table public.cbr_rooms, public.cbr_seats, public.cbr_answers, public.cbr_config from anon, authenticated, public;
revoke all on sequence public.cbr_seq from anon, authenticated, public;
revoke all on function public.cbr_create_room(jsonb) from anon, authenticated, public;
revoke all on function public.cbr_update_room(text, integer, jsonb) from anon, authenticated, public;
revoke all on function public.cbr_insert_answers(jsonb) from anon, authenticated, public;
revoke all on function public.cbr_changes(bigint, bigint) from anon, authenticated, public;

grant select, insert, update, delete on table public.cbr_rooms, public.cbr_seats, public.cbr_answers, public.cbr_config to service_role;
grant usage, select on sequence public.cbr_seq to service_role;
grant execute on function public.cbr_create_room(jsonb) to service_role;
grant execute on function public.cbr_update_room(text, integer, jsonb) to service_role;
grant execute on function public.cbr_insert_answers(jsonb) to service_role;
grant execute on function public.cbr_changes(bigint, bigint) to service_role;

-- ---------- config seed (no mediator_key_hash: the deploy step inserts it) ----------
insert into public.cbr_config (key, value) values
  ('site_url', '<PAGES_URL>/'),
  ('room_minutes', '30'),
  ('idle_minutes', '10')
on conflict (key) do nothing;
