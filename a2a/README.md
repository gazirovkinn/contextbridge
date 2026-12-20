# a2a/: the action layer (owner: Dima)

Stage 3 of `docs/MEGAPROJECT.md`. After a room, people's agents act through A2A 1.0 (Agent2Agent).

## What goes here
1. **Room result → A2A tasks.**
   - Parse a seat's result. The "Your next steps:" bullets and the ```` ```build-brief ```` block are described in `docs/MEGAPROJECT.md`, "Contracts".
   - Turn each step into an A2A task "card":
     - id;
     - state `submitted`;
     - a message with the step text;
     - metadata `{room_code, source: "next_step" | "build_brief"}`.
   - A build brief becomes one task whose `DataPart` holds the parsed brief.
2. **Agent Cards.**
   - One for the ContextBridge room service: skills "create a room", "join on behalf of a person", "report the result".
   - One example card for a marketplace service: the GEO Lab skill `geo_audit`, matching `docs/CONTRACT.md`.
3. **A small A2A endpoint**, JSON-RPC as in the A2A spec: send a message, get a task, and optionally stream. Use it to hand tasks to a service agent and read back its artifacts.
4. **Tests** with mocks. A smoke test against the live MCP endpoint may call only `contextbridge_help`.

## Rules
- No action without the person's yes. The `auto_act` flag in the room result says what the host allowed.
- Fictional data only. No keys in code.
- Check the current A2A method and field names at a2a-protocol.org, and cite the URL in your code comments.

## Status
| Piece | State | Where |
|---|---|---|
| Room result → conclusions: "Your next steps:" bullets and the `build-brief` block, exact contract | done, tested on the real results in `demo-kit/artifacts/` | `src/result.ts` |
| Conclusions → A2A task cards: one per step, one for the brief with a data part | done | `src/tasks.ts` |
| Agent Cards: room service, mock GEO Lab service (`geo_audit`) | done, files generated from the code | `cards/`, `src/server.ts`, `src/geo_agent.ts` |
| A2A JSON-RPC endpoint for any agent here: `SendMessage`, `GetTask`, `ListTasks`, `CancelTask`, SSE streaming | done | `src/server.ts`, `src/a2a.ts` |
| Mock GEO Lab service agent: answers `geo_audit` with `docs/stub_geo_report.json` as an artifact | done, a stand-in that measures nothing | `src/geo_agent.ts` |
| Hand a card to a service agent, only after the person's yes | done for one card and one agent | `src/dispatch.ts`, `src/client.ts` |
| Room over A2A (join and create a room from an A2A client) | prototype, never run against a real room | `src/bridge.ts`, [`BRIDGE.md`](BRIDGE.md) |
| Service registry and matcher, a stand-in for the marketplace (stage 4): ranks services for a card by skill id, tags and keywords, with a reason; no model | done, tested on `fixtures/` and `demo-kit/artifacts/` | `registry/registry.json`, `src/registry.ts` |
| Report back (stage 5): a review room goal that starts with `Review:` and a status table | done; a person pastes the goal into the room site, the code creates no room | `src/report.ts` |
| Loop (stage 5): read the `review-verdict` block, mark accepted tasks or make new task cards, iteration cap | done, tested on fictional review results; the mediator side is being added in `rooms/` | `src/loop.ts` |

## Run
From this folder. Node 22.18 or newer (it runs TypeScript directly, tested on 24.18), no dependencies, no install step.

```
npm test                 # 57 tests, mocks only
npm run test:live        # 1 test, calls only contextbridge_help on the live endpoint
npm run demo             # room result -> task cards -> skill match, then stops and waits for the yes
npm run demo -- --yes    # the same, sends the one approved task to the mock GEO Lab agent, then goes on:
                         # registry match -> review goal -> review with changes -> new task -> second run -> accepted
node src/cli.ts match fixtures/fictional_geo_room_result.json             # candidates and reasons per task
node src/cli.ts report fixtures/fictional_room_tasks.json                 # review room goal and status table
node src/cli.ts loop fixtures/fictional_room_tasks.json fixtures/fictional_review_changes_requested.txt
node src/cli.ts loop fixtures/fictional_room_tasks.json fixtures/fictional_review_accepted.txt
npm run cards -- ../demo-kit/artifacts/YQ15ERTK-host-result.json --room YQ15-ERTK
npm run cards -- fixtures/fictional_geo_room_result.json --room DEMO-0001 --json
npm run geo-agent        # the mock GEO Lab agent on 127.0.0.1:8791
```

`cards` reads either a saved `room_result` answer (JSON with `result.for_you`, `result.shared`, `auto_act`) or a plain result text.
`match`, `report` and `loop` read a list of task cards (a JSON array or `{ "tasks": [...] }`); `match` also takes a room result.
`loop` reads the review room's result as a plain text or a saved `room_result` answer (it uses `result.shared`), takes
`--max-iterations N` (default 3) and `--json`.

## How a card looks
A card is a standard A2A task that nobody has started:

```json
{
  "id": "...",
  "contextId": "one per room result",
  "status": { "state": "TASK_STATE_SUBMITTED", "timestamp": "..." },
  "artifacts": [],
  "history": [{ "messageId": "...", "role": "ROLE_USER", "parts": [{ "text": "the step" }], "taskId": "...", "contextId": "..." }],
  "metadata": { "room_code": "ABCD-EFGH", "source": "next_step", "index": 1, "auto_act": false }
}
```

