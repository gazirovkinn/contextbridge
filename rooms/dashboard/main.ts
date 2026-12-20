// v11 room dashboard for the testing phase: reads the mediator's transcripts (`--transcript-dir`) and shows every room:
// one lane per seat plus the mediator, raw text or summaries, guard decisions, the final texts of all audiences, counts.
//   deno run -A dashboard/main.ts --transcript-dir DIR [--port 8788]
// Bound to 127.0.0.1 only. No external assets (the look is rooms/web/styles.css, served from disk). It shows every
// participant's answers: use it only with testers who know.
import { readTranscript, transcriptFile } from "../mediator/transcript.ts";
import { buildRoom, roomSummary } from "./model.ts";
import { PAGE } from "./page.ts";

export type DashOptions = { dir: string; port: number };

export function parseArgs(argv: string[]): DashOptions {
  const o: DashOptions = { dir: "", port: 8788 }; // 8787 is the local rooms server
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--transcript-dir") o.dir = argv[++i] ?? "";
    else if (a === "--port") {
      const n = Number(argv[++i]);
      if (!Number.isInteger(n) || n < 0 || n > 65535) throw new Error("--port needs a number from 0 to 65535");
      o.port = n;
    } else if (a !== "--") throw new Error(`Unknown argument ${a.startsWith("--") ? a : "(value)"}`);
  }
  if (!o.dir) throw new Error("--transcript-dir DIR is required");
  return o;
}

const STYLES = new URL("../web/styles.css", import.meta.url);
const json = (v: unknown, status = 200) => new Response(JSON.stringify(v), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });

async function rooms(dir: string) {
  const out = [];
  try {
    for await (const f of Deno.readDir(dir)) {
      if (!f.isFile || !f.name.endsWith(".jsonl")) continue;
      const path = `${dir}/${f.name}`;
      const st = await Deno.stat(path);
      out.push(roomSummary(f.name.slice(0, -6), readTranscript(await Deno.readTextFile(path)), st.mtime?.getTime() ?? 0));
    }
  } catch { /* no directory yet: no rooms */ }
  return out.sort((a, b) => b.updated.localeCompare(a.updated));
}

export function handler(dir: string): (req: Request) => Promise<Response> {
  return async (req) => {
    const url = new URL(req.url);
    if (req.method !== "GET") return new Response("method not allowed", { status: 405 });
    if (url.pathname === "/") return new Response(PAGE, { headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" } });
    if (url.pathname === "/styles.css") {
      try {
        return new Response(await Deno.readTextFile(STYLES), { headers: { "content-type": "text/css; charset=utf-8" } });
      } catch {
        return new Response("", { headers: { "content-type": "text/css" } });
      }
    }
    if (url.pathname === "/api/rooms") return json({ dir_set: true, rooms: await rooms(dir) });
    const m = url.pathname.match(/^\/api\/rooms\/([A-Za-z0-9_-]{1,40})$/);
    if (m) {
      try {
        const text = await Deno.readTextFile(`${dir}/${transcriptFile(m[1])}`);
        return json(buildRoom(m[1], readTranscript(text)));
      } catch {
        return json({ error: "not_found" }, 404);
      }
    }
    return new Response("not found", { status: 404 });
  };
}

if (import.meta.main) {
  let o: DashOptions;
  try {
    o = parseArgs(Deno.args);
  } catch (e) {
    console.error(`dashboard: ${(e as Error).message}`);
    Deno.exit(2);
  }
  const server = Deno.serve({ hostname: "127.0.0.1", port: o.port, onListen: ({ port }) => {
    console.error(`dashboard: http://127.0.0.1:${port}/  (transcripts: ${o.dir})`);
    console.error("This view shows every participant's answers in plaintext. Use it only with testers who were told.");
  } }, handler(o.dir));
  await server.finished;
}
