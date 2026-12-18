# ContextBridge Rooms: deploy to Supabase

Project ref `lkwfhwelctdsbresdpby` (eu-central-1, free plan). Function name `rooms`.

```
BASE=https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms
```

Run every shell command from `rooms/`. Each step gives the Supabase connector call first and the Supabase CLI equivalent second. No secret value appears in this file: the service-role key never leaves Supabase (the Edge runtime sets `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` itself), and the mediator key exists only in `rooms/.mediator_key` on the operator's machine. The database holds only its SHA-256.

## Read this first: what was and was not verified

- **`migration.sql` has never been executed on a Postgres.** There is no Postgres, Docker or Supabase CLI on the build machine. What is verified: `PgStore` against an in-memory emulation of exactly the PostgREST endpoints and RPC functions it calls (`tests/deploy/fake_postgrest.ts`), one conformance suite shared with `MemoryStore`, the whole Edge entry path over that fake, and static checks of the SQL text (`deno test -A tests/deploy/`). The fake encodes what the SQL is meant to do; it does not prove the SQL does it.
- Statements with the most risk, in order:
  1. `public.cbr_changes` (CTE plus `select ... into` of two sub-selects inside PL/pgSQL; `greatest`, `jsonb_agg ... order by`). A syntax or semantic slip here breaks the mediator feed (`GET /mediator/work` answers 500). Step 6 checks it with the work call.
  2. `public.cbr_insert_answers` (loop over `jsonb_array_elements ... with ordinality`, `exception when unique_violation` block). A slip breaks answering; the duplicate case must return `null`, not an error.
  3. `set search_path = ''` on all four functions: every name inside must be schema-qualified. Unqualified built-ins (`coalesce`, `greatest`, `max`) are resolved from `pg_catalog`, which is always searched.
  4. The `revoke ... from anon, authenticated, public` lines after Supabase's default privileges: step 2 checks them.
  5. Header choice for the key: a legacy service-role JWT goes in `apikey` and `Authorization: Bearer`; a new `sb_secret_...` key only in `apikey`. If the project's runtime hands the function a key form the gateway refuses, every call fails with `store ... failed (401 ...)` in the logs.
- Design choice that differs from a plain bulk insert: every write that takes a number from `public.cbr_seq` (create room, update room, insert answers) runs inside an RPC function that first takes `pg_advisory_xact_lock(7262012)`; `cbr_changes` takes the same lock shared. Numbers are therefore committed in the order they are taken, and the mediator's cursor can never pass a number whose row is not yet visible. Cost: all writes are serialised (fine at 300 rooms).

## 1. Apply the migration

Connector: `apply_migration` with `name` = `cbr_rooms_v1`, `query` = the full text of `deploy/migration.sql`.

Expected: success, no error. Then check with `execute_sql`:

```sql
select c.relname, c.relrowsecurity
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'public' and c.relname like 'cbr_%' and c.relkind = 'r' order by 1;
```

Expected: four rows `cbr_answers`, `cbr_config`, `cbr_rooms`, `cbr_seats`, all `relrowsecurity = true`.

```sql
select key, value from public.cbr_config order by key;
```

Expected: `idle_minutes 10`, `room_minutes 30`, `site_url <PAGES_URL>/` (placeholder until step 4). No `mediator_key_hash` row yet.

Result retention (S3; the migration does not insert this row, the core defaults to 60 minutes when it is missing). Set it explicitly with one line:

```sql
insert into public.cbr_config(key, value) values ('result_minutes', '60') on conflict (key) do update set value = excluded.value;
```

Expected: `INSERT 0 1`. `result_minutes` is how long after close a seat can still fetch its result; after it the server answers `result_expired: true` (section 10).

Owner-only questions (S3, 14.12; the core defaults to 15 seconds when the row is missing). An affirmative answer to a question marked `owner_only` (every `owner_consent` question, and any question the mediator flags) needs `owner_confirmation`; with `source: "owner_message"` it is refused (`409 owner_confirmation_too_early`) sooner than `owner_min_seconds` after the question first reached the seat:

```sql
insert into public.cbr_config(key, value) values ('owner_min_seconds', '15') on conflict (key) do update set value = excluded.value;
```

