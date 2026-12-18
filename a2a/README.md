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
| Room over A2A: Agent Card for the room service, JSON-RPC endpoint (`SendMessage`, `GetTask`, `ListTasks`, `CancelTask`, SSE streaming), join and create flows | prototype, tested against a mocked rooms endpoint | `src/`, `test/`, details in [`BRIDGE.md`](BRIDGE.md) |
| Room result → task cards (exact "Your next steps:" and `build-brief` contract) | next pull request | |
| GEO Lab Agent Card and a mock `geo_audit` service agent | next pull request | |

Run from this folder, no install step: `npm test` (mocks only) and `npm run test:live` (calls only `contextbridge_help` on the live endpoint).
