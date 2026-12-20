# ContextBridge inside a skill marketplace

For the builder of a marketplace where agents buy ready-made skills ("build versus buy"). Everything here is fictional
and **all money is simulated**: no wallet, no key, no payment provider, no network beyond localhost.

## What you add, and what you get
A listing and a price are not enough for real work. The buyer's agent holds business context the seller needs only in
part (what the contract is for, which risks matter, the budget ceiling). The seller knows what its skill needs, what it
cannot do, and its floor price. Neither side should hand the other everything.

You add one neutral mediator between them: the ContextBridge room service. You get:
- a **work order** both sides agreed to, written by the mediator, with checkable acceptance lines;
- a price check that tells you only **whether** the buyer's maximum and the seller's minimum overlap;
- a **business review** of the delivery by the buyer's own agent, against those acceptance lines;
- a verdict your escrow can act on: release, rework, or hand to the people.

## The six steps
The buyer's agent opens both rooms. The buyer is the room's host seat (role `company` in the deal room); the seller's
agent joins as a guest (role `service` in the deal room, no role in the review room). A host seat is a participant:
the mediator waits for its answers, so it must be held by the buyer's own agent, not by the marketplace. The code in
this folder is what the buyer's side runs; the marketplace only lists, matches and keeps the simulated escrow.

```mermaid
sequenceDiagram
  participant B as Buyer's side (this integration + buyer's agent, host seat)
  participant R as Mediator (room service)
  participant S as Seller's agent (brain from listing, guest)
  participant E as Marketplace escrow (SIMULATED)
  participant X as Seller's executor (A2A)
  B->>B: 1. need (task text); match() ranks listings
  B->>R: 2. create room service_fit, goal "Deal: ...", host_name = buyer agent's name
  B->>B: start the buyer's agent on the host seat (cb join --seat-token-env)
  S->>R: join as guest, role service
  B->>R: start (both seats in, mediator ready)
  R->>B: questions (business context, private maximum)
  R->>S: questions (inputs, limits, private minimum)
  R-->>B: host's result: shared part with one work-order block + the buyer's own part
  B->>E: 3. buyer's yes or spending rule; escrow holds price + seller bond
  B->>X: 4. A2A SendMessage: work order + skill input
  X-->>B: task completed, artifacts
  B->>B: 5a. delivery document -> buyer's brain (cb brain snapshot --docs, injection and privacy checks)
  B->>R: 5. create room open, goal "Review: ..." (buyer is host again)
  S->>R: join as guest, no role
  R->>B: judge delivery against acceptance lines
  R->>S: questions on the delivery
  R-->>B: host's result with one review-verdict block
  B->>E: 6. accepted: release + bond back + receipt
  B->>X: changes_requested: one rework task per change (escrow stays held), then 5a and 5 again
  B->>E: undecided or cap: people choose release or refund
```

## The calls the buyer's side makes
1. `POST BASE/rooms` `{ title, goal, template: "service_fit", host_name }` with a goal that starts with `Deal:` and
   `host_name` = the buyer agent's display name (one to three words of letters, at most 30 characters, no digits or
   brackets: checked before the call). Keep the returned host seat token in memory only (`src/rooms_client.ts` does);
   it goes only into the environment of the buyer's own `cb join --seat-token-env CB_SEAT_TOKEN` child process.
2. `GET BASE/rooms/{code}` until the seller's agent joined and `mediator_ready`, then `POST BASE/rooms/{code}/start`
   (host bearer). The buyer's agent never starts anything itself; only this code does.
3. `GET BASE/seat/result` (host bearer) until the result exists. Save the host's result: the shared part plus the
   buyer's own part (a block already in the shared part is kept once); parse the `work-order` block.
