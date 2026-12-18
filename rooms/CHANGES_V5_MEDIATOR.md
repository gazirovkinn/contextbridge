# Mediator v5 changes (BUILD-B5, 18.12.2026)

Scope: `mediator/**`, `tests/mediator/**`, `tests/e2e/b5_v5_mediator_test.ts`. Wire unchanged; snapshot fields from builder A are optional.

## Contract with the server
- `RoomSnap.stance?: "honest" | "advocate"` and `RoomSnap.auto_act?: boolean` (`mediator/api.ts`). Missing = honest / false.
- Results: per-seat "Your next steps" in `audiences["for_seat:<seat_id>"]`; build brief in `audiences.for_all` as one fenced `build-brief` block.

## S3: less goal steering
- Every system prompt (`prompts.ts`, BASE): the goal is the topic plus the host's framing; listed options are examples unless the goal says only they are allowed; conclusions come from the participants.
- `plan` prompt: open questions first; options only in one question, after the open ones, always with "none of these / something else".
- Code guard (`goal.ts` `withWayOut`, used in `worker.planGoal`): a goal question that lists options (enumerated, or two or more of the goal's options) gets the fixed sentence `NONE_OF_THESE` if it has no way out; goal questions are sorted open-first. Round 1 stays the fixed open bank (no model call, no options).
- `open_conclude`: each conclusion carries `basis: participants | goal`; `goal` ones are dropped; `goal_disagreements` is printed for all as "Where participants disagreed with how the goal was framed: ...".
- Goal-echo check (`goal.ts` `isGoalEcho`): n-gram overlap >= 0.5 (trigrams for 6+ words, bigrams for 3-5) and fewer than 2 participant-only content words. Triggers one repair pass (`callChecked` soft check, logged `repair_pass`); still echoing after it: dropped, and `for_host` says "N conclusion(s) only restated the room goal and were left out". The repair pass never causes a fallback.

## S4: next steps and build brief
- `open_conclude` and `sf_fit` outputs may carry `next_steps: [{alias, steps}]` and `build_brief` (schemas optional; a v4 output still validates).
- Per seat: steps are de-aliased, checked with that seat as the only reader (SpanGuard: no other seat's wording), names removed, filled to 2 with code-written steps, cut to 4, then the auto_act line (`AUTO_ACT_NO` / `AUTO_ACT_YES`). A model that writes no steps at all leaves the v4 shape (no `for_seat`).
- Build brief: only when `isBuildGoal(goal, title)` and the model filled it. Fence and headings are written by code; each line is checked for all readers, names and contact details; at most 3,000 characters (list items dropped from the end first).
- Not done: next steps for `teammate_match` and `shortlist` (their final calls are unchanged).

## S1: advocate mode
- `stance: "advocate"`: every model call gets `ADVOCATE` (quarantine: `ADVOCATE_QUARANTINE`) appended to its system prompt; `for_host` gets `ADVOCATE_NOTE`. Honest mode: prompts as before (plus the S3 text).

## S6: agent check
- After round 1: seats that sent answers but at most half usable (empty, "unknown", n/a, undecryptable) are counted; `for_host` gets "1 participant's agent gave little usable input (possibly a weak or free-plan model)." (unnamed).

## Mock backend
- `new MockBackend({ v5: true })`: goal questions with options (without a way out, like a steering model), conclusions with a basis, next steps from each alias's own profile, a build brief for build goals. Default `new MockBackend()` keeps the v4 output, so the existing e2e tests (which assert the v4 result shape of open and service_fit rooms) stay as they are. `requests` records every request.
