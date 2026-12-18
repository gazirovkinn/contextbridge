// `deno task demo`: one command, no model. Starts the server in-process on a free 127.0.0.1 port with a mediator on
// the mock backend, runs the teammate_match room and the shortlist room (five candidates, --top-k 3) with scripted
// participants, and prints what the host and each participant see, then the black-box check of the store.
//
//   deno task demo                      in-process server, mock backend
//   deno task demo -- --server <BASE>   same two rooms against a deployed server; the mediator key comes from env
//                                       ROOMS_MEDIATOR_KEY (never an argument); the store is not inspectable remotely
//   deno task demo -- --all             also the service_fit room (company + GEO audit studio) and the open room
//                                       (three people, workshop date and topic): four rooms
//   deno task demo:live                 claude-cli for the teammate_match room only (within the runs.jsonl cap);
//       -- --seats 2|3 (default 2: Ana + Ben; 3 adds Cleo, who does not fit)  --rounds N (highest round, default 1 =
//       no follow-up)  --cap N (process call cap, default 9, at most 14)  --explain-withheld (prints each withheld item,
//       its readers and the matching 20-character window; off by default, the fixtures are fictional)
import { MediatorApi } from "../mediator/api.ts";
import { MediatorWorker } from "../mediator/worker.ts";
import { MockBackend } from "../mediator/backends/mock.ts";
import { makeBackend } from "../mediator/main.ts";
import { RunLog } from "../mediator/backends/runlog.ts";
import { loadRoom, type RoomFixture, type RoomRun, runRoom, startLocal } from "./scenario.ts";

const args = Deno.args;
const live = args.includes("--live");
const all = args.includes("--all");
const explain = args.includes("--explain-withheld");
const argOf = (n: string) => (args.indexOf(n) >= 0 ? args[args.indexOf(n) + 1] : undefined);
const remote = argOf("--server");
const TOP_K = 3; // five candidates: the owner's default top-5 would list everyone
// Live: two seats and no follow-up round need 5 calls (plan, 2 quarantine, screen, final); three seats and one
// follow-up round need 9 (plan, 3 quarantine, screen, 3 re-quarantine, final). The process cap is set per run
// (default 9, never above 14); the runs.jsonl cap of 40 claude-cli lines (backends/runlog.ts) is checked before every
// call on top.
const LIVE_SEATS = Math.max(2, Math.min(3, Number(argOf("--seats") ?? 2)));
const LIVE_ROUNDS_MAX = Math.max(1, Math.min(2, Number(argOf("--rounds") ?? 1)));
const LIVE_CALLS = Math.max(1, Math.min(14, Number(argOf("--cap") ?? 9)));

function block(title: string, text: string) {
  console.log(`\n--- ${title} ${"-".repeat(Math.max(3, 66 - title.length))}`);
  console.log(text.trim());
}

function show(run: RoomRun, label: string) {
  console.log(`\n========== ${label} (room ${run.code}) ==========`);
  for (const s of run.seats) {
    const r = s.outcome.result;
    const who = s.isHost ? `HOST ${s.name} (${s.role}) sees` : `${s.name} (${s.role}) sees`;
    const parts = [`for_you:\n${r?.for_you ?? "(nothing)"}`];
    if (r?.shared && r.shared !== r.for_you) parts.push(`shared:\n${r.shared}`);
    parts.push(`contact: ${r?.contact ?? "none"}`);
    block(who, parts.join("\n\n"));
  }
}