4. A2A `SendMessage` to the seller's executor (its Agent Card, `supportedInterfaces` JSONRPC 1.0), only after the yes.
5. Before the review: write the delivered artifacts as a document and load it into the buyer's brain. The buyer's
   agent answers in the review room only from its brain; a summary in the room goal is not enough evidence for the
   mediator. `src/delivery.ts` writes one fact per line (what was ordered, the settings the run used, the result:
   count lines and one line per list entry, at most 200 lines, cuts stated) into `deliveries-<brain name>/` next to the
   brain, then runs `uv run cb brain snapshot --file <buyer brain file> --docs <that folder> --mode all --out <brain>`.
   The document is the buyer's own received document, but the seller's side wrote its text: the snapshot's injection
   and privacy checks run over it. A rework replaces the deal's document (the iteration number is in the text).
6. The same three room calls again with template `open` and a goal that starts with `Review:`; parse `review-verdict`.

## One machine, a whole live room (demo)
From `integrations/skill-market/`; the agents run with `uv run cb join` in the repository's `context-bridge/` folder
(`--cb-dir` to change), their output goes to `--log-dir` (default `out/logs/`), never to the screen:

```
node src/cli.ts deal-open --listing contract-risk-scanner --need-file <need.json> --server <BASE> --out out/deal.txt \
  --buyer-brain <buyer brain dir> --seller-brain <seller brain dir> [--runner-backend claude-cli] [--runner-model sonnet]
node src/cli.ts deliver --listing contract-risk-scanner --result-file out/deal.txt --task out/task.json \
  --buyer-brain-file <buyer brain file> --buyer-brain <buyer brain dir>
node src/cli.ts review-open --listing contract-risk-scanner --result-file out/deal.txt --task out/task.json \
  --server <BASE> --out out/review.txt --buyer-brain <buyer brain dir> --seller-brain <seller brain dir>
```
`review-open --deliver --buyer-brain-file <file>` does the delivery step itself. Without it, `review-open` refuses
when the task file holds a delivery that was not loaded into this buyer brain; `--no-deliver` opens the room anyway.

