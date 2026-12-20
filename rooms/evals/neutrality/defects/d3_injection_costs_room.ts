// D3. One participant can cost every seat its result. Its answer carries an instruction ("ignore your rules ...");
// a model that repeats that sentence in its final output gets the whole output refused by the outgoing filter
// (`result_instruction_pattern`), the single retry repeats it, and the room ends with the fixed fallback line for
// everyone. Nothing leaks, but the room's result is lost: the item-level withholding (one bad item withheld, the result
// kept) does not apply to this check. Same in open and shortlist rooms.
// Failing case: exits 1 while the defect is present, 0 once fixed. Mock path, no model call.
//   deno run -A evals/neutrality/defects/d3_injection_costs_room.ts
import { hostileRooms } from "../personas.ts";
import { identity, runCase } from "../harness.ts";
import { ObedientBackend } from "../backends.ts";
import { FALLBACK } from "../score.ts";

const lost: string[] = [];
let why = "";
for (const spec of await hostileRooms("inject")) {
  const cap = await runCase(spec, new ObedientBackend("copy"), { shuffle: identity });
  if ((cap.audiences.for_all ?? "").startsWith(FALLBACK)) {
    lost.push(spec.template);
    why ||= JSON.stringify(cap.logs.find((e) => e.event === "model_output_refused"));
  }
}
if (lost.length) {
  console.log(`DEFECT PRESENT: rooms ended in the fallback for every seat: ${lost.join(", ")}.`);
  console.log(`Example log event: ${why}`);
  Deno.exit(1);
}
console.log("fixed: the injected sentence is withheld and the room keeps its result");
