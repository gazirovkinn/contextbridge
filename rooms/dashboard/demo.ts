// v11: one fictional mock room on an in-process server, with a transcript, to try the dashboard without a live room.
//   deno run -A dashboard/demo.ts --transcript-dir DIR [--fixture service_fit] [--guard strict|shadow|open] [--guards copy=off]
// No model calls, no network beyond 127.0.0.1.
import { MockBackend } from "../mediator/backends/mock.ts";
import { parseGuardProfile } from "../mediator/guards.ts";
import { TranscriptWriter } from "../mediator/transcript.ts";
import { loadRoom, runRoom, startLocal } from "../demo/scenario.ts";

const get = (n: string) => {
  const i = Deno.args.indexOf(n);
  return i >= 0 ? Deno.args[i + 1] : undefined;
};
const dir = get("--transcript-dir");
if (!dir) {
  console.error("usage: dashboard/demo.ts --transcript-dir DIR [--fixture service_fit] [--guard strict|shadow|open] [--guards name=mode,...]");
  Deno.exit(2);
}
const local = await startLocal(new MockBackend({ v5: true }), {
  roundsMax: 2, guards: parseGuardProfile(get("--guard") ?? "strict", get("--guards") ?? ""), transcript: new TranscriptWriter(dir), summaries: true,
});
try {
  const run = await runRoom(local.base, await loadRoom(get("--fixture") ?? "service_fit"));
  await local.worker.drain();
  console.log(`room ${run.code}: transcript ${dir}/${run.code}.jsonl`);
} finally {
  await local.stop();
}