async function main() {
  const tm = await loadRoom("teammate_match");
  const sl = await loadRoom("shortlist");
  if (remote) {
    const key = Deno.env.get("ROOMS_MEDIATOR_KEY");
    if (!key) throw new Error("--server needs env ROOMS_MEDIATOR_KEY (the mediator key is never an argument)");
    const r = await runRemote(remote, key, [[tm, "teammate_match"], [sl, "shortlist, five candidates, top-3"]]);
    for (const [run, label] of r.runs) show(run, label);
    block("black box", remoteLine(r));
    return;
  }

  const local = await startLocal(new MockBackend(), { topK: TOP_K });
  try {
    let tmRun: RoomRun;
    if (live) {
      // The teammate_match room on claude-cli: pause the mock worker's view by using a separate local server.
      await local.stop();
      const backend = makeBackend("claude-cli", LIVE_CALLS, new RunLog(undefined, LIVE_CALLS));
      const withheld = new Map<string, { item: string; readers: string[]; matches: { seat: string; match: string; kind: string }[] }>();
      const l2 = await startLocal(backend, {
        topK: TOP_K, roundsMax: LIVE_ROUNDS_MAX, roundWaitMs: 240_000, sealWaitMs: 120_000, consentWaitMs: 120_000,
        ...(explain ? { onWithheld: (e) => void withheld.set(`${e.item}|${e.readers.join(",")}`, e) } : {}),
      });
      const t0 = Date.now();
      const fx = { ...tm, guests: tm.guests.slice(0, LIVE_SEATS - 1) };
      try {
        tmRun = await runRoom(l2.base, fx, { timeoutMs: 900_000 });
        show(tmRun, `teammate_match (claude-cli, sonnet; ${LIVE_SEATS} seats, rounds max ${LIVE_ROUNDS_MAX}, cap ${LIVE_CALLS})`);
        if (explain) {
          const nameOf = (id: string) => tmRun.seats.find((x) => x.seatId === id)?.name ?? id;
          const lines = [...withheld.values()].map((e, i) =>
            `${i + 1}. item: ${e.item}\n   readers: ${e.readers.map(nameOf).join(", ")}\n   ` +
            e.matches.map((m) => `${m.kind} of ${nameOf(m.seat)}'s answers: "${m.match}"`).join("; ")
          );
          block("withheld items (fictional fixtures, --explain-withheld)", lines.join("\n") || "(none)");
        }
        // Worker events carry counts and reason codes only, never answer text.
        const refused = l2.logs.filter((l) => l.event === "model_output_refused").map((l) => `${l.purpose}:${l.why}`);
        const fb = l2.logs.filter((l) => l.event === "fallback").map((l) => String(l.purpose));
        const st = l2.worker.stats;
        block("live run", `${((Date.now() - t0) / 1000).toFixed(0)} s; model calls ${st.model_calls}; refused outputs ${st.refused_outputs} [${refused.join(", ")}]; ` +
          `fallbacks ${st.fallbacks} [${fb.join(", ")}]; items_withheld ${st.items_withheld} of ${st.items_checked}; ` +
          `stages ${l2.logs.filter((l) => l.event === "stage").map((l) => l.stage).join(" > ")}`);
        storeLine(l2, "claude-cli sonnet");
      } finally {
        await l2.stop();
      }
      const l3 = await startLocal(new MockBackend(), { topK: TOP_K });
      try {
        show(await runRoom(l3.base, sl), "shortlist, five candidates, top-3 (mock)");
        storeLine(l3);
      } finally {
        await l3.stop();
      }
      return;
    }
    tmRun = await runRoom(local.base, tm);
    show(tmRun, "teammate_match");
    show(await runRoom(local.base, sl), "shortlist, five candidates, top-3");
    if (all) {
      show(await runRoom(local.base, await loadRoom("service_fit")), "service_fit, company + GEO audit studio");
      show(await runRoom(local.base, await loadRoom("open")), "open, three people plan a joint workshop");
    }
    storeLine(local);
  } finally {
    await local.stop().catch(() => {});
  }
}

function storeLine(local: Awaited<ReturnType<typeof startLocal>>, engine?: string) {
  const dump = local.store.dump();
  const text = JSON.stringify(dump);
  let plain = 0;
  for (const e of Deno.readDirSync(new URL("../fixtures/brains/", import.meta.url))) {
    if (!e.name.endsWith(".json")) continue;
    const b = JSON.parse(Deno.readTextFileSync(new URL(`../fixtures/brains/${e.name}`, import.meta.url)));
    for (const f of b.facts) if (text.includes(f.text)) plain++;
  }
  const questions = dump.rooms.reduce((n, r) => n + ((r.doc as { questions?: unknown[] }).questions?.length ?? 0), 0);
  const open = dump.rooms.filter((r) => r.doc.state !== "closed").length;
  block(
    "black box (store after close)",
    `${plain} plaintext answers, ${questions} questions, ${dump.answers.length} answer rows, ` +
      `${local.worker.vault.size() === 0 ? "mediator key destroyed" : `${local.worker.vault.size()} mediator keys still held`}` +
      ` (rooms: ${dump.rooms.length}, open: ${open}; ` +
      (engine ? `model calls: ${local.worker.stats.model_calls}, backend ${engine}` : `model calls: 0, backend mock with ${local.worker.stats.model_calls} rule-based calls`) +
      `; items_withheld: ${local.worker.stats.items_withheld} of ${local.worker.stats.items_checked})`,
  );
}

export type RemoteResult = { runs: [RoomRun, string][]; codes: Set<string>; keysHeldForDemo: number; ignoredOpen: number; worker: MediatorWorker };

/**
 * The demo's rooms against a server it does not own. The worker serves only rooms whose code is in `codes`; the set
 * exists before the worker starts (so nothing can be picked up before the filter is in place) and each code is added
 * right after POST /rooms, before anyone joins (a room seen earlier is taken up on the next tick). Foreign rooms are
 * neither keyed nor closed.
 */
export async function runRemote(base: string, key: string, rooms: [RoomFixture, string][], f?: typeof fetch): Promise<RemoteResult> {
  const codes = new Set<string>();
  const w = new MediatorWorker(new MediatorApi(base, key, f), new MockBackend(), {
    allowRoom: (c) => codes.has(c), topK: TOP_K, pollWaitS: 2, roundWaitMs: 30_000, sealWaitMs: 30_000, consentWaitMs: 30_000, log: () => {},
  });
  const ac = new AbortController();
  const p = w.run(ac.signal);
  const runs: [RoomRun, string][] = [];
  try {
    for (const [fx, label] of rooms) runs.push([await runRoom(base, fx, { timeoutMs: 180_000, f, onCreated: (c) => void codes.add(c) }), label]);
  } finally {
    ac.abort(), w.stop();
    await p.catch(() => {});
  }
  return { runs, codes, keysHeldForDemo: [...codes].filter((c) => w.vault.has(c)).length, ignoredOpen: w.ignoredOpen(), worker: w };
}

export function remoteLine(r: RemoteResult): string {
  let s = `store not inspectable remotely; mediator keys held for the demo's rooms after close: ${r.keysHeldForDemo}`;
  if (r.ignoredOpen > 0) s += `; ${r.ignoredOpen} other open rooms on this server were ignored`;
  return s + `; items_withheld: ${r.worker.stats.items_withheld} of ${r.worker.stats.items_checked}`;
}

if (import.meta.main) await main();
