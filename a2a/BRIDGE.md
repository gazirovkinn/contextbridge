# A2A bridge for ContextBridge Rooms (prototype)

A small Node service that makes a room reachable over the A2A protocol. An A2A client sends one message, the bridge takes a seat in the room over MCP, and the room's result comes back as task artifacts. First piece of stage 3 (`docs/MEGAPROJECT.md`). Fictional data only, no deploy, nothing outside `a2a/` was changed.

## What works (covered by tests against a mocked rooms endpoint)

- **Agent Card** at `GET /.well-known/agent-card.json` with three skills: create a room, join a room on behalf of a person, report the result.
- **JSON-RPC at `POST /a2a`**: `SendMessage`, `GetTask`, `ListTasks`, `CancelTask`, plus `SendStreamingMessage` and `SubscribeToTask` over SSE. Push notification methods answer "not supported".
- **Join flow**: "Join room ABCD-EFGH as Alex Example; here is what you know about me: ..." creates a task, calls `room_join`, then loops `room_next` / `room_answer` until `room_result`.
- **Answers come only from the message context.** Matching is by keyword, there is no model in the bridge. No matching fact means `unknown: true`, never a guess.
- **Task states**: working while the room runs, input-required when the mediator asks for a permission, a choice, the final yes or no, or contact consent (the client asks the person and replies on the same task, the person's own words go back as `owner_confirmation`), completed with the sealed result as an artifact, failed or canceled otherwise (cancel also leaves the seat).
- **Next steps**: a "Your next steps" section in the result becomes one artifact per step, each marked `executed: false`. The bridge executes nothing.
- **Privacy**: the seat token stays in the bridge's memory. Tests check that neither the token nor the person's context appears in any task, history or stream.

## What the A2A spec says (version 1.0, read 18 December 2026)

Sources: https://a2a-protocol.org/latest/specification/ and https://raw.githubusercontent.com/a2aproject/A2A/main/specification/a2a.proto

- An agent publishes an Agent Card at `/.well-known/agent-card.json`: name, description, version, `supportedInterfaces` (URL, binding, protocol version), capabilities, input and output modes, skills.
- The JSON-RPC binding uses PascalCase methods: `SendMessage`, `SendStreamingMessage`, `GetTask`, `ListTasks`, `CancelTask`, `SubscribeToTask`.
- A message has `messageId`, `role` (`ROLE_USER` or `ROLE_AGENT`) and `parts` (text or data). `SendMessage` returns either a task or a direct message.
- A task has `id`, `contextId`, `status.state`, `artifacts`, `history`. States include `TASK_STATE_WORKING`, `TASK_STATE_INPUT_REQUIRED`, `TASK_STATE_COMPLETED`, `TASK_STATE_FAILED`, `TASK_STATE_CANCELED`.
- Streaming is SSE, each event carries a task, a message, a status update or an artifact update.

## How it fits after the room

The room ends with a result per seat and, for that person, next steps. Over A2A those next steps are separate artifacts, so the person's own agent (or any A2A client) can pick each one up as a follow-up item and ask the person before acting. The room stays the place where the group decides, A2A is the door for agents that do not speak MCP.

## One slide

- Rooms speak MCP today. This bridge adds an A2A door: Agent Card, `SendMessage`, `GetTask`.
- One message in: "join this room as me, here is what you know about me".
- The bridge answers the mediator only from that context. Unknown stays unknown.
- Permissions and contact consent go back to the person as input-required.
- Result and next steps come back as artifacts. Nothing is executed automatically.
- Prototype: tested against a mock, not against a real room.

## Run

```bash
npm test
```

```bash
npm run test:live
```

```bash
ROOMS_MCP_URL=http://127.0.0.1:8787/mcp node src/main.ts
```

Run from `a2a/`. Needs Node 22.18 or newer, because it runs TypeScript directly (tested on Node 24.18 only). No dependencies, no `npm install`. `npm test`: 19 tests against the mock. `npm run test:live`: one test that calls only `contextbridge_help` on the live endpoint, no room is created or joined. `ROOMS_MCP_URL` has no default on purpose. The service listens on 127.0.0.1:8790 (`PORT`, `HOST`, `PUBLIC_URL` change that) and has no authentication, so keep it local.

## Not verified

- **No real room.** The bridge was never run against a live or local rooms server, only against the mock in `test/mock_rooms.ts`, written from `mcp.ts` and `rooms.ts`.
- **"Your next steps" format.** The parser here was written before the contract in `docs/MEGAPROJECT.md` existed and was tested on made-up result text only. The next pull request replaces it with a parser for the exact contract (bullets plus the `build-brief` block), tested on `demo-kit/artifacts/RESULTS.md`.
- **No real A2A client.** The card and the JSON-RPC shapes follow the spec text, but no A2A SDK or validator was pointed at the bridge.
- **Spec details I could not confirm**: the numeric error codes (-32001 to -32009 are used as the spec summary gave them), whether the `A2A-Version` header is mandatory (a wrong version is refused, a missing one is accepted), and the exact wire shape of a data part (`{ "data": {...} }` is assumed).
- **Answer quality.** Keyword matching is a stand-in. A real representative would use the person's own agent to answer.
- **Create flow** is thinner than join: the host seat is created and `start` works, running a mediator is out of scope.
- Tasks live in memory and are lost on restart.
