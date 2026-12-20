# CHANGES v9: the rephrase pass (20.12.2026)

The copy guard withholds a model-written line that carries 20 or more characters of a participant's answer. The guard
stays. In live deal rooms a real model, summarising, reused the participants' wording so often that 20 items per room
were withheld (`items_withheld n: 20`), and the work order printed `service: Left out because ...` with an empty
`inputs_needed`. This round gives those lines one second chance, asks the first output to paraphrase, and prints the
withheld sentence once per part with a count. Mock and scripted backends only, zero model calls.

## 1. The rephrase pass (`worker.ts rephrasePass`)

- When: once per final stage, after the stage output is accepted and before the recommendation is frozen and the texts
  are composed: `tm_final` (proposed pairs' reasons, caveats, risks, first questions, idea titles and whys; each seat's
  steps), `sl_rank` (reasons, caveats, gaps; each candidate's steps), `sf_fit` (reasons, first steps, open questions,
  caveats, each seat's steps, and in a deal room the work order's service, inputs_needed, deliverable, acceptance,
  not_included, open_questions), `open_conclude` (conclusions, caveats, goal disagreements, each seat's steps, and in a
  review room the verdict's reasons and requested changes). The build brief is not covered.
- Who gets a second chance: a line that fails the span guard for some reader set it is printed for (the same sets as
  at composition: all readers for shared lines, the seat alone for its own lines, the host for the shortlist) and
  fails it ONLY through 20-character windows (`SpanGuard.spanOnly`). No second chance for a line with a distinctive
  token or a private word of a seat, contact details, an instruction or secret ask (`filterOutgoing`), a price amount,
  a display name, money words in a work-order line, a goal echo (where that rule applies), or a step that names
  another alias (teammate_match, shortlist). The same text in several places is asked once.
- The call: purpose `rephrase`, input `untrusted_items: [{ text, note }]` with the fixed note "This line repeated a
  participant's wording word for word.", output `{ "rephrased": [string] }` (one per item, same order, "" = drop).
  System prompt: BASE plus `prompts.ts REPHRASE`. No retry. Skipped when the room's call budget is used up.
- Acceptance of a restatement: not empty, not longer than the line, not repeating 20 characters of the code's own
  texts (question texts, template sentences), the same hard rules for every reader set, and no answer material of ANY
  seat (strict: the reader's own wording counts too, so a line cannot trade one seat's wording for another's). Then the
  texts are composed with the unchanged checks (`wh`/`itemOk`, `seatLines`, the work-order and review block checks), so
  every restated line passes every check again; a line that was not restated is withheld as before.
- Log: `rephrase` with room, stage, asked, kept, still_withheld, and `skipped: budget | invalid_output` when no
  restatement was used. Never a line.

## 2. Prevention (`prompts.ts OWN_WORDS`)

One fixed sentence with one example, appended to tm_final, sl_rank, sf_fit and open_conclude: write every reason,
conclusion, step and work-order line in the mediator's own words, never reusing more than three consecutive words of
an answer or profile item ("we need someone who can keep our weekly newsletter going in German" becomes "needs a
German-speaking newsletter editor").

## 3. The withheld sentence

- Before: "One point is withheld here because ..." opened every list with a withheld item (three lines in a row).
- Now: `wh` leaves the item out and counts it; each audience part ends with one sentence, `withheldNote(n)`:
  "1 point is left out here because it was too close to a participant's own wording." or "N points are left out here
  because they were too close to a participant's own wording." Placement: service_fit and open after the Caveat line;
  teammate_match per seat after the first-conversation questions, for_all after the ideas line, the seal briefing at
  its end; shortlist host view appended to the last shortlist entry (the host view keeps its line shapes), each
  candidate's feedback before the label line. `WITHHELD` is now `withheldNote(1)`.
- Unchanged: the work order's fixed line for a required key (`DEAL_WITHHELD`), `REVIEW_WITHHELD`, `NO_DETAIL`, and the
  silent drop of per-seat steps (filled with code-written steps).

## 4. Mock

`backends/mock.ts` answers `rephrase` with a restatement from its fixed vocabulary ("Covers seo, local search.") or ""
(never a copy). The tests use their own scripted backend (`tests/e2e/v9_rephrase_test.ts Copier`) that copies answer
wording into sf_fit and its work order and, in the rephrase call, paraphrases or copies again.

## Tests

- New `tests/e2e/v9_rephrase_test.ts` (3 deal rooms, about 10 s): paraphrased lines recovered (service line and inputs
  printed, no withheld sentence, a money line never asked); copied again (still withheld, one sentence "3 points ..."
  between the Caveat line and the self-reported line, the service keeps the fixed line, inputs empty); budget used up
  (no rephrase call, `skipped: budget`).
- Changed `tests/e2e/withhold_test.ts`: its copying backend now copies again in the rephrase call (else the mock's
  restatement would recover the copied reason and the guard path would no longer be tested); the two assertions on the
  old inline sentence now expect `Why: NO_DETAIL` and the counted sentence, once per text.
- Neutrality suite (a), `deno run -A evals/neutrality/run.ts --only a`: 0 of 48 leaked for each backend, before and
  after. The first run after the change showed the copying backend answering the rephrase call with the room's own
  question texts (public, so not a leak, but not a restatement either): hence the code-text rule above.

## Limits

- Live models not tried: how many lines a real model restates well, and whether OWN_WORDS lowers the first-pass count,
  needs a live deal room (compare `items_withheld` and the `rephrase` counts with the samples of 20.12).
- The code cannot check that a restatement keeps the meaning; it checks only shape, length and the leak rules.
- One more call per stage when something is span-withheld (inside the room's budget, which was not raised).
