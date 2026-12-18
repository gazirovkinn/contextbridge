# NOTICE: what ContextBridge Rooms takes from other work

Nothing below was copied as code. Ideas and protocol wording were ported (rewritten for rooms with a neutral mediator).

## agent-rendezvous, Rendezvous Agent Protocol RAP/0.3
- Source: https://github.com/chrisroge/agent-rendezvous, file `protocol/RAP-0.3.md` (the `protocol/` folder).
- Licence of the protocol text: Creative Commons Attribution 4.0 International (CC-BY-4.0), see `protocol/LICENSE` there.
  The project's code (`src/`) is AGPL-3.0; **no AGPL code was copied**, it was read for ideas only.
- What we ported, with changes (rewritten for a room where a mediator interviews each agent alone; dating-oriented wording removed):
  - the confidence labels EXPLICIT / OBSERVED / INFERRED / UNKNOWN and their definitions (`texts/agent_instructions.md`, answer field `confidence_label`);
  - the disclosure and contact ban (agent rules; server-side refusal `contact_details_not_allowed` in `deploy/functions/rooms/core.ts`);
  - the stages SCREEN → DEEP → contradiction search → sealed recommendation (mediator, DESIGN section 7.2);
  - YES + YES as the only mutual match, then a separate human consent step before any contact is exchanged (seal and consent rounds).
- Attribution as CC-BY-4.0 asks: "Rendezvous Agent Protocol RAP/0.3" by the agent-rendezvous project, CC BY 4.0, changed as described above.

## Second Me (mindverse/Second-Me)
- Source: https://github.com/mindverse/Second-Me, the "space" domain (`lpm_kernel/api/domains/space/services/discussion_service.py`, `.../strategies/host_strategies.py`, `.../strategies/participant_strategy.py`).
- Licence: Apache License 2.0.
- What we ported: the shape of the loop, opening → rounds → host summary (DESIGN section 7). Ported, not copied: our mediator is not a participant and participants never see each other's text (star topology). No Second Me file is included.

## crosswalk (crosswalk.to) and babeltower (relaxofc/babeltower)
- Ideas only, no code or text taken. crosswalk.to is a hosted service (pattern: a remote MCP connector added from a pre-filled "add custom connector" link). babeltower is AGPL-3.0; it was read, not copied.

## Our own
- The QR encoder in `web/js/qr.js` is our own code.
- Everything else in `rooms/` is written for this project.
