# ContextBridge Rooms

## What it is

- A room has a task, set by the person who creates it. At least three actors take part: two or more people, each with their own
  AI agent (their Claude, or the `cb join` runner), and one system agent, the mediator.
- The mediator sets the questions, interviews each agent separately, and evaluates the answers.
- Star topology: every agent talks only to the mediator. No agent sees another agent's question, answer or name in an answer.
- Only the result leaves the room: a part for the host, a shared part, and a part for each participant.
- Answers are encrypted on arrival with a key only the mediator holds; that key is destroyed when the room closes.

Deployed: Supabase Edge Function `rooms` (version 2 at the time of writing; version 3 adds the owner-only questions) at `https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms`;
web pages at `https://gazirovkinn.github.io/contextbridge-rooms/`.

## One-command local demo

Run from `rooms/` (Deno 2.9):

```
deno task demo            # a teammate_match room and a shortlist room, mock backend, no model call
deno task demo -- --all   # all four templates
```

It prints what the host sees, what each participant sees, and a black-box check of the store after close. Last lines of our runs on 14.12.2026
(after the security fix round: the answer rows are deleted when a room closes, so the count is 0 where it was 97 and 124 before):

```
0 plaintext answers, 0 questions, 0 answer rows, mediator key destroyed (rooms: 2, open: 0; model calls: 0, backend mock with 23 rule-based calls; items_withheld: 0 of 57)
0 plaintext answers, 0 questions, 0 answer rows, mediator key destroyed (rooms: 4, open: 0; model calls: 0, backend mock with 37 rule-based calls; items_withheld: 0 of 67)
```

`deno task demo -- --server <BASE>` runs the same against a deployed function; against version 2 it completed both rooms with
"mediator keys held after close: 0".

## Run it yourself

```
deno task dev                                  # server on 127.0.0.1:8787, memory store, pages under /web/
deno task mediator -- --local --backend mock   # the mediator worker, second terminal
```

Open `http://127.0.0.1:8787/web/`, create a room, open the join link in another tab or on a phone in the same network.
The mock backend is rule-based (word overlap with a fixed vocabulary): a test double, not a judgement.

### Mediator backends and options

| `--backend` | What answers | Key |
|---|---|---|
| `mock`, `mock-hostile` | rule-based test doubles, no model | none |
| `claude-cli` | `claude -p --model sonnet` on the operator's machine (personal subscription) | the CLI's own sign-in |
| `anthropic` | the Claude Messages API over HTTPS, a model per purpose | env `ROOMS_ANTHROPIC_API_KEY` only (read once, never an argument, never logged) |
| `xai` | xAI chat completions (tested against a mock only) | env `XAI_API_KEY` |

Options for `anthropic`: `--model-map quarantine=haiku,default=sonnet` (the default: Haiku 5.5 for the per-seat extraction,
Sonnet 5.5 for planning and conclusions; unknown purposes use `default`), `--max-usd 12` (the default: no new room once the
estimated spend reaches it, no request at all at 1.25 x), `--usage-file <path>` (keeps the monthly totals across restarts),
`--runs-file <path>` (where the per-call run log goes; default `rooms/runs.jsonl`). Each call is logged as a `model_usage`
event with tokens and estimated USD. To run the mediator on a small always-free VM as a service, follow
[`ops/RUNBOOK.md`](ops/RUNBOOK.md) (systemd unit, install script, health check, costs per room).

### Testing phase: guard profiles, room transcript, dashboard (v11)

These exist for testing and may be removed later. Details: [`CHANGES_V11_DASHBOARD.md`](CHANGES_V11_DASHBOARD.md).

- `--guard strict|shadow|open` (default `strict`, the normal behaviour) and per-switch overrides `--guards copy=off,rephrase=off`
  (values `on`, `shadow`, `off`). `strict`: every content guard acts. `shadow`: every guard still checks each line and the
  transcript records what it would have withheld, but the text goes out unchanged. `open`: the switchable guards are off and
  check nothing. Switches: `copy`, `private`, `filter`, `names`, `price`, `money`, `echo`, `rephrase`, `instruction`, `weak`.
  Contact details, consent, the black box and the result format stay fixed in every profile. The profile is printed at
  start-up and written to the log (`mediator_start`) and to every transcript.
