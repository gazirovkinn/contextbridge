// DESIGN 7.6: a restarted mediator does not hold the room key (it lived only in the old process's memory), so it
// closes the room with "mediator_restarted" and a notice; nothing can be decrypted any more.
import { assert, assertEquals } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { MediatorApi } from "../../mediator/api.ts";
import { MediatorWorker } from "../../mediator/worker.ts";
import { loadBrain, startLocal } from "../../demo/scenario.ts";
import { Participant } from "../../agents/participant.ts";

Deno.test({ name: "restart: a new worker closes rooms whose key it does not hold", sanitizeOps: false, sanitizeResources: false, fn: async () => {
  const local = await startLocal(new MockBackend());
  let second: { ac: AbortController; run: Promise<void>; w: MediatorWorker } | undefined;
  try {
    const cr = await (await fetch(`${local.base}/rooms`, {
      method: "POST", headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: "Restart", goal: "Find a teammate (fictional).", template: "teammate_match", host_name: "Ana Kovac" }),
    })).json();
    const ben = new Participant({ base: local.base, brain: await loadBrain("ben"), waitS: 1, timeoutMs: 30_000 });
    await ben.join(cr.code);
    for (let i = 0; i < 100 && !(await (await fetch(`${local.base}/rooms/${cr.code}`)).json()).mediator_ready; i++) await new Promise((r) => setTimeout(r, 100));
    await local.stop(); // the first mediator process ends: its key is gone with it
    // A second worker (fresh process: empty KeyVault) against the same store through a fresh listener.
    const server = Deno.serve({ hostname: "127.0.0.1", port: 0, onListen() {} }, (req) => handlerOf(local)(req));
    const base2 = `http://127.0.0.1:${server.addr.port}`;
    const ac = new AbortController();
    const w2 = new MediatorWorker(new MediatorApi(base2, local.mediatorKey), new MockBackend(), { pollWaitS: 1, log: () => {} });
    second = { ac, run: w2.run(ac.signal), w: w2 };
    let doc;
    for (let i = 0; i < 100; i++) {
      doc = local.store.dump().rooms.find((r) => r.code === cr.code)!.doc;
      if (doc.state === "closed") break;
      await new Promise((r) => setTimeout(r, 100));
    }
    assertEquals([doc!.state, doc!.close_reason], ["closed", "mediator_restarted"]);
    assertEquals(w2.vault.size(), 0);
    const r = await (await fetch(`${base2}/seat/result`, { headers: { authorization: `Bearer ${ben.seat}` } })).json();
    assert(typeof r.result?.for_you === "string", "the seat still learns the room ended");
    ac.abort();
    await second.run;
    await server.shutdown();
  } finally {
    second?.ac.abort();
  }
} });

// The in-process app is reachable only through startLocal's server; keep a handle to its handler for a second listener.
function handlerOf(local: Awaited<ReturnType<typeof startLocal>>): (req: Request) => Promise<Response> {
  return local.handler;
}