Expected: `INSERT 0 1`.

```sql
select p.proname, has_function_privilege('anon', p.oid, 'execute') as anon_exec
from pg_proc p join pg_namespace n on n.oid = p.pronamespace
where n.nspname = 'public' and p.proname like 'cbr_%' order by 1;
select has_table_privilege('anon', 'public.cbr_rooms', 'select') as anon_select,
       has_table_privilege('authenticated', 'public.cbr_answers', 'select') as auth_select;
```

Expected: four functions, `anon_exec = false` for each; `anon_select = false`, `auth_select = false`.

If the functions are later reported missing by PostgREST (`PGRST202` in the function logs), reload its schema cache: `execute_sql` with `notify pgrst, 'reload schema';`.

The migration is idempotent: applying it again changes nothing and does not overwrite the config rows.

CLI equivalent: `supabase link --project-ref lkwfhwelctdsbresdpby`, then `psql "<connection string from Dashboard > Connect, password typed by the user>" -v ON_ERROR_STOP=1 -f deploy/migration.sql` (or copy the file to `supabase/migrations/<timestamp>_cbr_rooms_v1.sql` and run `supabase db push`).

## 1b. Apply the second migration (security fix round, before the function that needs it)

Connector: `apply_migration` with `name` = `cbr_rooms_v2_rate`, `query` = the full text of `deploy/migration_v2.sql`. It adds one
table `public.cbr_rate` (bucket, window start, count; row level security on, no policy) and one function `public.cbr_rate_hit`.
**Order matters:** the function files of the fix round call `cbr_rate_hit` on every create and join and fail closed
(`500 internal`, log line `store rateHit failed (404 PGRST202)`) when it is missing. Apply this migration first, then deploy.

Check with `execute_sql`: `select public.cbr_rate_hit('deploy-check', 0, 1), public.cbr_rate_hit('deploy-check', 0, 1);`
→ `true, false`; then `delete from public.cbr_rate where bucket = 'deploy-check';`.

Optional `cbr_config` rows (defaults in code): `rate_window_seconds` 600, `create_per_caller` 10, `create_global` 60,
`join_per_caller` 30, `join_per_caller_room` 8. For a stage where many people share one network address (venue Wi-Fi) raise
`join_per_caller` and `join_per_caller_room`. Optional passphrase for creating rooms:
`insert into public.cbr_config (key, value) values ('create_key_hash', '<sha256 hex of the passphrase>') on conflict (key) do update set value = excluded.value;`
(compute the hash locally, for example `printf '%s' 'the passphrase' | shasum -a 256`; never store the passphrase). The host then
types it into the field "Organiser's passphrase" on the page, or an agent passes it as `create_key`.

Not verified on the deployed service (nothing was deployed in the fix round): that `x-forwarded-for` reaches the function with the
client's address first and that a client cannot put its own entry in front. Check once after deploying: create a room, then
`select bucket, n from public.cbr_rate;` from two different networks must show two different `create|…` buckets.

## 2. Security advisor

Connector: `get_advisors` with `type` = `security`.

Expected: **no** `rls_disabled_in_public` finding for any `cbr_` table, no `function_search_path_mutable` for any `cbr_` function. Expected and intended: `rls_enabled_no_policy` (INFO) for the four `cbr_` tables: RLS is on with no policy on purpose, so only the service role (which bypasses RLS) can read or write. Findings about other tables of the project are not ours; list them in the report, do not fix them here.

CLI equivalent: Dashboard > Advisors > Security Advisor (the CLI has `supabase db lint` for the schema only).

## 3. Mediator key: generate locally, store only its hash

Shell (from `rooms/`):

```
deno run --allow-write=.mediator_key --allow-read=.mediator_key deploy/gen_key.ts
```

Expected output, exactly two lines: 64 lower-case hex characters, then
`insert into public.cbr_config(key, value) values ('mediator_key_hash', '<hex>') on conflict (key) do update set value = excluded.value;`.
The key itself is written to `rooms/.mediator_key` (mode 600, 43 characters, no newline) and never printed. If the file exists the script refuses (exit 1); `--force` replaces it (see step 9). `rooms/.mediator_key` must stay out of git (check `.gitignore`).