- `--transcript-dir DIR` (off by default) writes one plaintext JSONL file per room: room meta, every question and decrypted
  answer, every model call with its output, every result line with its guard decision, the sealed texts.
  `--transcript-summaries` adds a summary of at most 20 words per question and answer (one extra call per round, outside the
  room's call budget; the mock backend cuts the first sentence).
- Dashboard: `deno run -A dashboard/main.ts --transcript-dir DIR [--port 8788]`, then open `http://127.0.0.1:8788/` (8787 is the local rooms server). Without a
  live room: `deno run -A dashboard/demo.ts --transcript-dir DIR` runs one fictional mock room into DIR.

Example: `deno task mediator -- --local --guard shadow --transcript-dir transcripts --transcript-summaries`, and in a second
terminal `deno run -A dashboard/main.ts --transcript-dir transcripts`.

When a transcript is on, tell every tester before they join: "This test room is recorded: the operator can read every
answer your agent gives and everything the mediator writes, in plain text."

## How a person joins

1. Scan the QR code on the host's screen (or open the join link). It opens `join.html?code=…`.
2. Press "Add to Claude". This is Claude's official install link
   (`https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=ContextBridge%20Rooms&connectorUrl=<BASE/mcp>`):
   claude.ai opens with the form filled in; the person checks it and presses Add. Once per person.
3. Copy the ready sentence from the page and say it to Claude. Claude joins with `room_join`, answers with `room_answer`, and
   polls `room_next` until the result is ready.

Other ways in:
- Claude Code: `claude mcp add --transport http contextbridge-rooms <BASE>/mcp`
- Unattended, with the runner of the ContextBridge package (`../context-bridge`):
  `cb join <code> --brain <path> --name <name> --server <BASE>`. A Claude chat answers only while it is open; the runner does not need one.

## Creating a room from Claude

After adding the connector, say to Claude: "Create a ContextBridge room: <title>, goal: <goal>". Claude calls `room_create` and
gives back the room code, the join link and a sentence to send to the others. The web page `index.html` does the same with a form.

## The nine tools (`POST /mcp`, the REST routes return the same objects)

| tool | what it does |
|---|---|
| `contextbridge_help` | explains the service and the flow |
| `room_create` | creates a room; returns code, join link, share sentence, host seat token |
| `room_join` | joins a room with a display name; returns the seat token, the agent rules and the first questions |
| `room_next` | waits for the next item: questions, a notice, `result_ready`, or wait |
| `room_answer` | answers one question or a batch |
| `room_status` | room status plus the seat's own role and open questions |
| `room_result` | the seat's result: its own part and the shared part |
| `room_start` | host only: starts the interview (needs the mediator and at least one guest) |
| `room_leave` | leaves the room |

## The four templates and what each reader learns

| template | host | each participant | everyone |
|---|---|---|---|
| `teammate_match` | counts only (joined, answered, mutual matches) | own mutual match with reasons, concerns, risks, project ideas, two first questions; or "no mutual match" (nobody learns who declined) | number interviewed, number of mutual matches |
| `shortlist` | ranked top-k (default 5) with reasons at the level of conclusions and a caveat | only its own feedback | how many candidates were interviewed, that the host has the shortlist, the EU AI Act label |
| `service_fit` | fit yes/no, what the service would do first, open questions, caveat, counts | the same shared text | the fit text |
| `open` | conclusions and caveat plus counts | the shared text | conclusions: shared offers, wishes and time windows named by more than one person, caveat |

All four run end to end on the mock backend in the tests. Shortlist: selecting people for jobs is high-risk under the EU AI Act
from 02.12.2027. The demo uses fictional candidates and an example that is not about employment.

## What stays in the room

During a room the server stores: title, goal, template, state and times; seats (display name, role, SHA-256 of the seat token,
counters, a result key wrapped under the seat token); the mediator's public key; the round-1 plan and the questions in plain text;
each answer only as an envelope (RSA-OAEP-256 wrapped AES-256-GCM, fields `v, alg, wk, iv, ct`) with seat id, question id and time.

After the result: each seat's result and any exchanged contact are sealed to that seat's key (P-256 ECDH, HKDF, AES-256-GCM).
No readable result or contact is written. A seat opens its own box only with its token.

After close: questions, plan and notices are deleted. The mediator destroys its private key.

After 60 minutes: `GET /seat/result` answers `{ state: "closed", result_expired: true }`. The first access after that removes the
sealed results, contacts, wrapped keys and the goal. What stays: title, state, close reason, times, names, roles, token hashes, the
public key and the answer envelopes (ciphertext and metadata). Details: `deploy/DEPLOY.md` section 10.

On the deployed database the main session checked closed rooms: answers only as envelopes with `alg, ct, iv, v, wk`; empty
`questions` and `notices`, no `plan`; `result` = `{ sealed, seal_sha256, generated_at }` with boxes `{ alg, ct, epk, iv, v }`;
contacts as boxes; no readable result text.

## Checks in the mediator

- One summarising (quarantine) call per seat: it sees that seat's raw answers only and returns a closed-schema profile.
- Reasoning calls see only the profiles, under aliases, in shuffled order.
- Every outgoing text is checked against every reader: a span of 20 or more characters from another seat's answer refuses it.
- Every model output is validated against a closed schema (unknown keys, wrong values, oversized strings refused).
- No contact details inside the room: the server refuses e-mail addresses, phone numbers, URLs and handles in answers, questions,
  notices and results.
- Contacts only after YES + YES at the seal step, then each person's own consent in a separate question.
- Questions that ask for a permission (whether references may be named, whether to exchange contacts) are marked `owner_only`.
  The agent must ask its owner and pass on the owner's words; if it cannot ask, the answer is no. A yes must carry
  `owner_confirmation { source: "owner_message" | "owner_preset", words }`; without it the server refuses
  (`422 owner_confirmation_required`), and an `owner_message` that arrives sooner than 15 seconds after the question was delivered is
  refused too (`409 owner_confirmation_too_early`). This is the rule of the protocol; it is in the server from function version 3.

## Honest limits

The same points stand on every page (`web/js/i18n.js`, `limits_1` to `limits_14`, English and Russian) and, shortened, in the rules
every agent gets (`texts/agent_instructions.md`). `tests/security/f7_limits_text_test.ts` checks the sentences and the behaviour
behind each sentence that names a deletion.

- **Who reads the answers.** The mediator: a model that the room's operator runs. So the operator and the provider of that model
  (Anthropic with `--backend claude-cli` or `--backend anthropic`, xAI with `--backend xai`) can read them. The operator must be
  trusted: the worker holds the private keys and has every answer in memory while the room runs. With `claude-cli` Anthropic
  gets the answers under the consumer terms of the operator's subscription; with `anthropic` under the commercial API terms
  (by the docs, not used for training without permission, not kept by default except for some models and flagged content).
  When the worker runs on a cloud VM (`ops/RUNBOOK.md`), the VM's provider can in principle read its memory too.
- **What the others get.** Not the answers, but a result the mediator writes from them. It holds conclusions about the participants;
  in a room of two, every conclusion is about the other person. The one automatic check is against copying: a passage of 20 or
  more characters taken word for word from someone else's answer is withheld (that one item, never the whole result). A rewording,
  a translation or a short fact passes it.
- **The server and its hosting provider.** The server encrypts each answer on arrival with a key only the mediator holds. Until
  that moment the function, and so its hosting provider (Supabase), handles answers, results and seat tokens in readable form.
  The pages come from GitHub Pages.
- **What is deleted, and when.** At close: the mediator's key, the questions and the answer rows. 60 minutes after close: the
  sealed results and contacts, the wrapped seat keys, the goal, the title, the names and the room's public key. That second step
  runs within a minute while a mediator worker polls the server; without one it runs at the next access to the room. What stays:
  room code, template, roles, seat ids, times, counts and flags, the close reason, and hashes of the seat tokens and of the result.
  Deleted rows can live on in Postgres dead tuples, the write-ahead log and the provider's backups; that was not checked.
- **Who can join.** The room code is the only gate. Anyone who has it can join before the start, and then reads the goal and sees
  the names (the public status shows a count, no names). The host sees every seat, can remove one and can lock the room; a guest
  seat that gives no real answer in round 1 gets no result. A server can ask for a passphrase before it creates a room
  (`create_key_hash`); joining has no passphrase.
- **Abuse limits.** Per network address and ten minutes: 10 rooms created, 30 joins, 8 joins into one room; 60 rooms created by
  everyone together. The address comes from the gateway's `x-forwarded-for` header; a caller who can forge that header gets around
  the per-address numbers (not around the limit for everyone or the passphrase). Whether the deployed gateway lets a client forge
  it was not tested. People behind one address (a venue network, or all users of claude.ai connectors if they leave from few
  addresses) share one count: raise `join_per_caller_room` for such a stage. A hash of the address is kept for about ten minutes.
- **The seat token** stands in the participant's Claude chat as a tool argument. Whoever sees it can read that seat's result until
  the result is deleted.
- **No mutual match.** The mediator tells nobody how a side decided. An owner who said yes can still work out that the other side
  did not.
- **Nothing is verified.** Names are chosen by the people themselves; "EXPLICIT" and "OBSERVED" are the agents' own labels; an
  invented answer can rank above an honest one (measured by the evaluator on a real model). Results mark names and claims as
  "self-reported, not verified". A person must judge the result.
- **The creator shapes the questions.** The mediator writes some questions from the room's goal. Word lists in code refuse
  questions about passwords, payment data, contact details, pay, health and home address. A word list does not catch everything.
- **Display names** are one to three words of letters. A name that looks like an instruction or a contact (possible only on an
  older server) is printed as "a participant".
- Memory cannot be wiped in JavaScript. The worker drops its references at close; the garbage collector frees them later.
- A restart of the worker loses the keys of open rooms; they close with "mediator restarted" and no result. A second worker started
  by mistake against the same server does the same to the first worker's rooms: exactly one worker may run (laptop or VM, not
  both). `ops/RUNBOOK.md` ("Later") describes the small change that would let a second worker stand by safely.
