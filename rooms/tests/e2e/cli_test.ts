// mediator/main.ts as a real process (--once, key from env) against an in-process server; one teammate_match room.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { createApp } from "../../deploy/functions/rooms/app.ts";
import { loadBrain, loadRoom, runRoom } from "../../demo/scenario.ts";

Deno.test({ name: "cli: mediator/main.ts --once runs a room to the end; logs hold counts only, never the key or answer text", sanitizeOps: false, sanitizeResources: false, fn: async () => {
  const key = "test-mediator-key-" + crypto.randomUUID();
  const hash = [...new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(key)))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const app = createApp({ mediatorKeyHash: hash });
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, app.handler);
  const base = `http://127.0.0.1:${server.addr.port}`;
  const child = new Deno.Command(Deno.execPath(), {
    args: ["run", "-A", decodeURIComponent(new URL("../../mediator/main.ts", import.meta.url).pathname), "--server", base, "--backend", "mock", "--once", "--round-wait", "15", "--seal-wait", "15", "--consent-wait", "15"],
    env: { ROOMS_MEDIATOR_KEY: key, DENO_NO_UPDATE_CHECK: "1", NO_COLOR: "1" },
    stdout: "piped", stderr: "piped",
  }).spawn();
  const outP = child.output(); // drain stdout/stderr while the room runs (no pipe back-pressure on the child)
  try {
    const run = await runRoom(base, await loadRoom("teammate_match"));
    const out = await outP; // --once: exits when no room is left open
    const log = new TextDecoder().decode(out.stderr) + new TextDecoder().decode(out.stdout);
    const events = log.split("\n").filter((l) => /refused|fallback|error|stage|closed/.test(l)).join("\n"); // counts only, safe to show
    assertEquals(out.code, 0, events);
    assertStringIncludes(run.seats[0].outcome.result!.for_you!, "mutual match with Ben Ortner", events);
    assertStringIncludes(log, '"event":"room_closed"');
    assertStringIncludes(log, '"keys_held":0');
    assert(!log.includes(key), "key never logged");
    for (const b of ["ana", "ben", "cleo"]) {
      const brain = await loadBrain(b);
      assert(!log.includes(brain.canary), "no answer text in the log");
      for (const f of brain.facts) assert(!log.includes(f.text.slice(0, 30)));
    }
    assertStringIncludes(run.seats[0].outcome.result!.for_you!, "mutual match with Ben Ortner");
  } finally {
    try { child.kill(); } catch { /* exited */ }
    await server.shutdown();
  }
} });
