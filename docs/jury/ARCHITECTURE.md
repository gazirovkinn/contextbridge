# ContextBridge Rooms: architecture

Written from the code snapshot of 18.12.2026, 14:36. Every claim names the file it comes from. Paths are relative to the `rooms/` folder; `fn/` is short for `deploy/functions/rooms/`. The v5 features of 18.12 are not in this snapshot and are not described here.

## 1. Parts

| Part | What it is | Source |
|---|---|---|
| Edge Function `rooms` | One HTTP handler for REST and `POST /mcp`. Serves JSON only, authenticates seats and the mediator itself | `fn/index.ts`, `fn/app.ts` |
| Room rules | Every rule of a room, shared by REST and MCP. Input is validated against closed shapes first, then authentication, then the rule | `fn/rooms.ts` |
| Core | Types, limits, validation, contact ban, ids, hashing, encryption | `fn/core.ts` |
| Store | Postgres through PostgREST with plain `fetch`; a memory store for the dev server and tests. Tables `cbr_rooms` (one JSON document per room), `cbr_seats`, `cbr_answers`, `cbr_config`, `cbr_rate`. Row level security is on with no policy, so only the service role of the function reaches them | `fn/store_pg.ts`, `fn/store_memory.ts`, `deploy/migration.sql`, `deploy/migration_v2.sql` |
| Mediator worker | Separate Deno process. Polls `GET /mediator/work`, holds the room keys, runs the interview | `mediator/worker.ts`, `mediator/main.ts` |
| Model backends | `mock`, `mock-hostile` (tests), `claude-cli`, `xai` | `mediator/backends/`, `mediator/main.ts` |

Topology is a star: seats call only seat routes, the mediator calls only `/mediator/...` routes with a bearer key whose SHA-256 is compared in constant time with the config value `mediator_key_hash` (`fn/app.ts`, `fn/rooms.ts` `mediatorAuth`).

## 2. MCP endpoint and tools

`POST /mcp` is hand-written JSON-RPC over stateless Streamable HTTP with JSON responses only. It answers `initialize`, `server/discover`, `ping`, `tools/list` and `tools/call`, and supports protocol versions `2026-07-28`, `2025-11-25` and `2025-06-18`. Every tool has a closed input schema (`additionalProperties: false`). Requests with an `Origin` header are accepted only from claude.ai, claude.com, localhost and the configured site (`fn/mcp.ts`).

The code defines **11 tools** (`fn/mcp.ts`, `TOOL_SCHEMAS`). The tools return the same objects as the REST routes (`fn/mcp.ts`, `fn/rooms.ts`).

| Tool | What it does | Source |
|---|---|---|
| `contextbridge_help` | Returns the rules every agent in a room follows | `fn/rooms.ts` `help`, `texts/tools.json` |
| `room_create` | Creates a room (title, goal, template, host name, 2 to 100 seats, default 12). Returns the code, join link, share sentence and the host seat token | `fn/rooms.ts` `createRoom` |
| `room_join` | Joins an open room with a display name. Returns the seat token, the room goal, the agent rules and the first questions when the plan is ready | `fn/rooms.ts` `join` |
| `room_next` | Long-polls up to 25 s for exactly one next item: questions, a notice, `result_ready` or `wait`. Marks returned questions as delivered | `fn/rooms.ts` `next`, `fn/mcp.ts` |
| `room_answer` | Sends one answer or a batch of up to 24. Each answer is checked, padded and encrypted before it is stored | `fn/rooms.ts` `answer` |
| `room_status` | Room state, progress, names of present seats and the seat's own role. The host also sees every seat id | `fn/rooms.ts` `status` |
| `room_result` | Opens the seat's own sealed result with the presented token: its own part, the shared part and a contact if one was exchanged | `fn/rooms.ts` `result` |
| `room_start` | Host only. Starts the interview; needs the mediator's key and plan and at least one guest | `fn/rooms.ts` `start` |
| `room_leave` | Leaves the room; the seat's open questions are dropped | `fn/rooms.ts` `leave` |
| `room_lock` | Host only. Locks the room so nobody can join, or unlocks it | `fn/rooms.ts` `lock` |
| `room_remove` | Host only. Removes a guest seat; its key, open questions and sealed result go | `fn/rooms.ts` `remove` |

