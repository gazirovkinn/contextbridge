// Findings 12 and 13 (the parts in scope): the worker notices a replaced room key; the model's child process does not
// inherit the worker's environment; room_next is not announced as read-only.
import { assert, assertEquals, cand, createRoom, http, local, opts, patchDoc, sleep, SPEAKER, start, waitClosed, waitReady } from "./_lib.ts";
import { newApp, req } from "../server/_helpers.ts";
import { denoRunner } from "../../mediator/backends/claude_cli.ts";

Deno.test({ name: "F12: a room whose stored public key was replaced is closed by the worker, not interviewed", ...opts, fn: async () => {
  const L = await local();
  try {
    const room = await createRoom(L.base, SPEAKER);
    await waitReady(L.base, room.code);
    // someone with write access to the database swaps the key the server encrypts with
    const kp = await crypto.subtle.generateKey({ name: "RSA-OAEP", modulusLength: 4096, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" }, true, ["encrypt", "decrypt"]) as CryptoKeyPair;
    const jwk = await crypto.subtle.exportKey("jwk", kp.publicKey);
    await patchDoc(L, room.code, (d) => (d.public_key_jwk = { ...d.public_key_jwk, n: jwk.n }));
    const c = cand(L.base, "Cara Fiction", "ai safety. public speaking");
    await c.join(room.code);
    const run = c.run(20_000);
    await sleep(800);
    await start(L.base, room);
    const st = await waitClosed(L.base, room.code, 15_000);
    await run;
    assertEquals([st.state, st.close_reason], ["closed", "failed"]);
    assert(L.logs.some((e) => e.event === "room_aborted" && e.why === "key_mismatch"), "the worker did not notice the replaced key");
    assert(!L.logs.some((e) => e.event === "profile_built"), "the worker went on to interview");
    assertEquals(L.worker.vault.size(), 0);
  } finally {
    await L.stop();
  }
} });

Deno.test({ name: "F13: the model's child process does not get the mediator key or any other variable of the worker", ...opts, fn: async () => {
  Deno.env.set("ROOMS_MEDIATOR_KEY", "fictional-mediator-key-0123456789");
  Deno.env.set("SUPABASE_SERVICE_ROLE_KEY", "fictional-service-key");
  const tmp = await Deno.makeTempDir({ prefix: "cbr-env-" });
  try {
    const out = await denoRunner({ exe: "/usr/bin/env", argv: [], stdin: "", cwd: tmp, timeoutMs: 10_000 });
    assertEquals(out.code, 0);
    assert(!out.stdout.includes("ROOMS_MEDIATOR_KEY") && !out.stdout.includes("fictional-mediator-key"), "the child sees ROOMS_MEDIATOR_KEY");
    assert(!out.stdout.includes("SUPABASE_SERVICE_ROLE_KEY"), "the child sees the service key");
    assert(/^PATH=/m.test(out.stdout) && /^HOME=/m.test(out.stdout), "the child still has PATH and HOME (the CLI needs them to start and sign in)");
  } finally {
    Deno.env.delete("ROOMS_MEDIATOR_KEY");
    Deno.env.delete("SUPABASE_SERVICE_ROLE_KEY");
    await Deno.remove(tmp, { recursive: true }).catch(() => {});
  }
} });

Deno.test("F13: room_next is not marked read-only (it changes seat state); status, result and help are", async () => {
  const app = await newApp();
  const r = await req(app, "POST", "/mcp", { body: { jsonrpc: "2.0", id: 1, method: "tools/list" } });
  const hint = Object.fromEntries((r.json.result.tools as { name: string; annotations: { readOnlyHint: boolean } }[]).map((t) => [t.name, t.annotations.readOnlyHint]));
  assertEquals(hint.room_next, false);
  assertEquals([hint.room_status, hint.room_result, hint.contextbridge_help, hint.room_answer], [true, true, true, false]);
  void http;
});
