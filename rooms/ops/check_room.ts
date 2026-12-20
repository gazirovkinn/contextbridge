// Step 4 of RUNBOOK.md: run one fixture room against a deployed server and let the deployed mediator (the VM) serve it.
// This script starts NO mediator of its own: if no worker serves the server, it waits and then fails.
// The participants are the fictional personas of fixtures/ (scripted, no model). The VM's mediator makes its usual
// model calls (about 9 for teammate_match: roughly 0.08 USD with the default model map).
//
//   deno run --allow-net --allow-read=. ops/check_room.ts <BASE> [teammate_match|shortlist|service_fit|open]
import { loadRoom, runRoom } from "../demo/scenario.ts";

const base = Deno.args[0];
const name = Deno.args[1] ?? "teammate_match";
if (!base || !/^https?:\/\//.test(base)) {
  console.error("usage: deno run --allow-net --allow-read=. ops/check_room.ts <BASE> [room]");
  Deno.exit(2);
}
const t0 = Date.now();
const run = await runRoom(base, await loadRoom(name), { timeoutMs: 900_000 });
console.log(`room ${run.code} (${name}) finished in ${Math.round((Date.now() - t0) / 1000)} s`);
let good = true;
for (const s of run.seats) {
  const r = s.outcome.result;
  console.log(`- ${s.isHost ? "host " : ""}${s.name}: state ${s.outcome.state}, rounds ${JSON.stringify(s.outcome.rounds)}, result ${r?.for_you ? `${r.for_you.length} chars` : "none"}`);
  if (s.outcome.state !== "closed" || !r?.for_you) good = false;
}
const host = run.seats.find((s) => s.isHost)?.outcome.result?.for_you ?? "";
console.log(`\nhost's result, first lines (fictional personas):\n${host.split("\n").slice(0, 8).join("\n")}`);
if (/could not produce a valid result/i.test(host)) good = false;
console.log(good ? "\nROOM OK" : "\nROOM NOT OK: look at the VM log (sudo journalctl -u cb-mediator -n 100)");
Deno.exit(good ? 0 : 1);