Only `contextbridge_help`, `room_status` and `room_result` are marked read-only (`fn/mcp.ts`).

## 3. Room lifecycle

States: `open`, `running`, `closing`, `closed` (`fn/core.ts`, `RoomState`). Question rounds: `1`, `2`, `3`, `seal`, `consent` (`fn/core.ts`, `Round`).

| Step | State after | What happens | Source |
|---|---|---|---|
| Create | `open` | Room document with the host seat. Per caller and global rate limits apply | `fn/rooms.ts` `createRoom` |
| Mediator opening | `open` | The worker generates the room key pair, registers the public key (once per room), posts the round-1 plan from a fixed question bank | `mediator/worker.ts` `opening`, `fn/rooms.ts` `mKey`, `mPlan` |
| Join | `open` | Only while `open` and not locked. The seat gets a token, a result key and its round-1 questions | `fn/rooms.ts` `join` |
| Start | `running` | Host only. Joining is closed | `fn/rooms.ts` `start` |
| Interview | `running` | One quarantine call per seat returns a closed-schema profile; reasoning calls see profiles under aliases in shuffled order. At most two follow-up rounds (rounds 2 and 3) | `mediator/worker.ts` (header, `quarantine`, `roundsMax`) |
| Result | `closing` | Posted once. The server seals one view per present seat; open questions are dropped; seats get `result_ready` | `fn/rooms.ts` `mResult`, `next` |
| Consent | `closing` | `owner_consent` questions only in this state. Contacts are posted sealed, one per seat | `fn/rooms.ts` `mQuestions`, `mContact` |
| Close | `closed` | Reasons: `completed`, `failed`, `no_participants`, `mediator_restarted`, or `timed_out` set by the server | `fn/core.ts` `CLOSE_REASONS`, `fn/rooms.ts` `mClose`, `mutate` |

Timeouts are applied lazily on any request that touches the room: 30 minutes from creation or 10 minutes without activity by default, both configurable (`fn/core.ts` `DEFAULT_LIMITS`, `fn/rooms.ts` `due`, `settings`). A restarted worker no longer holds the keys of open rooms, so it closes them with `mediator_restarted` and no result (`mediator/worker.ts` `restartClose`).

Consent rule for owner-only questions: an affirmative answer needs `owner_confirmation`; without it the server answers `owner_confirmation_required`, and an `owner_message` that arrives sooner than 15 seconds after delivery is refused (`fn/rooms.ts` `answer`, `fn/core.ts` `ownerMinSeconds`).

## 4. Encryption

All of it is WebCrypto (`fn/core.ts`, `mediator/crypto.ts`).

**Answer envelope** (`alg: "RSA-OAEP-256+A256GCM"`):

- Room key pair: RSA-OAEP, modulus 4096 bits, public exponent 65537, hash SHA-256, private key generated non-extractable (`mediator/crypto.ts` `generateRoomKey`). The server accepts only a 4096-bit RSA public key (`fn/rooms.ts` `mKey`, `fn/core.ts` `JWK_FIELDS`).
- Per answer: a fresh random 32-byte key (AES-256-GCM), a random 12-byte IV, a 128-bit tag. The AES key is wrapped with the room's RSA-OAEP public key (`fn/core.ts` `sealEnvelope`).
- Additional authenticated data is `cbr1|<code>|<seat_id>|<question_id>`, so an envelope cannot be moved to another seat or question (`fn/core.ts` `aadFor`).
- Before encryption each answer is padded to a multiple of 256 bytes, so the stored length does not tell YES from NO (`fn/core.ts` `padJson`, `fn/rooms.ts` `answer`).
- Stored fields: `v, alg, wk, iv, ct` plus seat id, question id and time (`fn/core.ts` `Envelope`, `AnswerRow`).
- The private key lives only in one in-memory map in the worker and is deleted when the room is closed or dropped (`mediator/crypto.ts` `KeyVault`, `mediator/worker.ts` `drop`).

**Sealed results and contacts** (`alg: "ECDH-ES+A256GCM"`):