The build brief card has two parts: a text line and `{ "data": { title, problem, users, must_have, not_now, stack, done_when }, "mediaType": "application/json" }`.

## Registry entry
`registry/registry.json` is `{ "version": 1, "note"?, "services": [...] }`. Every field below is required and no other field is allowed:

```json
{
  "id": "geo-lab-mock",
  "name": "GEO Lab (mock service agent)",
  "agent_card": "a2a/cards/geo-lab-mock.json",
  "protocol": "A2A-JSONRPC",
  "state": "mock",
  "cost": "Free. Serves the stub report from docs/stub_geo_report.json and calls no engine.",
  "skills": [
    {
      "id": "geo_audit",
      "description": "How AI engines mention an offer URL against its competitors ... Stub data.",
      "tags": ["geo", "ai-visibility", "audit", "competitors"],
      "keywords": ["ai answers", "ai engines", "mention rate", "share of voice", "visibility"],
      "input": { "required": ["url"], "optional": ["market", "language", "depth"] }
    }
  ]
}
```

- `agent_card`: a path from the repository root or an http(s) URL. A test checks that skill ids and tags agree with the card file.
- `protocol`: `A2A-JSONRPC` or `MCP`. Only `A2A-JSONRPC` services can take a card through `dispatch()`. The real GEO Lab is `MCP`, so it is listed and ranked, but a person runs it.
- `state`: `mock` (stand-in, demo data), `local` (code in this repository, not a running endpoint) or `live`.

`match(task, registry)` rules, with no model: a skill is a candidate when the task names its id, or when at least two of its tags and keywords appear. The task text counts more than its data part (id 10 against 4, tag 2 against 1, keyword 1). Words inside URLs do not count. A match only through the data part (for example a build brief that mentions an audit) is marked `fit: "part"`. Ties go to live, then local, then mock. The only input read from the text is a URL. Each candidate has a plain `reason`; a task that fits nothing gets an empty list and the reason. A real marketplace can replace this module behind the same answer.

## Review room: goal and verdict
`report` builds the goal of a review room. It starts with the line `Review:` (the mediator treats an open room with such a goal as a review room), then lists what was asked (step texts, build brief titles) and what came back. A GEO report is summarised as its headline numbers, the top gaps and the top three recommendations, and stub data is marked `STUB DATA, not a measurement`. URLs other than the measured offer's own URL, e-mail addresses and phone numbers are replaced; competitors appear as numbers, not names. The goal stays under the room limit of 2,000 characters.

The mediator puts exactly one block into the shared part of a review room's result:

````
```review-verdict
verdict: accepted | changes_requested | undecided
reasons:
- one short line each, 1 to 5 lines
requested_changes:
- one short line each, 0 to 5 lines
```
````

`loop` parses it strictly: no block, two blocks, an unclosed block, an unknown or missing verdict, `changes_requested` without changes, or `accepted` with changes means no verdict, and nothing new happens. Lines are cut to 300 characters and lists to 5, with a note. Then:
- `accepted`: finished tasks get `metadata.review: "accepted"`. Nothing new is created.
- `changes_requested`: one new card per change, `TASK_STATE_SUBMITTED`, metadata `{ room_code, source: "review", index, iteration: n+1, parent_task_id | parent_room_code, parent_reason, auto_act }`. A change belongs to a task when it holds its id, names its number in the review list ("result 1", "step 2", "#3"), or shares at least two content words with exactly that task; otherwise it belongs to the room. New cards go through the same `match()` and the same `dispatch()` rule: the person's yes for each.
- `undecided` or broken: nothing new, a note that the people must decide.
- Iteration cap: a parameter, default 3 (a choice of this prototype). At the cap no new tasks are created and the note says so.

## What is deliberately strict
- `dispatch()` refuses without `ownerApproved: true`, also when the room had `auto_act` on: sending a step to another agent is contacting someone.
- The result text is data written from other people's answers. The parser cuts it into fields and caps their size. Where the text breaks the contract it reports a note instead of guessing.
- The mock GEO Lab agent has a closed input shape (unknown fields are rejected), never fetches the URL it is given, and marks its report `data_source: "stub"`.
- Requests without `A2A-Version: 1.0` are refused, because the spec reads a missing header as version 0.3.

## Not done
- Nothing here was run against a real room, the real GEO Lab or a real A2A client or SDK.
- Skill matching is by skill id, tags and keywords, and the only input read from a step is a URL. A request like "with German-language prompts" reaches the service as text, not as input. A real agent would choose the skill and fill the input.
- One card goes to one agent. There is no queue, no retry, and tasks live in memory or in a JSON file. The registry is a file in this repository, not a marketplace.
- The review loop was run only on fictional review results written by hand. The code creates no room: a person pastes the goal and gives the result back to `loop`.
- The fixture with a GEO step is hand-written and fictional. The real demo results have no step that names a service.
- The GEO card here describes the mock, which really serves JSON-RPC. The real GEO Lab serves MCP (`docs/CONTRACT.md`), so its own card must not be replaced by this one.
