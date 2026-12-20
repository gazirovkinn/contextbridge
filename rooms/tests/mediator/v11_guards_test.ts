// v11: guard profiles (parsing, overrides, the start-up table) and the transcript writer.
import { assert, assertEquals } from "./_assert.ts";
import { GUARD_NAMES, parseGuardProfile, profileLabel, profileTable } from "../../mediator/guards.ts";
import { firstSentence, readTranscript, TranscriptWriter, transcriptFile } from "../../mediator/transcript.ts";
import { buildRoom } from "../../dashboard/model.ts";

Deno.test("guard profiles: strict is the default, shadow and open set every switch, overrides win", () => {
  const s = parseGuardProfile();
  assertEquals(profileLabel(s), "strict");
  assert(GUARD_NAMES.every((n) => s.modes[n] === "on"), "strict: all on");
  assert(GUARD_NAMES.every((n) => parseGuardProfile("shadow").modes[n] === "shadow"), "shadow: all shadow");
  assert(GUARD_NAMES.every((n) => parseGuardProfile("open").modes[n] === "off"), "open: all off");
  const o = parseGuardProfile("strict", "copy=off, rephrase=shadow");
  assertEquals([o.modes.copy, o.modes.rephrase, o.modes.private], ["off", "shadow", "on"]);
  assertEquals(profileLabel(o), "strict (copy=off, rephrase=shadow)");
  for (const bad of [["lax", ""], ["strict", "copy"], ["strict", "nosuch=off"], ["strict", "copy=maybe"]]) {
    let threw = false;
    try {
      parseGuardProfile(bad[0], bad[1]);
    } catch {
      threw = true;
    }
    assert(threw, `refused: ${bad.join(" ")}`);
  }
  const t = profileTable(o);
  for (const n of GUARD_NAMES) assert(t.includes(`  ${n} `), `table names ${n}`);
  assert(t.includes("fixed (every profile)"), "fixed list printed");
});

Deno.test("transcript writer: one JSON line per event, safe file name, torn line skipped; first-sentence summary", () => {
  const dir = Deno.makeTempDirSync();
  const w = new TranscriptWriter(dir, () => Date.parse("2026-12-20T10:00:00Z"));
  w.write("ABCD-EFGH", { t: "meta", template: "open", seats: [] });
  w.write("ABCD-EFGH", { t: "answer", seat: "s_aaaaaa", answer: "Line one.\nLine two." });
  assertEquals(transcriptFile("../x/AB"), "xAB.jsonl");
  const text = Deno.readTextFileSync(`${dir}/ABCD-EFGH.jsonl`);
  assertEquals(text.split("\n").length, 3);
  const ev = readTranscript(text + '{"t":"half');
  assertEquals(ev.map((e) => e.t), ["meta", "answer"]);
  assertEquals([ev[1].room, ev[1].ts, ev[1].answer], ["ABCD-EFGH", "2026-12-20T10:00:00.000Z", "Line one.\nLine two."]);
  assertEquals(firstSentence("Seo and local search. Then reviews."), "Seo and local search.");
  assertEquals(firstSentence(Array.from({ length: 30 }, (_, i) => `w${i}`).join(" ")).split(" ").length, 21);
  const v = buildRoom("ABCD-EFGH", [...ev, { t: "line", ts: "2026-12-20T10:00:01Z", decision: "withheld", guards: ["copy"], text: "x" }, { t: "line", ts: "2026-12-20T10:00:02Z", decision: "would_withhold", guards: ["copy", "names"], text: "y" }]);
  assertEquals([v.counts.answers, v.counts.withheld, v.counts.would_withhold, v.counts.elapsed_s], [1, { copy: 1 }, { copy: 1, names: 1 }, 2]);
  Deno.removeSync(dir, { recursive: true });
});