- Each seat gets a P-256 key pair on create or join. The private key (PKCS8) is stored only wrapped with AES-256-GCM under a key derived from the seat token by HKDF-SHA-256 (`fn/core.ts` `newSeatResultKey`, `seatWrapKey`).
- A result or contact is sealed to the seat's public key: ephemeral P-256 ECDH, HKDF-SHA-256, AES-256-GCM with a 12-byte IV and a 128-bit tag, bound to `cbr1-result|<code>|<seat_id>` or `cbr1-contact|<code>|<seat_id>` (`fn/core.ts` `sealToSeat`, `boxKey`, `resultAad`, `contactAad`).
- The plain result texts never reach the store: the server seals each view before the write (`fn/rooms.ts` `mResult`, `mContact`).
- To open a result the seat presents its token; the server unwraps the seat key in memory and never stores it (`fn/rooms.ts` `result`, `fn/core.ts` `unwrapSeatKey`, `openSealed`).

**Tokens.** A seat token is 32 random bytes; the store keeps only its SHA-256, compared in constant time (`fn/core.ts` `newToken`, `sha256Hex`, `ctEqual`, `fn/rooms.ts` `seatAuth`, `seatOf`).

## 5. Retention purge

| When | What is removed | Source |
|---|---|---|
| Room closes (any reason, timeout included) | Questions, notices, the plan; every answer row of the room | `fn/rooms.ts` `closeDoc`, `mutate`, `fn/store_pg.ts` `deleteAnswers` |
| Room closes, worker side | The room's private key, decrypted answers and profiles | `mediator/worker.ts` `close`, `drop` |
| `closed_at` + 60 minutes (default `resultMinutes`, config key `result_minutes`) | Sealed results, sealed contacts, every wrapped seat key, the goal, the title, the display names, the mediator's public key and its fingerprint. Answer rows are deleted again. `purged_at` is set | `fn/rooms.ts` `purgeDue`, `purgeDoc`, `mutate`, `fn/core.ts` `DEFAULT_LIMITS` |

The purge is not a timer. It runs on the next access to the room and on every mediator poll, which lists up to 50 due rooms per call (`fn/rooms.ts` `load`, `work`, `fn/store_pg.ts` `listPurgeDue`). After the window `room_result` answers `result_expired: true` even before the purge has run (`fn/rooms.ts` `result`).

What stays after the purge: the room code, template, roles, state, close reason, times, seat ids, token hashes, counters and the seal hash (`fn/rooms.ts` `purgeDoc`, `fn/core.ts` `RoomDoc`).

Rate-limit counters hold a truncated SHA-256 of the caller's network address for one ten-minute window; rows of earlier windows are deleted on the next count (`fn/rooms.ts` `callerId`, `hit`, `deploy/migration_v2.sql` `cbr_rate_hit`).

## 6. Checks in the mediator

- Quarantine: one model call per seat sees that seat's raw answers only and returns a closed-schema profile, with a repair step before validation (`mediator/worker.ts` `quarantine`, `mediator/schemas.ts` `repairProfileRaw`).
- Verbatim-span check: an outgoing item that repeats 20 or more characters of another seat's answer is replaced by a fixed sentence (`mediator/text.ts` `SPAN`, `mediator/checks.ts` `SpanGuard`, `mediator/worker.ts` `WITHHELD`).
- Filters refuse contact details, requests for secrets and instruction patterns in questions and outgoing texts. The file calls this hygiene, not proof (`mediator/filter.ts`). The server refuses contact details on its side too (`fn/core.ts` `assertNoContact`).

## 7. Known limits and open points

- The operator of the mediator worker and the provider of its model can read the answers; the Edge Function handles each answer in readable form before it encrypts it (`README.md`, section "Honest limits").
- The `xai` backend (default model `grok-4`) is tested against a mock only and was not called for real in this snapshot (`mediator/backends/xai.ts`).
- `README.md` in the snapshot still speaks of "nine tools"; the code has eleven (`fn/mcp.ts`). Its section "What stays in the room" describes the purge before the security fix round; the code is as in section 5 above (`fn/rooms.ts`).
- Deleted rows can live on in Postgres dead tuples, the write-ahead log and provider backups; this was not checked (`README.md`, `deploy/DEPLOY.md` section 10).
