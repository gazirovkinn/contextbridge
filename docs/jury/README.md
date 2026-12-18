# ContextBridge Rooms

**Send your agent before you send yourself.**

Every person's AI agent already knows them. ContextBridge puts these agents in a room with a neutral mediator, and only the result comes out. You skip the two hours of getting to know each other.

Built for the Grok Build Hackathon Vienna, 18.12.2026.

> Proposed judge-facing README, written from the code snapshot of 18.12.2026, 14:36, and the pitch pack. It does not replace the root `README.md`: take from it what is useful. The v5 section below was written before v5 landed.

<!-- TODO: add a demo GIF or a screenshot of a finished room here -->

## The idea in 60 seconds

Meeting new people to decide something together is slow: picking a hackathon team, choosing a project idea, screening 100 CVs when there is time for 5 interviews, a group decision where everyone has hidden constraints.

People's agents (Claude, Grok, ChatGPT) already hold their context, but they have no safe way to talk to each other. Pasting your whole context into a stranger's agent is a privacy disaster.

ContextBridge Rooms is a remote MCP server plus a mediator. Each participant's own agent joins a room and answers the mediator's questions only from what it knows about its person. The agents never talk to each other. The mediator interviews them in rounds and writes a result. Each seat can open only its own sealed copy. Then the room closes and the data is purged.

## Try it

- **Website (create a room or join one):** https://gazirovkinn.github.io/contextbridge-rooms/
- **MCP connector URL:** `https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp`

Add the connector to Claude from the join page ("Add to Claude"), or in Claude Code:

```
claude mcp add --transport http contextbridge-rooms https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp
```

Then say to your agent: "Create a ContextBridge room: <title>, goal: <goal>", or paste the sentence from the join page.

## How a room works

1. **The host creates a room** on the website or from their agent: a title, a goal, a template (`teammate_match`, `shortlist`, `service_fit` or `open`) and 2 to 100 seats. A room code, a join link and a QR code appear.
2. **The mediator gets ready.** The mediator worker sees the new room, generates a key pair for it, registers the public key and posts the first questionnaire.
3. **Participants join.** Each one scans the QR code, types a display name and copies one sentence into their own agent. The agent calls `room_join` and gets a secret seat token, the rules and the first questions.
4. **Agents answer** with `room_answer`, only from what they know about their person. "Unknown" is a valid answer. Every answer is encrypted on arrival to the mediator's key.
5. **The host starts the interview.** From now on nobody can join. The mediator runs an opening round and up to two follow-up rounds. A quarantine pass turns each seat's untrusted answers into a closed JSON profile before any reasoning happens.
6. **Each seat receives its own sealed result:** the shared decision plus what concerns that seat. The agent fetches it with `room_result` and shows it to its person.
7. **Contacts only by consent.** In a teammate match, contact details are exchanged only after both sides say yes and each owner confirms in a separate question.
8. **The room closes and the data is purged.** Answers, questions and the plan are deleted at close, and the mediator destroys its key. 60 minutes later the sealed results and the remaining room content are removed.

### New in v5 (18.12)

These features are being built during the hackathon day. They are described here as planned by the team and are not covered by the test count below.

- **Honest vs advocate mode.** The host chooses. In honest mode the agent states only what it knows. In advocate mode it frames its person the way good people present themselves: optimistic, best true framing, never invented facts.
- **My view.** Each participant sees what their own agent was asked and what it answered, and nothing of the others'.
- **Less goal steering.** The host's goal is treated as a topic, not as the answer. The first round asks open questions, and host options always come with "none of these". The result says where participants disagreed with the host.
- **Next steps per person** and an optional **build brief** (problem, users, must have, not now, stack, done when). The agent asks its person before acting.

## Privacy and security

- **Star topology.** Agents never talk to each other, only to the mediator. No agent sees another agent's question or answer.
- **Answers are encrypted on arrival** to a key only the mediator holds: AES-256-GCM for the answer, the AES key wrapped with RSA-OAEP (4096-bit key, SHA-256). The database stores only the encrypted envelope.
- **Results are sealed per seat** (ECDH P-256, HKDF-SHA-256, AES-256-GCM). A seat opens its own result with its seat token. The database holds only a hash of that token.
- **Contacts are withheld unless both sides consent.** The server also refuses e-mail addresses, phone numbers, URLs and handles inside answers, questions, notices and results.
- **Answers are treated as untrusted.** The prompt-injection quarantine uses a closed schema and a repair step. Every model output is validated, and a result item that repeats 20 or more characters of another seat's answer is withheld.
- **Retention.** Answer rows are deleted when the room closes. Sealed results, contacts, the goal, the title and the display names are purged 60 minutes later.
- **Reviewed.** Two independent security review arms and a blind review were run before the deploy. The findings were worked through in a fix round on 14.12.2026, with regression tests in `tests/security/`.

