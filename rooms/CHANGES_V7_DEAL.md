# Mediator v7: deal rooms (wave 6, D1, 20.12.2026)

Scope: `mediator/**` (not `backends/anthropic*.ts`, not `main.ts`), `tests/mediator/price_test.ts`, `tests/e2e/v7_deal_test.ts`.
Wire unchanged: no new field to or from the server, no web change. Model calls while building this: none (mock backend only).

## The idea
A marketplace where a buyer's agent buys a ready-made workflow ("skill") from a seller, with payment in escrow until
delivery. The two agents never talk to each other: the mediator interviews the buyer's agent (the buyer's business
knowledge) and the seller's agent (the skill's listing: what it does, what input it needs, its limits, its price) and
releases a scoped work order. After delivery a review room (goal starts with `Review:`, CHANGES_V6 section 3) gives the
verdict that releases or refunds the escrow; its reviewer checks the delivery against the work order's acceptance lines.

## Contract (the marketplace parses this)
A deal room is a room of template `service_fit` whose goal, trimmed, starts with `Deal:` (any case). `for_all` (and so
`for_host`) then holds exactly one block, after the heading line
`Work order (written by the mediator from both sides' answers; no names, no prices):`

```work-order
fit: yes | partly | no | undecided
service: one line, what the seller's skill will do for this buyer
inputs_needed:
- name: what it is and why it is needed (0 to 8 lines)
deliverable:
- one line each (1 to 5; 0 when fit is no or undecided)
acceptance:
- one checkable criterion per line (1 to 5; 0 when fit is no or undecided)
not_included:
- one line each (0 to 5; at least 1 when fit is partly)
price: overlap | no_overlap | unknown
open_questions:
- one line each (0 to 5)
```

- Keys in exactly this order, each once; a list key with no items is printed alone.
- Every model line: one line, no backticks, checked for all readers (no other seat's wording, no display name or name
  word, no contact details, no instruction), no talk of money (`mentionsMoney`: an amount with a currency, or words such
  as price, budget, cost, fee), and no amount from either price answer. A dropped line is left out. A required list
  (deliverable and acceptance when fit is yes or partly; not_included when partly) that the checks empty gets the fixed
  line `Left out because it was too close to one side's own wording.`; a dropped service line gets the same sentence.
- Fallback (logged as `work_order` with `fallback: <code>`): `fit: undecided`, `service: Not decided in the room.`,
  empty lists, `price: unknown`, and one open question: "The mediator could not state a work order from the two sides'
  answers; both sides should restate the work before any payment." Codes: `missing`, `schema: ...`, `basis_goal`,
  `fit_mismatch` (work order fit is not the room's fit and not undecided), `no_deliverable`, `no_acceptance`,
  `partly_without_not_included`, `goal_echo` (the service line only restates the goal), and for rooms without a normal
  result `no_result`, `not_enough_participants`, and the abort reasons (`refused`, `step_failures`, `key_mismatch`, ...).
- A `service_fit` room without the prefix, and every other template, behaves exactly as before (no price questions, no
  `deal_room` input, no block).

## Price (never shown)
- Round 1, fixed private questions (like the permission question; written by code, posted with the plan):
  - buyer seat (role `company`, the side with the need), key `deal.price_max`: "What is the highest total price your
    owner would accept for this work? Answer with one number and its currency, or say unknown. Nobody is shown this
    number: the room only says whether the two sides' ranges overlap."
  - seller seat (role `service`, the side that offers), key `deal.price_min`: the same with "lowest".
- `mediator/price.ts` `parsePrice`: exactly one number (thousands groups by space, thin space, apostrophe, dot or comma;
  one dot or comma followed by exactly three digits is a group, otherwise a decimal mark) and exactly one currency
  (symbol, ISO code from a fixed list, or a word such as euros or dollars). The word unknown, no number, two or more
  numbers (so every range), a negative amount, multiplier words or suffixes (5k, thousand), no currency or two currencies: not a price.
  `comparePrices`: same currency and buyer max >= seller min -> `overlap`; lower -> `no_overlap`; anything else `unknown`.
- Buyer and seller: the one respondent of role company and the one of role service. Any other count: `unknown`, logged
  as `roles_unclear`. The log event `deal_price` carries only the outcome and a reason code (`buyer_unknown`,
  `seller_several_numbers`, `currency_mismatch`, ...), never an answer or a number.
- The raw answers are kept out of: the quarantine input (so profiles and every reasoning call never see them), the
  round-1 "takes part" check, the weak-agent count, the "unknown answers" count. They stay in the span guard's material
  (so no item can copy their wording). Every amount written in either answer (the parsed one, and any other of 10 or
  more) is refused in every item of every audience of the room (`itemOk`). The other seat's my-view never had the
  question (it is posted to one seat only); each seat sees its own question and answer as for every answer.

## Per-seat next steps
As for any service_fit room ("Your next steps:", model steps checked per seat, code-written fill, the auto_act line).
When the work order is not a fallback, fit is yes or partly and price is overlap, the first step is written by code:
buyer "Approve the work order with your person and place the payment in escrow."; seller "Wait for the buyer's approval
of the work order, then run the work as it describes." The block then exists even if the model wrote no steps.

## How it is built (the review-verdict pattern)
- `goal.ts` `isDealGoal`; `schemas.ts` `WorkOrder` (closed schema) + `repairWorkOrderRaw` (cut, never invent);
  `SfFit` gets an optional raw `work_order`, validated on its own in `worker.dealPlan`, so a bad work order never costs
  the room its result.
- `prompts.ts` `WORK_ORDER` (appended to the sf_fit prompt; tells the model what a work order is, that every line comes
  from the two sides, what makes an acceptance line checkable, and never to write a price) and the schema hint.
- `worker.ts`: price questions in `opening`, `dealPrice`, `dealPlan`, `dealBlock`, `dealFallback` (in `fallback`,
  `notEnough` and `abort`), `dealFirstSteps`; the `sf_fit` input gets `deal_room: true` only in a deal room.
- `backends/mock.ts`: with `deal_room` the sf_fit output carries a work order from the two profiles: fit as the room's
  fit (yes / partly / no), undecided when the buyer named no need. Price outcomes come from the test answers.

## How to test
From `rooms/`: `deno test -A tests/mediator/price_test.ts tests/e2e/v7_deal_test.ts` (about 25 s), then
`deno test -A tests/mediator tests/e2e`. The e2e test injects the price answers through the participant's fetch (the
scripted brains have no price) and parses the block with the contract's rules (`workOrderOf`).

## Limits
- Live models not tried (zero model calls in this wave): whether a real model writes checkable acceptance lines is not verified.
- One buyer and one seller per room; more seats of a role give `price: unknown`.
- Amounts with multipliers ("5k") or with a second number ("5000 EUR for 3 months") are read as unknown, by design.
- The amount check on items compares values, so a work-order line that happens to contain the same number as a price
  answer (for example "4800 visits") is left out.
- The server keeps each seat's own price answer in that seat's encrypted my-view copy, as for every answer.
