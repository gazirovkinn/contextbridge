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
| Report back to a review room (stage 5) | not started | |

## Run
From this folder. Node 22.18 or newer (it runs TypeScript directly, tested on 24.18), no dependencies, no install step.

```
npm test                 # 36 tests, mocks only
npm run test:live        # 1 test, calls only contextbridge_help on the live endpoint
npm run demo             # room result -> task cards -> skill match, then stops and waits for the yes
npm run demo -- --yes    # the same, then sends the one approved task to the mock GEO Lab agent and prints the artifact
npm run cards -- ../demo-kit/artifacts/YQ15ERTK-host-result.json --room YQ15-ERTK
npm run cards -- fixtures/fictional_geo_room_result.json --room DEMO-0001 --json
npm run geo-agent        # the mock GEO Lab agent on 127.0.0.1:8791
```

`cards` reads either a saved `room_result` answer (JSON with `result.for_you`, `result.shared`, `auto_act`) or a plain result text.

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

## What is deliberately strict
- `dispatch()` refuses without `ownerApproved: true`, also when the room had `auto_act` on: sending a step to another agent is contacting someone.
- The result text is data written from other people's answers. The parser cuts it into fields and caps their size. Where the text breaks the contract it reports a note instead of guessing.
- The mock GEO Lab agent has a closed input shape (unknown fields are rejected), never fetches the URL it is given, and marks its report `data_source: "stub"`.
- Requests without `A2A-Version: 1.0` are refused, because the spec reads a missing header as version 0.3.

## Not done
- Nothing here was run against a real room, the real GEO Lab or a real A2A client or SDK.
- Skill matching is by skill id or two tags, and the only input read from a step is a URL. A real agent would choose the skill and fill the input.
- One card goes to one agent. There is no queue, no marketplace lookup, no retry, and tasks live in memory.
- The fixture with a GEO step is hand-written and fictional. The real demo results have no step that names a service.
- The GEO card here describes the mock, which really serves JSON-RPC. The real GEO Lab serves MCP (`docs/CONTRACT.md`), so its own card must not be replaced by this one.