Connector: `execute_sql` with the printed SQL line (it carries the hash only). Expected: success. Check: `select key, length(value) from public.cbr_config where key = 'mediator_key_hash';` → one row, `64`.

CLI equivalent: the same line through `psql`.

## 4. Site address for join links

The web pages are published in step 7. Their address is `<PAGES_URL>/` (the folder that holds `index.html`, `join.html` and `config.js`; for a project page usually `https://<owner>.github.io/<repo>/`). The core builds join links as `<site_url>join.html?code=<CODE>`.

Connector: `execute_sql`:

```sql
update public.cbr_config set value = '<PAGES_URL>/' where key = 'site_url';
```

(the trailing slash is added by the core if missing). Expected: `UPDATE 1`. The function caches config for up to 5 s per warm instance.

CLI equivalent: the same statement through `psql`.

## 5. Deploy the function

Connector: `deploy_edge_function` with

- `name`: `rooms`
- `entrypoint`: `index.ts`
- `verify_jwt`: `false` (the function authenticates seats by token hash and the mediator by key hash itself; the gateway must let anonymous agent and browser calls through)
- `files`: one `{ name, content }` per `.ts` file in `deploy/functions/rooms/`, names without folder. Today that is: `index.ts`, `app.ts`, `core.ts`, `http.ts`, `mcp.ts`, `rooms.ts`, `store_memory.ts`, `store_pg.ts`, `texts.ts`. List the folder again right before deploying (`ls deploy/functions/rooms/*.ts`) and send every file it shows; all imports are relative to this folder, there is no npm or URL import and no `deno.json`.

Expected: the function is listed with status `ACTIVE` and `verify_jwt: false`.

CLI equivalent (the CLI wants the `supabase/functions/<name>/` layout):

```
mkdir -p /tmp/cbr_deploy/supabase/functions && cp -R deploy/functions/rooms /tmp/cbr_deploy/supabase/functions/
cd /tmp/cbr_deploy && supabase functions deploy rooms --project-ref lkwfhwelctdsbresdpby --no-verify-jwt
```

Supabase limits that apply (free plan): 150 s wall clock per request (long polls `GET /seat/next?wait=` and `GET /mediator/work?wait=` are capped at 25 s by the core); 2 s CPU per request (waiting on the database does not count); HTML returned by a function is rewritten to `text/plain`, so the function serves JSON only and the pages live on GitHub Pages; 500,000 invocations a month. One mediator long poll calls `cbr_changes` every 250 ms while it waits.

## 6. Smoke tests against BASE

```
BASE=https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms
curl -s "$BASE/"
```

Expected: `{"service":"contextbridge-rooms","ok":true,"mcp":"mcp","next":...}`.

```
curl -s -X POST "$BASE/rooms" -H 'content-type: application/json' \
  -d '{"title":"Smoke test","goal":"Check the deployment.","template":"open","host_name":"Smoke"}'
```

Expected: JSON with `code` (`XXXX-XXXX`), `join_url` starting with `<PAGES_URL>/join.html?code=`, `host_seat`, `host_seat_id`, `mediator_needed: true`. Set `CODE=<code>` from it (the seat token in `host_seat` is a credential: do not paste it into logs or reports).

```
curl -s "$BASE/rooms/$CODE"
curl -s -X POST "$BASE/rooms/$CODE/join" -H 'content-type: application/json' -d '{"display_name":"Smoke guest"}'
```

Expected: status JSON with `"state":"open"`; join JSON with `seat`, `seat_id`, `room.your_role`.

MCP:

