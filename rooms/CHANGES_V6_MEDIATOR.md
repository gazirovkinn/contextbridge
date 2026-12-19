# Mediator v6 changes (wave 6, M6, 20.12.2026)

Scope: `mediator/**`, `tests/mediator/**`, `tests/e2e/**`. Wire unchanged: no new field to or from the server.
Model calls while building this: none (mock backend only).

## 1. Next steps for teammate_match and shortlist
Before: "Your next steps:" existed only for `open` and `service_fit` (CHANGES_V5: "their final calls are unchanged").
Why they were left out (read from the code, not stated anywhere): in `teammate_match` the final call runs before the
seal round, so the model cannot know which seats end in a mutual match; in `shortlist` a candidate must learn nothing
about ranks or other candidates, and the host's requester profile is not part of the ranking call.

Now, same contract as v5 (2 to 4 bullets in `for_seat:<seat_id>`, then the auto_act line):
- `tm_final` may return `next_steps: [{alias, if_match: [..], otherwise: [..]}]`. After the seal round a seat in a
  mutual pair gets its `if_match` list, every other seat its `otherwise` list. The prompt tells the model to call the
  partner "your match" and never to guess why there was no match.
- `sl_rank` may return `next_steps: [{alias, steps}]` for candidates. The host gets two code-written steps
  (`SL_HOST_STEPS`), because the host already holds the shortlist and the ranking call sees no requester profile.
- The block is appended at the end of the seat's existing v4 text (verdict lines, feedback, EU AI Act note stay as
  they were); the body is cut first so the block always fits whole.
- Checks per step (`stepsBlock`, shared with open and service_fit): this seat is the only reader (SpanGuard), no
  display name or name word, the outgoing filter; fewer than two left: filled with code-written steps. New for these
  two templates: a step that mentions any alias other than the seat's own is left out (not rewritten), so a step can
  never point at another participant beyond what the template's result already says.
- A model that writes no steps (the default mock) keeps the v4 shape. Over-long steps are cut (`repairStepsRaw`).

## 2. Weak-agent note
Old rule (v5, `countWeak` after round 1): a seat was weak when at most half of its round-1 answers (permission question
excluded) were usable; usable = not `unknown` and not a bare "unknown / n/a / idk" word.
Why it fired in both live rooms of 18.12: round 1 of an `open` room is three questions, two of them about "this room".
`cb join` sends only the question text to its brain (`runner.py`, `self.brain.ask(q)`), so every persona answered
those two with `unknown: true` ("The owner's data does not show this."), and only the constraints question for real:
1 of 3 usable -> weak, for all four runners. The same runners then answered 5 or 6 follow-up questions in full, which
the rule never looked at. Evidence: the eight runner logs of rooms 4K7X1H1B and YQ15ERTK (A1, A2 unknown; A3, A5-A8 full).
New rule (`mediator/weak.ts`, counted in `finalStage`): every interview answer of rounds 1 to 3 counts (not the
permission, seal, consent or shortlist criterion questions); a seat is weak when MORE than half of them are empty in
substance: marked unknown, no letters or digits, a bare non-answer word, or a short (<= 160 characters) sentence that
only says the data does not answer, or refuses. Brief and structured answers are not empty.
Runner fix (outside these paths, for the main session): give the brain the room goal with each question.

## 3. Review rooms (contract with the A2A builder)
A room of template `open` whose goal, trimmed, starts with `Review:` (any case). `for_all` then holds exactly one block:

```review-verdict
verdict: accepted | changes_requested | undecided
reasons:
- 1 to 5 lines
requested_changes:
- 0 to 5 lines (none when accepted)
```

- The final call gets `review_room: true` and may return `review_verdict: {verdict, basis, reasons, requested_changes}`.
  It is validated on its own (`ReviewVerdict`), so an invalid verdict never costs the room its result.
- Fallback to `verdict: undecided` with the one line "The mediator could not state a verdict from the participants'
  answers." and a logged reason code (`review_verdict` event, `fallback`): missing, schema, `basis_goal`,
  `accepted_with_changes`, `goal_echo` (every reason only restates the goal), `no_result`, `not_enough_participants`.
- Every line: one line, no backticks, checked for all readers (no other seat's wording, no names, no contacts).
  No reason left after the checks: the verdict stays and the reason line says they were withheld.
- The rest of the result (conclusions, caveat, per-seat next steps, build brief) is as for any open room.

## 4. `--log-file <path>`
`deno task mediator -- --log-file worker.log`: every log event is appended as one JSON line with one write call (no
buffer), every run of 40+ characters of `[A-Za-z0-9_-]` replaced by `<long>` (`mediator/logfile.ts`). Stderr is unchanged.

## How to test
From `rooms/`: `deno test -A tests/mediator tests/e2e` (new: `tests/e2e/v6_steps_test.ts`,
`tests/e2e/v6_review_weak_test.ts`, `tests/mediator/weak_test.ts`, `tests/mediator/logfile_test.ts`), and `deno task test`.
`v6_steps_test.ts` copies the A2A parsing rule of `a2a/src/result.ts` and parses every seat's text with it.
