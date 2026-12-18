// shortlist room: requester (host) + five candidates, mock backend, top-k 3.
import { assert, assertEquals, assertStringIncludes } from "../mediator/_assert.ts";
import { MockBackend } from "../../mediator/backends/mock.ts";
import { loadRoom, runRoom, startLocal } from "../../demo/scenario.ts";
import { EU_AI_ACT_LABEL } from "../../mediator/templates.ts";

Deno.test({ name: "shortlist: ranked top-k for the host, own feedback per candidate, counts for all", sanitizeOps: false, sanitizeResources: false, fn: async () => {
  const local = await startLocal(new MockBackend(), { shuffle: <T>(xs: T[]) => [...xs], topK: 3 });
  try {
    const run = await runRoom(local.base, await loadRoom("shortlist"));
    const host = run.seats.find((s) => s.isHost)!;
    const cands = run.seats.filter((s) => !s.isHost);
    assertEquals(cands.length, 5);
    const h = host.outcome.result!.for_you!;
    assertStringIncludes(h, EU_AI_ACT_LABEL);
    assertStringIncludes(h, "Shortlist: 3 of 5 interviewed candidates.");
    const ranked = h.split("\n").filter((l) => /^\d\. /.test(l));
    assertEquals(ranked.map((l) => l.split(" (")[0]), ["1. Elif Demir", "2. Felix Brandt", "3. Hugo Steiner"]);
    for (const l of ranked) {
      assertStringIncludes(l, "Why: Meets:");
      assertStringIncludes(l, "Caveat:"); // every positive verdict carries a caveat
    }
    assert(!h.includes("Greta Novak") && !h.includes("Ivo Petrov"), "not on the top-3");
    assertStringIncludes(h, "the host decides");
    const names = cands.map((c) => c.name);
    for (const c of cands) {
      const f = c.outcome.result!.for_you!;
      assert(f.startsWith("Feedback for your owner only."), c.name);
      assertStringIncludes(f, EU_AI_ACT_LABEL);
      for (const other of names) if (other !== c.name) assert(!f.includes(other), `${c.name} sees ${other}`);
      assert(!/score|Shortlist:|Criteria used/.test(f), "no ranking details for candidates");
      assertEquals(c.outcome.result!.shared, `5 candidates were interviewed; the host has the shortlist.\n${EU_AI_ACT_LABEL}`);
      assertEquals(c.outcome.rounds, [1, 2]);
    }
    const onList = (n: string) => cands.find((c) => c.name === n)!.outcome.result!.for_you!.includes("On the host's shortlist: yes");
    assertEquals(names.filter(onList), ["Elif Demir", "Felix Brandt", "Hugo Steiner"]);
    assertEquals(host.outcome.result!.shared, `5 candidates were interviewed; the host has the shortlist.\n${EU_AI_ACT_LABEL}`);
    assertEquals(local.worker.vault.size(), 0);
  } finally {
    await local.stop();
  }
} });