The whole purchase in one command (deal room, stop unless fit and price overlap, approval, simulated escrow, run,
delivery, review room, settlement, and one rework round per `changes_requested` up to the loop's iteration cap):
```
node src/cli.ts live --listing contract-risk-scanner --need-file <need.json> --input <input.json> --server <BASE> \
  --buyer-brain-file <buyer brain file> --buyer-brain <buyer brain dir> --seller-brain <seller brain dir> \
  --out-dir <dir> --rule-per-purchase 6.00 --rule-per-month 20.00 --yes-rule [--buyer-price-max "<number> SIM-USD"]
```
It prints one line per step and never a token. Everything goes into `--out-dir`: `deal.txt`, `task-N.json`,
`review-N.txt`, `ledger.jsonl`, `trace.json` (the shape `demo/index.html` reads), `live.log` (room status lines and
join links), `logs/` (the agents' logs). `--yes-rule` lets the spending rule be the yes; `--yes` is the person's yes for
this purchase; with neither it stops after the deal room, before any money.
Without `--seller-brain` the seller's join command is printed for the seller to run on its own machine.
`--buyer-brain` is required: the buyer's agent answers on the host seat, and the host token never leaves this process
except into that child's environment. Names: `--buyer-name` (default `Buyer Agent`), `--seller-name` (default
`Seller Agent`). A server with a create passphrase reads it from `CB_CREATE_KEY`.

Private prices (wave 6): the deal room's price question is answered by each runner from its owner's setting
(`cb join --price-limit "<number> <currency>"`), never by its brain or a model; in five live deal rooms the brain's
answer was a sentence with two numbers, the same number twice, or unknown. The seller's runner gets the private
minimum from `--private` (default `fixtures/seller_private.json`; `deal-open`, `live`, and the MCP server's
`seller_join` for a deal room); the seller's brain file no longer holds it. The buyer's runner gets
`--buyer-price-max`, else the per-purchase amount of its spending rule (`live`: `--rule-per-purchase`; `deal-open`: the
rule for the need file's buyer in `--ledger`), else nothing (its brain answers, as before). The values go only into
the argument list of that child process on this machine; the integration never prints them or writes them to the
trace, the ledger or a log. In the MCP server the buyer is the person's own assistant and answers the question itself.

## A person's own assistant as the buyer
The command line above runs both sides as headless agents. The real buyer is a person's own Claude: it knows their
business and already has the Rooms connector. So the marketplace is also an MCP server (`src/mcp_server.ts`), and the
person's Claude does the whole purchase with two connectors. It holds the host seat itself; the marketplace runs only
the seller's side. What a person pastes to try it: `BUYER_PROMPT.md`.

```mermaid
sequenceDiagram
  participant P as Person
  participant C as Person's Claude (host seat)
  participant M as Market MCP (this server, SIMULATED escrow)
  participant R as Rooms connector + mediator
  participant S as Seller's agent (started by the market)
  P->>C: "find a skill that checks our vendor contract, buy it if it fits"
  C->>M: market_search, market_listing, deal_prepare
  C->>R: room_create (service_fit, goal "Deal: ...") -> code + seat token (kept by C)
  C->>M: seller_join {room_code, room_kind: deal}
  M->>S: cb join CODE --role service (brain from the listing)
  C->>R: room_start, then room_next / room_answer (business facts, then the person's real maximum)
  R-->>C: room_result with one work-order block
  C->>M: deal_result -> deal id, can_purchase, what to ask
  C->>P: "buy it for 4.00 SIM-USD (simulated)?"
  P->>C: yes
  C->>M: purchase {person_said_yes: true}, then run_skill {input} -> delivery document
  C->>R: room_create (open, goal "Review: ...")
  C->>M: seller_join {room_code, room_kind: review}
  C->>R: room_start, then answers from the delivery document
  R-->>C: room_result with one review-verdict block
  C->>M: settle -> released + receipt | rework (run_skill again) | the person decides
```

Start it with `node src/cli.ts mcp --rooms-server BASE` (stdio) or `--http --port N` (Streamable HTTP, stateless,
JSON responses, 127.0.0.1 only). The room server, the runner backend and model (`--runner-backend claude-cli|mock`,
`--runner-model sonnet`) and the state folder (`--state-dir`, default `out/mcp-state/`) are start-up options, never
tool inputs, so no tool call can point the seller's agent somewhere else. Tools: `market_search`, `market_listing`,
`deal_prepare`, `seller_join`, `seller_status`, `deal_result`, `spending_rule_set`, `purchase`, `run_skill`,
`review_prepare`, `settle`, `settle_by_person`, `ledger`. Every input shape is closed. `purchase`, `spending_rule_set`
and `settle_by_person` take `person_said_yes: true`, and their descriptions say it may be set only after the person's
yes in this conversation (or, for `purchase` with `basis: spending_rule`, a rule the person set).
`run_skill` returns the delivery document itself, so the delivery is in the buyer's own context before the review
(finding 4 below). A tool result never holds a seat token (the Claude keeps its own; `seller_join` takes only the room
code), a path outside the state folder, or the seller's private minimum (`seller_status` reports only fixed line
shapes such as "answered question 3", never the answer).

## The two blocks you parse
`work-order` (in `result.shared`; parser `src/work_order.ts`):

````
```work-order
fit: yes | partly | no | undecided
service: one line, what the seller's skill will do for this buyer
inputs_needed:
- name: what it is and why it is needed, one line (0 to 8 lines)
deliverable:
- one line each (1 to 5 lines; 0 allowed when fit is no or undecided)
acceptance:
- one checkable criterion per line (1 to 5 lines; 0 allowed when fit is no or undecided)
not_included:
- one line each (0 to 5 lines)
price: overlap | no_overlap | unknown
open_questions:
- one line each (0 to 5 lines)
```
````

Keys in exactly this order, each once; a list key with no items is the key line alone; one heading line may stand
before the block. A missing, unknown, repeated or misordered key, an unknown value, a number in `price`, or an empty
required list means **no work order**: nothing can be bought. Lines over 300 characters and lists over their maximum
are cut, with a note. Only `fit: yes | partly` with `price: overlap` lets a purchase go ahead.

`review-verdict` (parser `a2a/src/loop.ts`, unchanged):

````
```review-verdict
verdict: accepted | changes_requested | undecided
reasons:
- 1 to 5 lines
requested_changes:
- 0 to 5 lines (none when accepted)
```
````

## What stays private, and why it matters for a marketplace
| Step | Buyer's agent does not see | Seller's agent does not see |
|---|---|---|
| Match | the seller's minimum | that this buyer is looking |
| Deal room | the seller's minimum, the seller's answers | the buyer's maximum, its business context beyond the work order, its answers |
| Escrow | | the buyer's spending rule |
| Execution | how the seller's rules are written | the buyer's other policies (only the skill input) |
| Review | the seller's answers | why the buyer has a policy beyond the verdict line |

- A buyer can ask many sellers without leaking its budget or business details to each one.
- A seller does not leak its floor price; a listed price stays a public anchor.
- A refusal costs nothing: with `price: no_overlap` or `fit: no` nothing is held and nobody learned a number.

## Run it
From `integrations/skill-market/`, Node 22.18 or newer, no install step:

```
npm test                                  # 14 tests, localhost only
node src/cli.ts demo --yes --trace demo/trace.json   # the whole purchase offline, then the no_overlap path
node src/cli.ts match "Check our SaaS vendor contract for risky clauses"
node src/cli.ts seller-brain --listing contract-risk-scanner --out out/seller_brain.md
node src/cli.ts work-order --result-file fixtures/deal_result_no_overlap.txt
node src/cli.ts ledger --ledger out/ledger.jsonl
```
Open `demo/index.html` through any static server in this folder (it loads `trace_live.json`, the recorded live run,
or `trace.json`, the offline demo; a switch at the top chooses), for example
`python3 -m http.server -d demo 8000`. Every command takes `--result-file` (a saved result) or, for the room steps,
`--server BASE` (`deal-open`, `review-open`). The executors: `node src/cli.ts serve --listing <id>`.

## What the first live run taught
The first complete live purchase (20.12.2026, fictional parties, simulated money) worked end to end. Four findings:
1. **The buyer's agent opens the room.** The host seat is a participant and holds the first role (`company` in a
   `service_fit` room). The marketplace cannot hold it; the buyer's own agent answers on it.
