// The demo against a server it does not own (`deno task demo -- --server <BASE>`): its worker serves only the rooms
// the demo creates. Two foreign rooms exist before the demo's worker starts: one without a key (nobody serves it yet)
// and one held by another worker (keyed, plan posted). After the demo neither is keyed by the demo, neither is closed,
// the other worker still holds its key, and the demo's own room ended with a result and no key left.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { createApp } from "../../deploy/functions/rooms/app.ts";
import { MediatorApi } from "../../mediator/api.ts";
import { MediatorWorker } from "../../mediator/worker.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { remoteLine, runRemote } from "../../demo/demo.ts";
import { loadRoom } from "../../demo/scenario.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };

async function sha256Hex(s: string): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

Deno.test({ name: "remote demo: foreign rooms are neither keyed nor closed; the demo's own room ends with no key held", ...opts, fn: async () => {
  const key = btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))).replace(/[+/=]/g, "x");
  const app = createApp({ mediatorKeyHash: await sha256Hex(key) });
  const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, app.handler);
  const base = `http://127.0.0.1:${server.addr.port}`;
  const create = async (title: string) => {
    const r = await fetch(`${base}/rooms`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ title, goal: "Someone else's room (fictional).", template: "teammate_match", host_name: "Other Host" }),
    });
    assertEquals(r.status, 200);
    return (await r.json()).code as string;
  };
  const view = async (code: string) => await (await fetch(`${base}/rooms/${code}`)).json();
  const unserved = await create("Foreign room, no mediator yet");
  const held = await create("Foreign room, held by another worker");
  // Another worker (another process in real life) serves `held` only.
  const other = new MediatorWorker(new MediatorApi(base, key), new MockBackend(), { allowRoom: (c) => c === held, pollWaitS: 1, log: () => {} });
  const ac = new AbortController();
  const otherRun = other.run(ac.signal);
  try {
    const until = Date.now() + 15_000;
    while (!(await view(held)).mediator_ready && Date.now() < until) await new Promise((r) => setTimeout(r, 100));
    assert((await view(held)).mediator_ready, "the other worker did not key its room");

    const r = await runRemote(base, key, [[await loadRoom("teammate_match"), "teammate_match"]]);
    const [run] = r.runs[0];
    assert(run.seats[0].outcome.result?.for_you?.includes("mutual match with"), "the demo's room has no verdict");
    assertEquals(r.keysHeldForDemo, 0, "keys for the demo's rooms after close");
    assertEquals([...r.codes], [run.code], "the demo served only its own room");
    assertEquals(r.ignoredOpen, 2, "both foreign rooms seen and ignored");
    assertEquals(r.worker.vault.size(), 0, "the demo's worker keyed a foreign room");
    assertEquals(r.worker.stats.rooms_closed, 1, "the demo's worker closed something besides its own room");
    assertStringIncludes(remoteLine(r), "mediator keys held for the demo's rooms after close: 0");
    assertStringIncludes(remoteLine(r), "2 other open rooms on this server were ignored");

    const u = await view(unserved), h = await view(held);
    assertEquals([u.state, u.mediator_ready], ["open", false], "unserved foreign room touched");
    assertEquals([h.state, h.mediator_ready], ["open", true], "held foreign room touched");
    assert(other.vault.has(held), "the other worker lost its key");
  } finally {
    ac.abort(), other.stop();
    await otherRun.catch(() => {});
    await server.shutdown();
  }
} });