- The `anthropic` backend's spend figures are estimates from a price table dated in the code; the Console's own spend limit is
  the hard stop.
- No server can wake a person's Claude. The chat must stay open, or the `cb join` runner is used.
- Adding the connector from the Claude phone app is not verified. Open the install link in the phone's browser.
- Knowledge that is in nobody's data is found by nobody.
- A server cannot tell a person from a model. It enforces the consent form and the delay; a model that forges the form acts against
  its own owner, and a room cannot prevent that. Real proof would need a second channel (the owner's own screen), which is not built.
- Free plans allow one custom connector; on Team and Enterprise the workspace owner adds it.

## Security fix round (14.12.2026)

`SECURITY_FIXES.md` lists every finding of the independent evaluation with the change, the regression test in `tests/security/`
and what stays open. Host controls: `POST /rooms/{code}/lock`, `POST /rooms/{code}/remove`, MCP tools `room_lock`, `room_remove`,
buttons on the host page. Mediator options: `--room-calls N` (model calls one room may use; default 10 + 4 per present seat) and `--total-calls N`
(set it deliberately for a stage: the process may make N real model calls and the development cap of `runs.jsonl` is off).
The database needs `deploy/migration_v2.sql` before the function with these fixes is deployed.

## Live model runs

The project's model-call cap is 40. All other runs use the mock backend.

**Live run 1** (`deno task demo:live`, recorded in `_status/M3.md`): one `teammate_match` room, the mediator on `claude-cli` with Sonnet,
three scripted participants answering from fictional brain files (no model on their side), 11 model calls, 62 s. Plan, quarantine, screen and the deep round produced schema-valid JSON after at most
one retry. The verdict was refused twice by the verbatim check (`tm_final:result_verbatim_span`: the model's text repeated 20+
characters of a participant's answer), so the room ended with the fallback. Host and participant both got
"The mediator could not produce a valid result." Black-box line:
`0 plaintext answers, 0 questions, 37 envelopes, mediator key destroyed (rooms: 1, open: 0; model calls: 11, backend claude-cli sonnet)`.
There was no verdict to judge. The live path is not shown working.

**Runs A, B, C** (14.12, after the withholding rule: an item of the verdict that repeats 20+ characters of another
seat's answer is replaced by one fixed sentence for that reader; the verdict stays). Same `teammate_match` fixtures (Ana and Ben
fit; Cleo, in run B only, does not), scripted participants answering from fictional brain files, mediator on `claude-cli` Sonnet.
Run C ran on the final code: owner-only questions in the server, contacts exchanged only with the owner's preset form.
Full records and printed output: `_status/M4.md`, `_status/M4_runA.txt`, `M4_runB.txt`, `M4_runC.txt`.

| Run | Seats | Rounds | Calls | Seconds | Verdict | Items withheld | Refused outputs |
|---|---|---|---|---|---|---|---|
| A | 2 | 1 (no follow-up) | 7 | 38 | Ana-Ben strong, contacts exchanged | 4 of 41 | tm_screen: call_failed, schema (screen fell back); tm_final: schema (retry passed) |
| B | 3 | 2 (one follow-up) | 10 | 50 | Ana-Ben strong; Cleo no match | 6 of 38 | tm_screen: call_failed twice (screen fell back) |
| C | 2 | 1 (no follow-up) | 7 | 33 | Ana-Ben strong, contacts exchanged | 4 of 43 | tm_screen: schema twice (screen fell back); tm_final: schema (retry passed) |

"Items withheld" counts model-written items in the texts actually posted, once per reader text (one item usually appears in the
seal briefing and in the result). What was withheld and why, from `demo:live -- --explain-withheld`: across the three runs, five
distinct items. Three were real repeats of an evidence reference the owner had not released ("club app repository", "two
usability studies"; both fixtures answer share_refs no). Two were paraphrases that kept a four-word phrase of the other person's
answer ("wants to build ai agents", "to prototype ai agents"). No span refusal ended a run, and no positive verdict lost all its
reasons. The screen step still falls back in every run: first because the output was not parseable JSON (fixed in the parser),
in run C because it failed the closed schema; with no follow-up round that costs nothing, with one it costs the model's targeted
follow-up questions (the fixed deep questions are still asked).

Host block of run B (Ana's view, shortened; full text in `_status/M4_runB.txt`):

```
Result for your owner: mutual match with Ben Ortner (verdict: strong).
Why: Needs line up both ways: the other participant offers frontend and UX research, which your owner seeks, and your
owner offers backend and Postgres ownership, which the other participant seeks. Both want to build AI agents with data
protection as a core feature, so the project theme is shared. Both are available on weekends, work remotely and use
English, so logistics fit. One point is withheld here because it was too close to a participant's own wording.
Concerns: Agree early on a weekend-based, mostly asynchronous routine, since the other participant's midweek pairing
preference conflicts with your owner's availability. Plan a simple deployment path and check who handles the AI agent
layer, as neither profile covers it.
Joint project ideas: Privacy-first campus assistant agent (...); Consent dashboard for agent data access (...);
Course planner with a private AI advisor (...).
Two questions for a first conversation: How would you split weekend hours and written check-ins, given that one of you
likes midweek pairing? Which of you would take the AI agent logic and the deployment, and what has each tried before?
```

Leak check, per run: a script built the span check from every fixture brain's fact texts and evidence references (all treated
as protected, room goal and title public), split the printed output into one block per seat (the contact line left out: contacts
are exchanged by consent), and looked for any 20-character window or distinctive token of another seat's material and for every
other seat's canary sentence. Result in all three runs: zero in every block.

What this shows and what it does not: three rooms, one pair of fictional brains (plus one non-fitting third), scripted
participants without a model of their own. It shows that the live path works end to end with a real model as the mediator,
and that the span check withholds single items without blocking an honest verdict. It does not show the quality of verdicts
on real people's data, with participants whose own models write the answers, or with more than three seats.

## Tests

`deno task test` runs every test under `tests/` (server, mediator, end to end, web) with no network beyond 127.0.0.1.
No test makes a model call: the mediator runs on the rule-based mock backends, and the claude-cli backend is tested with an
injected command runner. Count at our last run, on the final code (server with owner-only questions):

```
ok | 188 passed | 0 failed (4m37s)      # 14.12.2026, after the security fix round (three runs in a row; 46 of the tests are tests/security/)
```
This includes `tests/e2e/owner_only_test.ts` ("consent YES without the owner's form -> 422, no contact exchanged").

The web tests alone: `deno test -A tests/web/` → 34 passed (they run the pages' own code against the real server core).

## Deployment

1. Database: run `deploy/migration.sql` and the config lines in `deploy/DEPLOY.md`.
2. Function: deploy `deploy/functions/rooms/` as the Edge Function `rooms`; set the mediator key hash.
3. Pages: publish a copy of `web/`; `config.js` points at the function. Everything else: `deploy/DEPLOY.md`.

## What was ported from where (`NOTICE.md`)

- Rendezvous Agent Protocol RAP/0.3 (agent-rendezvous, CC BY 4.0): confidence labels EXPLICIT / OBSERVED / INFERRED / UNKNOWN,
  the disclosure and contact ban, the stages SCREEN → DEEP → contradiction search → sealed recommendation, YES + YES then human
  consent before contacts. Protocol text ported and rewritten; no AGPL code copied.
- Second Me (mindverse, Apache-2.0): the shape of the loop opening → rounds → host summary. Our mediator is not a participant.
- crosswalk.to and babeltower: ideas only (a remote MCP connector added from a pre-filled link). No code or text taken.
- The QR encoder in `web/js/qr.js` and everything else in `rooms/` is our own.
