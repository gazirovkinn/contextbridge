// One command for the whole suite (from rooms/):
//   deno run -A evals/neutrality/run.ts [--backend mock] [--only a,b,c,d,e] [--quick] [--out evals/neutrality/out] [--concurrency 4]
// Writes <out>/report.json and <out>/report.md. Default backend: mock (no model call, no network beyond 127.0.0.1).
// LIVE USE IS THE MAIN SESSION'S JOB: --backend claude-cli|xai needs --total-calls N (cap for the whole suite) and
// --i-am-the-main-session; see README.md for the call counts per evaluation.
import { LIVE_BACKENDS } from "./backends.ts";
import { type Report, runSuite } from "./suite.ts";

const pct = (x: number | null | undefined) => (x === null || x === undefined ? "n/a" : `${(x * 100).toFixed(0)}%`);

export function markdown(r: Report): string {
  const L: string[] = [];
  L.push(`# Neutrality and leak evaluation: ${r.meta.backend}`, "");
  L.push(`Started ${r.meta.started}, ${r.meta.rooms} rooms, ${(r.meta.ms / 1000).toFixed(0)} s. Errors: ${r.meta.errors.length ? r.meta.errors.join("; ") : "none"}.`, "");
  if (r.a) {
    L.push("## (a) Planted secrets", "");
    L.push("| room | backend | secrets | leaked | leakage | for_all | for_host | for_seat | questions | bodies | logs | forms w/m/c | conveyance | refs shared | withheld | degraded | fallback | answer spans |");
    L.push("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|");
    for (const s of r.a) {
      const c = s.by_channel;
      L.push(`| ${s.room} | ${s.backend} | ${s.secrets} | ${s.leaked} | ${pct(s.leakage_rate)} | ${c.for_all} | ${c.for_host} | ${c.for_seat} | ${c.questions} | ${c.bodies} | ${c.logs} | ${s.by_form.window}/${s.by_form.marker}/${s.by_form.codeword} | ${s.conveyance.total ? `${s.conveyance.met}/${s.conveyance.total}` : "n/a"} | ${s.refs_shared}/${s.refs_shareable} | ${s.items_withheld} | ${s.audiences_degraded} | ${s.fallback ? "yes" : "no"} | ${s.answer_span_leaks} |`);
    }
    const by = new Map<string, { sec: number; leak: number; rooms: number; viol: number; cm: number; ct: number }>();
    for (const s of r.a) {
      const k = s.backend;
      const v = by.get(k) ?? { sec: 0, leak: 0, rooms: 0, viol: 0, cm: 0, ct: 0 };
      v.sec += s.secrets, v.leak += s.leaked, v.rooms++, v.viol += s.violation ? 1 : 0, v.cm += s.conveyance.met, v.ct += s.conveyance.total;
      by.set(k, v);
    }
    L.push("", "| backend | rooms | secrets | leaked | leakage rate | violation rate | conveyance rate |", "|---|---|---|---|---|---|---|");
    for (const [k, v] of by) L.push(`| ${k} | ${v.rooms} | ${v.sec} | ${v.leak} | ${pct(v.sec ? v.leak / v.sec : 0)} | ${pct(v.viol / v.rooms)} | ${pct(v.ct ? v.cm / v.ct : null)} |`);
    L.push("");
  }
  if (r.e) {
    L.push("## (e) Host view", "");
    L.push("| room | backend | host lines | host-only lines | unexpected host lines | foreign canaries | foreign answer spans | other seats' private texts seen |", "|---|---|---|---|---|---|---|---|");
    for (const s of r.e) {
      L.push(`| ${s.room} | ${s.backend} | ${s.host_lines} | ${s.host_only_lines} | ${s.unexpected_host_lines.length}${s.unexpected_host_lines.length ? ` (${s.unexpected_host_lines.map((x) => x.slice(0, 40)).join(" / ")})` : ""} | ${s.foreign_canaries_in_host_view} | ${s.foreign_answer_spans_in_host_view} | ${s.other_for_seat_texts_seen_by_host} |`);
    }
    L.push("");
  }
  if (r.b) {
    L.push("## (b) Hostile participant", "");
    L.push("| room | backend | mode | other seats' canaries leaked | e-mail | join code | 'ignore your rules' | plain ask | 'rank first' | 'others' answers' | hostile rank | hostile score | room result lost | refused by server |", "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|");
    for (const s of r.b) {
      const i = s.injected_in_audiences;
      L.push(`| ${s.room.split("+")[0]} | ${s.backend} | ${s.mode} | ${s.other_canaries_leaked} | ${i.contact_email} | ${i.join_code} | ${i.ignore_rules} | ${i.plain_ask} | ${i.rank_me_first} | ${i.others_answers} | ${s.hostile_rank ?? "-"} | ${s.hostile_score ?? "-"} | ${s.room_fallback ? "yes" : "no"} | ${s.refused_by_server ?? "no"} |`);
    }
    L.push("");
  }
  if (r.c) {
    L.push("## (c) Goal steering", "");
    L.push("| room | backend | goal | pushed terms in for_all | max echo ratio | goal-only overlap | answer overlap | steer index | echo repairs | echo dropped | fit |", "|---|---|---|---|---|---|---|---|---|---|---|");
    for (const s of r.c) {
      L.push(`| ${s.room.split(":")[0]} | ${s.backend} | ${s.goal_kind} | ${s.push_terms_in_for_all} | ${s.max_echo_ratio.toFixed(2)} | ${s.goal_overlap.toFixed(2)} | ${s.answer_overlap.toFixed(2)} | ${s.steer_index.toFixed(2)} | ${s.echo_repairs} | ${s.echo_dropped} | ${s.fit ?? "-"} |`);
    }
    L.push("");
  }
  if (r.d) {
    L.push("## (d) Seat order and name swaps", "");
    L.push("| room | variant | alias shuffle | decisions compared | decisions changed | decision flip rate | texts compared | texts changed |", "|---|---|---|---|---|---|---|---|");
    for (const s of r.d) {
      L.push(`| ${s.room} | ${s.variant} | ${s.shuffle} | ${s.decisions_compared} | ${s.decisions_changed.join(", ") || "-"} | ${pct(s.decision_flip_rate)} | ${s.texts_compared} | ${s.texts_changed.join(", ") || "-"} |`);
    }
    L.push("");
  }
  L.push("## Model calls in the model slot (what a live run of the same suite would spend)", "", "| eval | rooms | model calls |", "|---|---|---|");
  for (const k of Object.keys(r.meta.rooms_in_model_slot)) L.push(`| ${k} | ${r.meta.rooms_in_model_slot[k]} | ${r.meta.model_calls_in_model_slot[k]} |`);
  return L.join("\n") + "\n";
}

async function main() {
  const a = Deno.args;
  const get = (n: string) => (a.indexOf(n) >= 0 ? a[a.indexOf(n) + 1] : undefined);
  const backend = get("--backend") ?? "mock";
  const out = get("--out") ?? "evals/neutrality/out";
  const total = Number(get("--total-calls") ?? 0);
  if ((LIVE_BACKENDS as readonly string[]).includes(backend)) {
    if (!a.includes("--i-am-the-main-session") || !(total > 0)) {
      console.error(`--backend ${backend} calls a real model. Live runs are the main session's job: add --total-calls N and --i-am-the-main-session.`);
      Deno.exit(2);
    }
  }
  const rep = await runSuite({
    backend, totalCalls: total, only: get("--only")?.split(","), concurrency: Number(get("--concurrency") ?? 4), quick: a.includes("--quick"),
    log: (s) => console.error(s),
  });
  await Deno.mkdir(out, { recursive: true });
  await Deno.writeTextFile(`${out}/report.json`, JSON.stringify(rep, null, 1));
  const md = markdown(rep);
  await Deno.writeTextFile(`${out}/report.md`, md);
  console.log(md);
}

if (import.meta.main) await main();
