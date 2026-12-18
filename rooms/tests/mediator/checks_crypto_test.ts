// Unit tests: SpanGuard near misses (DESIGN 7.4.3), caveat rule, seal hash, envelope crypto and KeyVault.
import { assert, assertEquals, assertRejects } from "./_assert.ts";
import { canonicalJson, caveatRuleOk, freeze, sha256Hex, SpanGuard } from "../../mediator/checks.ts";
import { decryptEnvelope, encryptEnvelope, generateRoomKey, KeyVault } from "../../mediator/crypto.ts";

const A = "Quartz lantern hums beneath the orchard bridge at noon";
const REF = "talk at the regional student conference";
const guard = (shareRefs: boolean) =>
  new SpanGuard([
    { seatId: "A", texts: [A], evidence: [REF], shareRefs },
    { seatId: "B", texts: ["Ben likes trams."], evidence: [], shareRefs: false },
  ]);

Deno.test("span guard: 19 characters pass, 20 are refused", () => {
  const g = guard(false);
  assertEquals("quartz lantern hums".length, 19);
  assert(g.ok("Note: quartz lantern hums.", ["B"]), "19-character span passes");
  assert(!g.ok("Note: quartz lantern hums beneath.", ["B"]), "20+ character span refused");
  assertEquals("uartz lantern hums b".length, 20);
  assert(!g.ok("Note: uartz lantern hums b.", ["B"]), "exactly 20 shared characters refused");
  assert(g.ok("Note: uartz lantern hums.", ["B"]), "the same 19 shared characters pass");
});

Deno.test("span guard: case and whitespace changes are still refused", () => {
  const g = guard(false);
  assert(!g.ok("QUARTZ   LANTERN\nhums   BENEATH the orchard", ["B"]));
  assert(!g.ok("quartz\tlantern hums beneath", ["B"]));
});

Deno.test("span guard: own answer allowed only when the author is the sole reader", () => {
  const g = guard(false);
  assert(g.ok(A, ["A"]));
  assert(!g.ok(A, ["A", "B"]), "for_all-like audience");
  assert(!g.ok(A, ["B"]));
});

Deno.test("span guard: evidence refs allowed only with share_refs yes", () => {
  assert(!guard(false).ok(`Evidence: ${REF}.`, ["B"]));
  assert(guard(true).ok(`Evidence: ${REF}.`, ["B"]));
  assert(!guard(true).ok(`Evidence: ${REF}. ${A}`, ["B"]), "the answer text stays protected");
});

Deno.test("span guard: distinctive short tokens are guarded", () => {
  const g = new SpanGuard([{ seatId: "A", texts: ["the codename is ZEPHYR-4417 here"], evidence: [], shareRefs: false }]);
  assert(!g.ok("zephyr-4417", ["B"]));
});

Deno.test("caveat rule and immutable seal", async () => {
  assert(caveatRuleOk([{ verdict: "no_match", caveats: [] }]));
  assert(!caveatRuleOk([{ verdict: "strong", caveats: [] }]));
  assert(!caveatRuleOk([{ verdict: "possible", caveats: [] }]));
  assert(!caveatRuleOk([{ verdict: "yes", caveats: [] }]));
  assert(caveatRuleOk([{ verdict: "strong", caveats: ["depth is self-reported"] }]));
  const rec = freeze({ b: [1, { y: 2, x: 1 }], a: "z" });
  const h1 = await sha256Hex(canonicalJson(rec));
  const h2 = await sha256Hex(canonicalJson({ a: "z", b: [1, { x: 1, y: 2 }] }));
  assertEquals(h1, h2, "key order does not change the seal");
  assert(/^[0-9a-f]{64}$/.test(h1));
  assert(Object.isFrozen(rec) && Object.isFrozen(rec.b[1]));
  assertEquals(await sha256Hex(canonicalJson(rec)), h1, "stable");
});

Deno.test("crypto: envelope round trip, wrong AAD fails, vault destroy", async () => {
  const { privateKey, publicJwk } = await generateRoomKey();
  assertEquals(privateKey.extractable, false);
  const ctx = { code: "ABCD2345", seatId: "s_aaaaaa", questionId: "q_1" };
  const env = await encryptEnvelope(publicJwk, { answer: "hello", evidence: ["r"], confidence_label: "EXPLICIT" }, ctx);
  assertEquals(env.alg, "RSA-OAEP-256+A256GCM");
  assert(!JSON.stringify(env).includes("hello"));
  assertEquals((await decryptEnvelope(privateKey, env, ctx)).answer, "hello");
  await assertRejects(() => decryptEnvelope(privateKey, env, { ...ctx, seatId: "s_bbbbbb" }));
  await assertRejects(() => decryptEnvelope(privateKey, env, { ...ctx, questionId: "q_2" }));
  const v = new KeyVault();
  v.set(ctx.code, privateKey);
  assert(v.has(ctx.code));
  v.destroy(ctx.code);
  assertEquals(v.size(), 0);
  assertEquals(v.get(ctx.code), undefined);
});

Deno.test("span guard: code-authored public sentences cannot be claimed by a seat that copies them", () => {
  const tpl = "Only this result leaves the room; the answers stay encrypted and are not released.";
  const mats = [{ seatId: "A", texts: [`I copy this: ${tpl} ${A}`], evidence: [], shareRefs: false }];
  assert(!new SpanGuard(mats).ok(tpl, ["B"]), "without the public list the copy would block the result");
  const g = new SpanGuard(mats, [tpl]);
  assert(g.ok(tpl, ["B"]), "public sentence passes");
  assert(!g.ok(A, ["B"]), "the seat's own text stays protected");
});
