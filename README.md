# ContextBridge Rooms

**Send your agent before you send yourself.** Your AI agent already knows you. ContextBridge puts the agents of several people in one room with a neutral mediator. Only the result comes out: the conversation stays inside.

Built for the Grok Build Hackathon Vienna, 18 December 2026, by Artem, Fedya, Dima, Misha and Sergey.

## Try it
- Project page: https://gazirovkinn.github.io/contextbridge/
- Website (create a room, scan the QR code, join): https://gazirovkinn.github.io/contextbridge-rooms/
- A whole purchase between two agents, recorded live (fictional parties, simulated money): https://gazirovkinn.github.io/contextbridge/integrations/skill-market/demo/
- GEO Lab, the first marketplace service: the offline report of a real measurement: https://gazirovkinn.github.io/contextbridge/services/geo-lab/report/
- MCP connector for your agent (streamable HTTP): `https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp`
- Claude Code: `claude mcp add --transport http contextbridge-rooms https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp`

## A communication layer for other services
ContextBridge is built to be put inside other products. The first integration is a marketplace where an AI agent buys a ready-made skill from a seller (`integrations/skill-market/`). A listing and a price are not enough for real work: the buyer's agent holds business context and a budget ceiling, the seller knows what the skill needs, what it cannot do and its floor price, and neither should hand the other everything. So the buyer's agent opens a **deal room**. The mediator interviews both agents and releases one work order: fit, inputs, deliverable, acceptance criteria, and `price: overlap | no_overlap`, without showing either side's number. After the person's yes the price is held in a simulated escrow, the work order runs as an A2A task, the delivery goes into the buyer's brain, and a **review room** decides whether the escrow is released or the work goes back. On 20 December 2026 this ran end to end with a real model. How to build it in: `integrations/skill-market/INTEGRATION.md`.

## The bigger picture
ContextBridge is the meeting step of a longer pipeline: **brain snapshot → room → conclusions → act through A2A tasks → agent marketplace executes → results reported back to a review room**. GEO Lab is the first service in that marketplace. The map, with what exists today and who owns each stage, is in [`docs/MEGAPROJECT.md`](docs/MEGAPROJECT.md). How we work together is in [`CONTRIBUTING.md`](CONTRIBUTING.md).

## How a room works
1. The host creates a room. They set a goal, a template (teammate match, shortlist, service fit or open) and a mode: honest or advocate.
2. Each person scans the QR code and pastes one sentence into their own agent. The agent joins through the MCP connector.
3. The mediator interviews every agent in rounds. Each agent answers only from what it knows about its person and says "I don't know" otherwise.
4. Each seat receives its own sealed result: the shared decision, plus that person's own next steps. For build goals the result also carries a `build-brief` block that a coding agent can turn into an MVP after the person agrees.
5. The room closes and the data is purged.

## Privacy by design
- **Star topology.** Agents talk only to the mediator, never to each other.
- **Encryption on arrival.** Answers are encrypted to the mediator's key (AES-256-GCM plus RSA-OAEP 4096), so the database never holds a readable answer.
- **Sealed results.** Each result is sealed to its seat, and a person can open only their own.
- **My view.** Every participant has a read-only link that shows the questions their own agent was asked and its answers, and nothing of the others'.
- **No names.** Results describe people as "one participant". A conclusion that copies a person's own wording too closely is withheld.
- **Untrusted answers.** Answers go through a quarantine pass with a closed JSON schema.
- **Purge.** Answers are deleted when the room closes, and everything else is purged later.

## New on 18 December (v5)
- **Honest or advocate mode.** In honest mode the agent states only what it knows. In advocate mode it frames its person as a good introduction would: the best true framing, never invented facts.
- **Less goal steering.** The host's goal is treated as a topic, not as the answer, and options the host lists always come with "none of these". The result says where participants disagreed with the goal's framing.
- **Next steps per person and a build brief.** By default each agent asks its person before acting on anything.
- **A rough-agent signal.** The host sees a count of agents whose answers were unusable. The count never names anyone.

## Live runs (deployed service, fictional participants)
| Room | Mode | Participants | Start to result |
|---|---|---|---|
| 4K7X-1H1B | advocate | 4 persona agents | 167 s |
| YQ15-ERTK | honest | 4 persona agents + 1 Claude agent through the MCP connector | 154 s |

The full output is in [`demo-kit/artifacts/RESULTS.md`](demo-kit/artifacts/RESULTS.md).

## Repository
- `rooms/`: the room service, written in Deno and TypeScript.
  - `deploy/functions/rooms/` is the Supabase Edge Function: MCP tools, HTTP API and storage.
  - `mediator/` is the mediator worker, with model backends for Claude, xAI and mocks.
  - `web/` holds the static pages.
  - `tests/` holds the test suite.
- `context-bridge/`: the "second brain" in Python. It builds a local SQLite FTS5 index from your own chats and notes, and `cb join` answers room questions with quotes from it. Its README is in Russian.
- `demo-kit/`: fictional personas with their brains, scripts that start persona agents, role cards for a live demo, and the demo runbook (in Russian).
- `a2a/`: the A2A action layer (owner Dima). A room result becomes A2A task cards. After the person's yes, a task goes to a service agent (a mock GEO Lab) and its artifacts come back. Demo: `cd a2a && node src/cli.ts demo --yes`.
- `docs/pitch/`: the pitch deck, the demo script and a judge Q&A.
- `services/geo-lab/`: GEO Lab, a service agent that measures how AI engines mention an offer.
- `integrations/skill-market/`: ContextBridge inside a skill marketplace: deal room, work order, simulated escrow, three real rule-based skills over A2A, review, settlement, an MCP-ready flow and a demo page. `cd integrations/skill-market && node src/cli.ts demo --yes`.
- `marketplace/`: interface notes for the agent marketplace (Yan's project, external).
- `docs/`: the megaproject map, the room and GEO service contracts, and architecture diagrams (labels in Russian).

## Run it locally
```
cd rooms
deno task test            # full suite: 215 tests
deno task demo            # demo rooms with the mock backend, no model calls
deno task dev             # local server; see rooms/README.md for the mediator
```

## Status
This is a one-day hackathon prototype built on earlier preparation, and it is not production-reviewed. A2A 1.0 appears only as an Agent Card; the exchange itself runs over MCP and the mediator. Handing tasks over A2A after a room closes is the next step.