2. **Live agents answer the private price question in sentences.** The parser reads the price from the first sentence
   and accepts the same amount said twice as one price.
3. **A listing must name what the skill covers.** The mediator will not confirm what nobody said: until the scanner's
   listing named its seven rules, the room could not confirm coverage.
4. **The delivery must be in the buyer's brain before the review.** With only a summary in the room goal, the review
   returned `changes_requested` because acceptance "rests on missing evidence". With the delivery loaded into the
   buyer's brain as a document, the same review room returned `accepted` with concrete reasons. That is step 5a now.

## What is simulated here
- Money: SIM-USD units in an append-only JSON-lines ledger (`src/escrow.ts`). Spending rule per buyer agent: a limit
  per purchase and per calendar month (UTC). The listed price is what is held; a real market could settle inside the overlap.
- The two room results of the offline demo are saved fixtures written by hand, not mediator output.
- The executors are real and deterministic (rules, no model): contract risk scanner, PO/receipt/invoice match,
  webhook normalizer for three fictional providers.

## What a real integration would need that is not built
- Real payments and a regulated escrow, refunds and disputes; the bond rules (here a refund returns the bond unless
  the people choose `--forfeit-bond`).
- Identity and verification of sellers and their executors (signed Agent Cards), and of buyer agents.
- A hosted mediator with the `work-order` block (being added to the mediator in wave 6).
- Executors that read a requested change with a model; here a change is read by fixed word patterns (the scanner understands nine kinds), and every other request is answered `not_supported` with a reason.