```
curl -s -X POST "$BASE/mcp" -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"smoke","version":"1"}}}'
curl -s -X POST "$BASE/mcp" -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -H 'mcp-protocol-version: 2025-06-18' -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

Expected: `result.serverInfo` in the first; `result.tools` (a non-empty list) in the second.

Mediator auth (the key is read from the file by the shell, never typed or echoed):

```
curl -s -o /dev/null -w '%{http_code}\n' -H 'authorization: Bearer wrong-key-0123456789abcdef' "$BASE/mediator/work?wait=0"
curl -s -H "authorization: Bearer $(cat .mediator_key)" "$BASE/mediator/work?wait=0" | head -c 300; echo
```

Expected: `401`, then JSON with a numeric `cursor` and the smoke room in `rooms` (this exercises `cbr_changes`). A 500 here points at `cbr_changes`; read the function logs (connector `query_logs` / `get_logs` for service `edge-function`): they hold the error name and stack frames only, never request bodies.

Full mock rooms against the deployed server (builder M2 writes the demo; command as specified):

```
ROOMS_MEDIATOR_KEY="$(cat .mediator_key)" deno task demo -- --server "$BASE"
```

Expected: the demo's own success lines for every mock room. The smoke room from above times out by itself (10 minutes idle, 30 minutes total).

## 7. Web pages on GitHub Pages

- `rooms/web/config.js` already holds `DEPLOYED_BASE = "https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms"`. Verify that line equals BASE before publishing; there is no other place to set it (the page uses its own origin only on localhost).
- Publish the **contents** of `rooms/web/` (`index.html`, `join.html`, `connect.html`, `config.js`, `styles.css`, `js/`) as the site root: either a GitHub Actions Pages workflow that uploads `rooms/web` as the artifact, or a `gh-pages` branch whose root is a copy of `rooms/web/`. Static files, no build step.
- Check after publishing: `curl -s <PAGES_URL>/config.js | grep DEPLOYED_BASE` shows BASE; `<PAGES_URL>/join.html?code=<CODE>` opens and shows the smoke room (or "closed" after the timeout).
- Then step 4 (`site_url`) if it was not set yet.

## 8. Mediator worker against the deployed server

On the operator's machine, from `rooms/`:

```
ROOMS_MEDIATOR_KEY="$(cat .mediator_key)" deno task mediator -- --server "$BASE" --backend mock
ROOMS_MEDIATOR_KEY="$(cat .mediator_key)" deno task mediator -- --server "$BASE" --backend claude-cli
```

The worker long-polls `GET /mediator/work`, generates each room's key pair in its own memory and posts only the public key. Keep exactly one worker running per deployment. Stop with Ctrl-C.

Model budget (security fix round): no model is called when a room is created; the first call comes when the host starts a room.
`--room-calls N` is what one room may use, retries included (default: 10 + 4 per present seat; without retries a room of two
needs about 8 calls and a shortlist with five candidates about 14). For a stage add `--total-calls N` with a number you chose (for example 400): the
process may then make N real model calls and the development cap of `runs.jsonl` (40 lines in all) no longer applies. Without
`--total-calls` the development caps stay, and a worker on `claude-cli` stops calling the model when `runs.jsonl` holds 40 lines.
The worker's polling also runs the retention purge on the server (results, goal, title and names of rooms closed for 60 minutes).

## 9. Roll-back and key rotation

- **Function**: redeploy the previous file set with step 5 (the connector has no version pin; keep the previous files in git). To take the service offline: deploy an `index.ts` that answers `503`, or delete the function in the dashboard.
- **Schema**: the migration only adds `cbr_` objects. To remove everything (destroys all rooms, answers and config; ask the user first):
  `drop function if exists public.cbr_changes(bigint, bigint), public.cbr_insert_answers(jsonb), public.cbr_update_room(text, integer, jsonb), public.cbr_create_room(jsonb); drop table if exists public.cbr_answers, public.cbr_seats, public.cbr_rooms, public.cbr_config; drop sequence if exists public.cbr_seq;`
- **Mediator key rotation**: stop the worker; `deno run --allow-write=.mediator_key --allow-read=.mediator_key deploy/gen_key.ts --force`; run the printed SQL (it replaces the hash row); start the worker with the new key. The old key stops working within 5 s (config cache). Rooms that were open lose their private keys with the old worker's memory: by design they cannot be finished and time out without a result.
- **Cleanup of old rooms** (optional operator hygiene, manual, not scheduled): delete rooms closed more than a day ago
  `delete from public.cbr_rooms where state = 'closed' and closed_at < (extract(epoch from now()) * 1000 - 86400000)::bigint;` (`closed_at` is milliseconds since 1970; cascades to `cbr_seats` and `cbr_answers`).

## 10. What the database holds, and the honest limits

During a room:
- `cbr_rooms.doc` (one JSON document per room): title, goal, template, roles, state and times; seats (display name, role, SHA-256 of the seat token, counters, and the seat's result key: a P-256 public key plus its private key wrapped with AES-256-GCM under a key derived from the seat token by HKDF-SHA-256; the database has only the token hash, so it cannot unwrap it); the mediator's public key and fingerprint; the round-1 plan and the questions **in plain text**; notices to seats.
- `cbr_answers`: per answer the room code, seat id, question id, arrival time and the encryption envelope (RSA-OAEP-256 wrapped AES-256-GCM ciphertext). The server encrypts on arrival with the room's public key; it never stores the plaintext answer.
- `cbr_seats`: SHA-256 of each seat token → room code, seat id. No token.
- `cbr_config`: `site_url`, `room_minutes`, `idle_minutes`, `result_minutes`, `owner_min_seconds`, `mediator_key_hash` (SHA-256 of the mediator key; no key).

After the result (`rooms.ts`, `mResult`, `mContact`): no readable result and no readable contact is ever written. On arrival the server composes each present seat's view (`for_you`, `shared`) and seals it to that seat's result key (ephemeral P-256 ECDH, HKDF-SHA-256, AES-256-GCM, bound to `cbr1-result|<code>|<seat_id>`); contacts exchanged after mutual consent are sealed the same way (`cbr1-contact|…`). The document holds `result.sealed` (one envelope per seat that had not left), `result.seal_sha256`, `result.generated_at`, and `contacts` as envelopes. A seat opens its own envelope only by presenting its token (`GET /seat/result`, `room_result`). Server-written fallbacks (timed out, closed without a result) are kept as a code (`result.fixed`), not as text.

**Changed by the security fix round (function files of 14.12.2026 with `migration_v2.sql`); where the paragraphs below differ, this holds:**
answer rows are deleted when a room closes (`cbr_answers` holds rows of running rooms only); each stored answer is padded to a
multiple of 256 bytes before encryption; the retention purge also removes the title, the display names and the room's public key,
and it runs from the mediator's polling (`GET /mediator/work`) as well as on access; `cbr_rate` holds, per ten-minute window, counts
per hashed network address. What stays after the purge: code, template, roles, seat ids, token hashes, times, counters, flags,
close reason and the seal hash.

After close (`closeDoc`): the questions, the plan and the notices are deleted from the document. What stays until the retention window ends: status, close reason and times, title and goal, seats (names, roles, token hashes, wrapped result keys), the public key, the sealed result and sealed contacts, and every answer envelope (ciphertext) with its metadata. No question text, no plaintext answer, no readable result or contact, no private key, no token.

After the retention window (`closed_at + result_minutes`, default 60): nothing can be fetched any more; `GET /seat/result` answers `{ state: "closed", result_expired: true }`, and only the owner's own copy remains. The unreadable ciphertext is removed at the next access: the first request that loads the room after the window (a seat's result or status, the public status) deletes `result.sealed`, `contacts`, every seat's wrapped key and the goal, and sets `purged_at`. This purge is lazy: a room nobody touches again keeps its (unreadable) envelopes until the optional cleanup in step 9. What stays: title, state, close reason, times, seat names, roles and token hashes, the mediator's public key, and the answer envelopes.

Honest limits:
- The operator of the mediator worker must be trusted: it holds the private keys and reads every answer in plain text while the room runs.
- Ciphertext and metadata (who answered which question id when) stay in the database until deleted by hand (step 9); so do titles and names. Goals and sealed results go at the first access after the retention window.
- While the room runs, the server process sees each result and contact in memory for the moment it seals them, and opens a seat's envelope in memory when that seat presents its token; it never writes them readable.
- "Deleted" question text can survive for a while in Postgres dead tuples (until vacuum), in the write-ahead log and in Supabase's own backups for their retention period.
- A restart of the worker loses the private keys of open rooms: they time out without a result (`mediator_restarted` or `timed_out`).
- Owner-only questions: the server cannot tell a person from a model. It enforces the form (`owner_confirmation` with the owner's words, kept only inside the encrypted answer) and the delay (`owner_min_seconds`); a model that forges the form acts against its own owner, and no room can prevent that.
- Anyone with the Supabase project's service-role access (the project owner, Supabase itself) can read every table.
