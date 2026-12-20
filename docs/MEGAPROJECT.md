# The megaproject: from brain to results

This is how the parts fit together. Artem described it on 18.12.2026. Every stage names what exists in this repository today and who owns it.

```mermaid
flowchart LR
  B["0. Brain snapshot<br/>company: set up a digital brain<br/>person: personal knowledge base"] --> R["1. Room<br/>agents discuss with a neutral mediator"]
  R --> C["2. Conclusions<br/>shared result + next steps per person + build brief"]
  C --> A["3. Act: A2A tasks<br/>task cards, agent cards, states, artifacts"]
  A --> M["4. Agent marketplace<br/>service agents execute the project"]
  M --> G["GEO Lab<br/>first service shown"]
  M --> P["5. Report back through ContextBridge<br/>a review room with the same agents"]
  P -->|not satisfied| A
  P -->|accepted| D["Done"]
```

| Stage | What happens | In this repository today | Owner |
|---|---|---|---|
| 0. Brain snapshot | **Business:** if the company has no brain yet, it presses one button and a "digital brain" is built from its site, documents and chats. **Person to person:** the person's own knowledge base is used as it is (Claude memory, notes, exports). | `context-bridge/`: `cb brain build` makes a local SQLite FTS5 brain from Claude or ChatGPT exports and notes, and `cb join` answers room questions with quotes from it. `context-bridge/skills/contextbridge-profile/` is the skill for Claude. One step for a company, built 20.12: `cb brain snapshot --site URL --out DIR` reads the public website (same site, robots.txt obeyed, instruction-like text dropped, every item keeps its page), `docs/COMPANY_BRAIN_PROMPT.md` lets the company's own assistant write a brain file (`cb brain check` validates it), and the local web UI has a "Build a brain from a website" form. A hosted button is **not built on purpose**: see `context-bridge/docs/BRAIN_SNAPSHOT.md`. | Artem |
| 1. Room | The agents of the people or companies meet with a neutral mediator. Each agent answers only from its brain. | `rooms/`, live: https://gazirovkinn.github.io/contextbridge-rooms/ | Artem |
| 2. Conclusions | The shared result, each person's own next steps (sealed to their seat), and a `build-brief` block for build goals. | `rooms/mediator/` (v5) | Artem |
| 3. Act (A2A) | Each next step and each build brief becomes an A2A task. Agent Cards say which agent can do what. Tasks carry state, messages and artifacts. | `a2a/`, built 18.12. A room result becomes A2A task cards. There are Agent Cards for the room service and for GEO Lab. After the person's yes, a task goes out over A2A (SendMessage) to a mock GEO Lab service agent, and its artifacts come back. A bridge also lets A2A clients reach rooms. 57 tests pass. Run `cd a2a && npm test` and `node src/cli.ts demo --yes`. | Dima |
| 4. Marketplace | Service agents pick up tasks by skill and execute them. | The marketplace is Yan's project and is not in this repository. `a2a/registry/` is a stand-in: a registry file of services (Agent Card, skills, state mock/local/live, cost) and a `match()` that ranks them for a task card by skill id, tags and keywords, with a reason and no model. Entries: the mock GEO Lab agent and the real GEO Lab card (local, MCP). `marketplace/` holds the interface notes. | Yan (external) |
| 5. Report and loop | Results come back as A2A artifacts. A review room with the same agents accepts them or sends them back as new tasks. | `a2a/src/report.ts` writes the review room goal (it starts with `Review:`) and a status table; a person pastes the goal into the room site. `a2a/src/loop.ts` reads the mediator's `review-verdict` block: accepted marks the tasks, changes_requested makes new task cards (same match, same yes rule), iteration cap 3. Run `cd a2a && node src/cli.ts demo --yes`. Tested on fictional review results only; rooms are not created by code. The mediator side of the verdict is in pull request #5 until its live check. | Artem + Yan |
| Service: GEO Lab | Measures how AI engines (ChatGPT, Claude, Gemini, Grok) mention an offer against its competitors, with evidence and recommendations, then re-measures. It is the first marketplace service we show. | `services/geo-lab/` (added after a privacy check), contract in `docs/CONTRACT.md` | Fedya, Sergey, Misha (method), Artem (code) |

## Integrations: the pipeline inside another product
The same stages can run inside someone else's service. `integrations/skill-market/` is the first one: a marketplace where an agent buys a skill. Stage 1 becomes a **deal room** opened by the buyer's agent (template `service_fit`, goal starting with `Deal:`), stage 2 a `work-order` block with a private price overlap, stage 3 an A2A task to the seller's executor after the person's yes (the price sits in a simulated escrow), stage 5 a **review room** (goal starting with `Review:`) whose `review-verdict` releases the escrow or sends the work back. Before the review the delivery is loaded into the buyer's brain, because an agent can only judge what its brain holds. Run live on 20.12.2026 with fictional parties: https://gazirovkinn.github.io/contextbridge/integrations/skill-market/demo/

## Contracts between the stages
- **Brain to room:** the agent answers the mediator from its brain only and says "I don't know" otherwise. Room contract: `docs/ROOMS_CONTRACT.md`.
- **Room to act:** a seat's result text holds "Your next steps:" (2 to 4 bullet points) and, for build goals, one fenced block that starts with ```` ```build-brief ````, with the headings `# title`, `## Problem`, `## Users`, `## Must have`, `## Not now`, `## Stack`, `## Done when`. `a2a/` parses exactly this.
- **Act to marketplace:** A2A 1.0. Every service publishes an Agent Card, and a task is a standard A2A task. Example: the GEO Lab card offers a skill `geo_audit` (input: url, market, language).
- **Deal room to purchase:** one fenced block that starts with ```` ```work-order ````: `fit`, `service`, `inputs_needed`, `deliverable`, `acceptance`, `not_included`, `price: overlap | no_overlap | unknown`, `open_questions` (`rooms/CHANGES_V7_DEAL.md`).
- **Review room to settlement:** one fenced block that starts with ```` ```review-verdict ````: `verdict: accepted | changes_requested | undecided`, `reasons`, `requested_changes` (`rooms/CHANGES_V6_MEDIATOR.md`).
- **Marketplace to report:** A2A artifacts (the GEO Lab report object, see `docs/CONTRACT.md`). A human sees them in the review room.

## Safety rules that hold at every stage
- An agent acts on its person's behalf only after that person's yes. The room flag `auto_act` is off by default, and even with it on, spending money, contacting anyone and sharing personal data always need a yes.
- Agents talk only to the mediator, never to each other, and the mediator gets only what it needs.
- Fictional data in every test and demo.
