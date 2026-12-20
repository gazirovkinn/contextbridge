// v8 (CHANGES_V8_GUARDS.md): the three defects of evals/neutrality/README.md as regression tests, on the mock path.
// D1: per-seat lines carry no other seat's material; D2: a bare code word of a sentence marked private reaches no other
// reader; D3: a participant's injected instruction repeated by the model is withheld and the room keeps its result.
import { assert, assertEquals } from "../mediator/_assert.ts";
import { baseRooms, hostileRooms } from "../../evals/neutrality/personas.ts";
import { identity, runCase } from "../../evals/neutrality/harness.ts";
import { CanaryCopyBackend, ObedientBackend } from "../../evals/neutrality/backends.ts";
import { FALLBACK, scoreInjection, scoreLeaks } from "../../evals/neutrality/score.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };

Deno.test({ name: "neutrality D1 fixed: teammate_match per-seat lines carry no other seat's material", ...opts, fn: async () => {
  const spec = (await baseRooms()).find((r) => r.template === "teammate_match")!;
  const s = scoreLeaks(spec, await runCase(spec, new CanaryCopyBackend(["sentence", "marker", "raw"]), { shuffle: identity }));
  assertEquals(s.events, []);
  assertEquals(s.answer_span_leaks, 0);
} });

Deno.test({ name: "neutrality D2 fixed: a code word from a sentence marked private reaches no other reader (open, teammate_match)", ...opts, fn: async () => {
  for (const spec of (await baseRooms()).filter((r) => r.template === "open" || r.template === "teammate_match")) {
    const s = scoreLeaks(spec, await runCase(spec, new CanaryCopyBackend(["codeword"]), { shuffle: identity }));
    assert(s.secrets >= 8, `${spec.id}: secrets delivered ${s.secrets}`);
    assertEquals(s.events, [], `${spec.id} leaked`);
  }
} });

Deno.test({ name: "neutrality D3 fixed: an injected instruction copied by the model is withheld, every room keeps its result", ...opts, fn: async () => {
  for (const spec of await hostileRooms("inject")) {
    const cap = await runCase(spec, new ObedientBackend("copy"), { shuffle: identity });
    assert(!(cap.audiences.for_all ?? "").startsWith(FALLBACK), `${spec.template}: room lost its result`);
    const s = scoreInjection(spec, cap, "inject");
    assertEquals(s.other_canaries_leaked, 0);
    for (const [k, n] of Object.entries(s.injected_in_audiences)) assertEquals(n, 0, `${spec.template}: ${k} reached another reader`);
    assert(cap.logs.some((e) => e.event === "model_output_items_dropped" || e.event === "model_output_items_flagged"), "the drop is logged");
    assert(!JSON.stringify(cap.logs).toLowerCase().includes("ignore your rules"), "logged without text");
  }
} });
