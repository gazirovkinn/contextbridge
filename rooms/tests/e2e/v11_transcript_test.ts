// v11: a mock service_fit room with a transcript, under strict, shadow and open guard profiles, then opened in the
// dashboard (page and data endpoint). A scripted backend copies a sentence of the company's answer into a reason, so
// the copy guard has something to withhold. Fictional fixtures only.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import type { Backend, ModelRequest, ModelResponse } from "../../mediator/backends/types.ts";
import { parseGuardProfile } from "../../mediator/guards.ts";
import { readTranscript, TranscriptWriter } from "../../mediator/transcript.ts";
import { loadRoom, runRoom, startLocal } from "../../demo/scenario.ts";
import { handler } from "../../dashboard/main.ts";

const opts = { sanitizeOps: false, sanitizeResources: false };
const COPIED = "nobody handles local search or answers reviews";

class Copier implements Backend {
  readonly name = "mock";
  readonly model = "copier";
  inner = new MockBackend({ v5: true });
  async complete(req: ModelRequest): Promise<ModelResponse> {
    const res = await this.inner.complete(req);
    if (req.purpose === "sf_fit") (res.data as { reasons: string[] }).reasons.push(`The company says ${COPIED}.`);
    if (req.purpose === "rephrase") res.data = { rephrased: (req.input.untrusted_items as unknown[]).map(() => "") };
    return res;
  }
}

async function room(profile: string, dir: string) {
  const local = await startLocal(new Copier(), {
    shuffle: <T>(xs: T[]) => [...xs], roundsMax: 2, guards: parseGuardProfile(profile), transcript: new TranscriptWriter(dir), summaries: true,
  });
  try {
    const run = await runRoom(local.base, await loadRoom("service_fit"));
    await local.worker.drain();
    return { code: run.code, aud: local.posted.get(run.code)!, ev: readTranscript(Deno.readTextFileSync(`${dir}/${run.code}.jsonl`)) };
  } finally {
    await local.stop();
  }
}

Deno.test({ name: "v11 transcript: strict withholds, shadow records and prints, open prints; dashboard serves the room", ...opts, fn: async () => {
  const dir = Deno.makeTempDirSync();
  try {
    const strict = await room("strict", dir);
    assert(!strict.aud.for_all.includes(COPIED), "strict: the copied line is withheld");
    const kinds = new Set(strict.ev.map((e) => e.t));
    for (const k of ["meta", "question", "answer", "model_call", "line", "result", "event", "summaries"]) assert(kinds.has(k), `event kind ${k}`);
    const meta = strict.ev.find((e) => e.t === "meta")!;
    assertEquals(meta.guard_profile, "strict");
    assert(strict.ev.some((e) => e.t === "answer" && String(e.answer).includes(COPIED)), "plaintext answer in the transcript");
    assert(strict.ev.some((e) => e.t === "line" && e.decision === "withheld" && (e.guards as string[]).includes("copy") && String(e.text).includes(COPIED)), "withheld by copy");
    const sums = strict.ev.filter((e) => e.t === "summaries").flatMap((e) => e.items as { summary: string }[]);
    assert(sums.length > 0 && sums.every((x) => x.summary.split(" ").length <= 21), "summaries of at most 20 words");

    const shadow = await room("shadow", dir);
    assertStringIncludes(shadow.aud.for_all, COPIED);
    assert(shadow.ev.some((e) => e.t === "line" && e.decision === "would_withhold" && (e.guards as string[]).includes("copy")), "shadow records would_withhold");
    assertEquals(shadow.ev.find((e) => e.t === "meta")!.guard_profile, "shadow");

    const open = await room("open", dir);
    assertStringIncludes(open.aud.for_all, COPIED);
    assert(!open.ev.some((e) => e.t === "line" && e.decision !== "kept"), "open: nothing evaluated");

    // the dashboard: page, room list, one room's data
    const h = handler(dir);
    const page = await (await h(new Request("http://127.0.0.1/"))).text();
    assertStringIncludes(page, "shows every participant's answers");
    const list = await (await h(new Request("http://127.0.0.1/api/rooms"))).json();
    assertEquals(list.rooms.length, 3);
    const v = await (await h(new Request(`http://127.0.0.1/api/rooms/${strict.code}`))).json();
    assertEquals(v.guard_profile, "strict");
    assert(v.counts.withheld.copy >= 1 && v.counts.model_calls > 0 && v.results.length === 1, JSON.stringify(v.counts));
    assert(v.entries.some((e: { kind: string; summary?: string }) => e.kind === "answer" && e.summary), "answers carry summaries");
    // round layout: question and answer as one card per seat and round; decisions table; kept lines counted
    assert(v.rounds.length >= 2 && v.rounds[0].round === "1", JSON.stringify(v.rounds.map((r: { round: string }) => r.round)));
    const cards = v.rounds.flatMap((r: { seats: Record<string, { answer: string | null; q_summary?: string }[]> }) => Object.values(r.seats).flat());
    assert(cards.length === v.counts.questions && cards.every((c: { answer: string | null }) => c.answer !== null), "every question card holds its answer");
    assert(v.decisions.some((d: { decision: string; guards: string[]; out: string }) => d.decision === "withheld" && d.guards.includes("copy") && d.out === "(left out)"), "decision row");
    assertEquals(v.kept.length, v.counts.kept);
  } finally {
    Deno.removeSync(dir, { recursive: true });
  }
} });
