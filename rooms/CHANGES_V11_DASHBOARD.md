# CHANGES v11: guard profiles, room transcript, dashboard (20.12.2026, testing phase)

The owner's brief: a transparent room view for testing, "raw text but also ... short summaries", and the security
measures kept but switchable, "even if they are less secure ... we are just testing". All of this may be removed later.
`strict` stays the default; with no new flag the mediator behaves exactly as in v10. Mock backend only, zero model calls.

## 1. Guard profiles (`mediator/guards.ts`)

`--guard strict|shadow|open` (default strict), per-switch overrides `--guards copy=off,rephrase=shadow` (on | shadow | off).
- strict: every switch on (v10 behaviour).
- shadow: every switch evaluates; a hit is written to the transcript as `would_withhold` and the text goes out unchanged.
- open: the switches are off and evaluate nothing.

| switch | what it restricts | where (worker.ts) |
|---|---|---|
| copy | 20+ character spans and distinctive tokens of another seat's answers in result lines | `lineOk` (SpanGuard kinds window, token) |
| private | private words (v8 D2) in lines other readers get | `lineOk` (kind word) |
| filter | instructions and secret asks in result lines and whole texts | `lineOk`, `textOk` |
| names | display names in no-name lines (steps, profile lines, blocks) | `lineOk` with `names`, rephrase `hardOk` |
| price | price amounts in lines; price answers kept out of the quarantine call | `lineOk`, `hardOk`, `quarantine` |
| money | money talk in work-order lines | `lineOk` with `money` (work order) |
| echo | lines that only restate the goal (repair, then drop) | `echo()` at every former `isGoalEcho` call |
| rephrase | the v9 extra call; runs only while copy is on | `rephrasePass` |
| instruction | v8 D3 item handling (retry, refuse) | `callChecked` |
| weak | the host's weak-agent count and the weak seat's own line | `hostCounts`, `postResult` |

Fixed in every profile (listed in `FIXED_GUARDS`, printed at start-up): contact details in results (the server refuses
such a result), consent before a contact exchange, the black box (one seat per quarantine call, aliases, shuffle), the
question filter (a question is asked or not; the server checks it too), the not-part line (the server enforces it), the
result format and the price line, schema validation, the caveat rule, call budgets and spend caps, owner-only permissions.

The profile is printed as a table at start-up (stderr), is in `mediator_start` (`guard_profile`, `guards`) of the log and
the log file, and in every transcript's `meta` and `result` events.

## 2. Transcript (`mediator/transcript.ts`)

`--transcript-dir DIR` (off by default): `DIR/<room code>.jsonl`, one JSON object per line, appended with one write per
event while the room runs. Every event has `ts`, `room`, `t`:
- `meta` (template, title, goal, stance, auto_act, seats [{seat_id, name, role, is_host, left}], guard_profile, guards,
  backend, model, summaries); `seats` when the seat list changes.
- `question` {round, seat, qid, key, text}: round 1 from the snapshot, rounds 2, 3, seal and consent as posted.
- `answer` {round, seat, qid, key, question, answer, unknown, confidence, evidence, contact?} after decryption.
- `model_call` {purpose, attempt, ok, seconds, ms, engine, model, usage (tokens and USD when the backend reports them:
  anthropic), retry_reason, error, output}; summaries calls carry `outside_budget: true`.
- `line` {where, readers, text, decision kept | withheld | would_withhold | rephrased, guards, rephrased?}: every result
  line at composition (`item`, `seat_line`, `work_order`, `block`), the goal-echo, weak-note and whole-text decisions,
  and each restatement of the rephrase pass.
- `guard` {guard: instruction, decision would_retry_or_refuse, ...} in shadow mode.
- `result` {audiences, not_part, seal, guard_profile[, aborted]}: the texts exactly as sealed and posted.
- `event`: every worker log event of the room (stages, refusals, closes), as in the log.
- `summaries` {round, how, items [{qid, kind question | answer, summary}]} with `--transcript-summaries`: one call per
  round (purpose `summarize`, outside the room's call budget, never retried, in the background); a mock backend, or a
  failed call, gives the first sentence cut to 20 words.

## 3. Dashboard (`dashboard/`)

`deno run -A dashboard/main.ts --transcript-dir DIR [--port 8788]` (8787 is the local rooms server). 127.0.0.1 only, no
external assets (it serves `web/styles.css` from disk). Room list; per room a timeline with one lane for the mediator and
one per seat, summaries or raw text, stage events on or off, guard decisions marked (red withheld, amber would withhold),
the model output behind "details", the final texts of all audiences side by side, counts (rounds, questions, answers,
model calls, model seconds, elapsed, tokens, USD, lines kept, rephrased, withheld and would-withhold per guard). It
re-reads every 2 s. A banner says it shows every participant's answers. `dashboard/demo.ts --transcript-dir DIR` runs one
fictional mock room (`--fixture`, `--guard`, `--guards`) to try it.

## Tests

`tests/mediator/v11_guards_test.ts` (profile parsing and overrides, the start-up table, the writer, a torn line, the
first-sentence cut, the dashboard counts); `tests/e2e/v11_transcript_test.ts` (one service_fit room under strict, shadow
and open with a backend that copies an answer phrase into a reason: withheld, would_withhold and printed, printed with
nothing evaluated; then the dashboard's page, room list and room data).

## Limits

- The transcript is plaintext with every answer and contact. It is never sent anywhere; whoever runs the mediator can read it.
- shadow and open change what participants receive: run them only in rooms of testers who were told.
- A line may be recorded more than once (the same line in several audiences, the host's note composed per audience).
- `summarize` with a real backend counts against the process's call caps (`--max-calls`, `--total-calls`, runs.jsonl),
  only not against the room's budget. Not tried live.
