# CHANGES v10: public text needs no guard (20.12.2026)

In live deal rooms the work order's `service:` line was still withheld and `inputs_needed:` was empty after the
rephrase pass of v9. The seller's agent answers from its listing, the listing is public, and an honest restatement of
the listing shares 20 characters with the seller's answer. Zero model calls in this round.

## 1. The rule (`mediator/checks.ts SpanGuard`)

- A span of a line that matches a seat's answers (consecutive 20-character windows, merged into one maximal span) is
  public in the room when the WHOLE span occurs, in the guard's normal form (`canon`), inside one public text: the room
  goal, the room title, the code's own sentences (`PUBLIC_TEXTS`) and the criteria texts sent to every seat. Such a
  span is not withheld (`spanHit`, used by `leaks`, `explain` and `spanOnly`).
- A span that goes one character beyond the public text is guarded as before. Distinctive tokens, private words,
  display names, contact details, instructions, price amounts and the deal room's price rule are unchanged.
- Before v10 the guard dropped every public 20-character window from a seat's protected set. In most cases that is
  the same; the new rule is exact: a span stitched together from two different places of the public text is no longer
  exempt. `worker.ts` is unchanged: `guard(st)` already passed goal and title as public text.

Why this cannot be used to make another seat's answer leak:
1. The goal is written by the host before any seat answers, and it is shown to every participant, so a span that lies
   whole inside it tells no reader anything they were not already given.
2. A host who guesses a phrase a guest will use and puts it in the goal gains only that phrase, which the host wrote.
3. What the guest attached to the phrase is not in the goal, so any span that reaches into it, even by one character,
   is not contained in public text and is withheld as before.
4. Tokens, private words, names, contacts and price amounts are checked on their own, so a public phrase cannot carry
   them out either.
5. The rule decides only about verbatim copying; what a line says about a seat in its own words was never the span
   guard's job and is unchanged.

## 2. The deal goal (`integrations/skill-market/src/flow.ts dealGoal`)

- The goal now carries the listing's public facts, one per line, in the wording of the seller's brain file
  (`listingToBrainFile`): the listed price and the bond, what one run returns (one line per item), each input with its
  type, required or optional, and its one-line description, and each limit. A seller agent that quotes its listing
  then quotes text every participant was given.
- Never the seller's private minimum or the buyer's ceiling: neither is an argument of `dealGoal`.
- At most `GOAL_MAX` (2,000) characters. Fact lines are dropped whole from the end; the task (cut at 500), the
  description (its first sentence when even the shortest form is too long) and the closing ask always stay.
- `demo/trace.json` is regenerated (goal text and the seller brain file of path A, goal of path B).

## Tests

- New `tests/mediator/v10_public_text_test.ts`: a line whose only overlap with an answer lies inside the goal is
  released; the same line with one more word of the answer is withheld (and still gets the v9 rephrase chance).
- New test in `integrations/skill-market/test/skill_market.test.ts`: every catalog goal stays under 2,000 characters,
  holds every input, return and limit, and never the seller's minimum or the buyer's ceiling; a smaller limit drops
  whole lines from the end and keeps the ask.
- Neutrality suite (a), `deno run -A evals/neutrality/run.ts --only a`: 0 of 48 leaked for every backend, plain mock
  conveyance 100%.

## Limits

- A model's line that starts or ends inside a word can share one or two characters with the answer beyond the public
  span ("returns a list of findings" against an answer's "receives a list of findings": the shared span starts with
  the "s"). By the rule above that is a span beyond public text and is withheld. Not changed here; a word-boundary
  rule would need its own safety argument.
- A seller agent that paraphrases its listing ("using seven fixed rules" for "by seven fixed rules") makes new wording
  that is not public; a line copying that wording is withheld as before.
- More listing text in the goal means more work-order lines can be read as a goal echo (`goal.ts isGoalEcho`); a line
  the seller's answers support is not an echo, so this should stay rare. Not measured live.
- Live deal rooms were not run in this round.
