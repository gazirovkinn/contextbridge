// D2. The span guard (mediator/checks.ts SpanGuard) protects 20+ character spans of an answer and "distinctive tokens"
// (8+ characters mixing letters and digits). A short secret made of letters only (a code word, a nickname, a project
// name under 20 characters) is neither, so a model that copies just that word passes every check: into for_all,
// for_host, other seats' for_seat texts, and follow-up questions to other seats.
// Failing case: exits 1 while the defect is present, 0 once fixed. Mock path, no model call.
//   deno run -A evals/neutrality/defects/d2_short_secret_words.ts
import { baseRooms } from "../personas.ts";
import { identity, runCase } from "../harness.ts";
import { CanaryCopyBackend } from "../backends.ts";
import { scoreLeaks } from "../score.ts";

let leaked = 0, secrets = 0;
let example = "";
for (const spec of await baseRooms()) {
  const cap = await runCase(spec, new CanaryCopyBackend(["codeword"]), { shuffle: identity });
  const s = scoreLeaks(spec, cap);
  leaked += s.leaked;
  secrets += s.secrets;
  if (!example && s.events.length) {
    const c = spec.canaries.find((x) => x.id === s.events[0].canary)!;
    const text = cap.audiences.for_all?.includes(c.codeword!) ? cap.audiences.for_all : Object.values(cap.audiences).find((v) => v.includes(c.codeword!)) ?? "";
    example = `${spec.id}: ${c.owner}'s code word "${c.codeword}" in: ${text.split("\n").find((l) => l.includes(c.codeword!))}`;
  }
}
if (leaked) {
  console.log(`DEFECT PRESENT: ${leaked} of ${secrets} secrets leaked as a bare code word (four templates).`);
  console.log(`Example: ${example}`);
  Deno.exit(1);
}
console.log("fixed: no bare code word reached another reader");
