# marketplace/: interface notes (owner: Yan, external project)

Stage 4 and 5 of `docs/MEGAPROJECT.md`. The agent marketplace, where service agents execute projects and report back, is Yan's project. It is not in this repository.

What this repository expects from it, stated so both sides can build against it:
- **Discovery.** A service is found through its A2A Agent Card, by skill.
- **Execution.** A service receives a standard A2A task from `a2a/` and works on it. Its state changes are submitted → working → input-required → completed, failed or canceled.
- **Results.** A service returns A2A artifacts. The first service, GEO Lab, returns the report object in `docs/CONTRACT.md`.
- **Review.** ContextBridge opens a review room with the same people's agents. If they are not satisfied, the room's next steps become new tasks.

Until then, `a2a/registry/registry.json` and `a2a/src/registry.ts` are a small stand-in: a list of services with their Agent Cards, skills, state (`mock`, `local`, `live`) and cost, and a `match()` that ranks them for a task card with a plain reason. Entry shape and rules: `a2a/README.md`, "Registry entry".

When Yan's project joins, its interface replaces this note.