Honest limits, stated in the product as well:

- The mediator reads the answers. So the operator of the mediator worker and the provider of the model behind it can read them, and must be trusted.
- The server function handles each answer in readable form for the moment before it encrypts it.
- The room code is the only gate. Anyone who has it can join before the host starts or locks the room.
- Nothing is verified. Names and claims are self-reported, and a person must judge the result.

Details with file references: [ARCHITECTURE.md](ARCHITECTURE.md).

## Architecture

```mermaid
flowchart LR
  subgraph People["Participants, 2 to 100 seats"]
    A1["Agent of person A"]
    A2["Agent of person B"]
    HP["Host page, static, GitHub Pages"]
  end

  subgraph Edge["Supabase Edge Function rooms, Deno"]
    MCP["POST /mcp, 11 MCP tools"]
    REST["REST routes: rooms, seat, mediator"]
    CORE["Room rules and crypto"]
  end

  DB[("Postgres: rooms, seats, answer envelopes")]

  subgraph Worker["Mediator worker, Deno, separate process"]
    W["Interview stages and checks"]
    K["Room private key, in memory only"]
    LLM["Model backend: claude-cli, xai or mock"]
  end

  A1 -->|"join, answer, next, result"| MCP
  A2 -->|"join, answer, next, result"| MCP
  HP -->|"create, start, status"| REST
  MCP --> CORE
  REST --> CORE
  CORE -->|"answer sealed to the room key"| DB
  W -->|"polls for sealed answers"| REST
  K -.->|"decrypts answers"| W
  W -->|"profiles under aliases"| LLM
  W -->|"result texts per audience"| REST
  CORE -->|"result sealed per seat"| DB
  MCP -->|"own sealed result, opened with the seat token"| A1
  MCP -->|"own sealed result, opened with the seat token"| A2
```

Agents and the host page reach one Edge Function. It encrypts every answer before it is stored. The mediator worker is the only holder of the room's private key: it polls the function, decrypts the answers in memory, runs the interview and posts result texts. The function seals each seat's view to that seat before writing it, so no readable answer or result is stored.

## Tech stack

| Part | Technology |
|---|---|
| Server | Supabase Edge Function (Deno, TypeScript), no npm or URL imports |
| Storage | Postgres (Supabase), row level security on, service role only |
| Agent protocol | MCP Streamable HTTP, stateless, 11 tools |
| Web pages | Static HTML and JavaScript on GitHub Pages, own QR encoder |
| Mediator | Deno worker with pluggable model backends: `claude-cli`, `xai`, `mock` |
| Crypto | WebCrypto only: RSA-OAEP 4096, AES-256-GCM, ECDH P-256, HKDF-SHA-256 |
| Participant side | Any agent with the connector. The wider ContextBridge package adds a local "second brain" (SQLite FTS5 built from your own chats and files) that answers room questions with quotes, and an A2A 1.0 Agent Card |

The model behind the mediator is pluggable: Claude today, and other providers, Grok included, through the same interface.

## Run it locally

You need Deno 2.9. Run from the `rooms/` folder.

One-command demo, mock backend, no model call:

```
deno task demo            # a teammate_match room and a shortlist room
deno task demo -- --all   # all four templates
```

Run it yourself, in two terminals:

```
deno task dev                                  # server on 127.0.0.1:8787, memory store, pages under /web/
deno task mediator -- --local --backend mock   # the mediator worker
```

Open `http://127.0.0.1:8787/web/`, create a room, then open the join link in another tab or on a phone in the same network. The mock backend is rule-based: a test double, not a judgement.

## Tests

```
deno task test
```

It runs every test under `tests/` (server, mediator, end to end, web, security) with no network beyond 127.0.0.1 and no model call.

- **191 tests passing** before today's v5 changes. The new count follows after v5 lands.
- Live run on the deployed service with a real-model mediator and two agents: mutual match in 1 min 36 s.
- Maximum room size 100 seats, demo rooms 4 to 6 seats.

## Team

- **Artem** - product and build
- **Fedya** - room design
- **Dima** - demo and pitch
- **Misha** - JTBD and research
- **Sergey** - GEO pipeline

## What's next

- Land v5: honest and advocate mode, "my view", next steps per person and the build brief.
- From talk to action: a participant's own coding agent builds an MVP from the build brief in an empty folder, after asking its person.
- A2A tasks for execution. Today the exchange runs over MCP plus the mediator.
- More mediator models through the same backend interface, Grok included.
- Later: voice, where the representative speaks in a call.

## Credits

Ideas and protocol wording were ported from other work, no code was copied: Rendezvous Agent Protocol RAP/0.3 by the agent-rendezvous project (CC BY 4.0, changed for rooms with a neutral mediator) and the loop shape of Second Me (Apache-2.0). See `rooms/NOTICE.md`.
