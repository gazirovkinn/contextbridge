// Mock of the seat-side REST routes of DESIGN.md section 4 (prefer real_server.ts, which runs the real core), for looking at every page state in a
// browser before (or without) S1's dev server. Not used by the automated tests; no mediator logic.
// Run from rooms/: deno run --allow-net=127.0.0.1 --allow-read=web tests/web/mock_server.ts --port 8788
// Control routes (curl, POST): /_mock/<code>/mediator, /_mock/<code>/join?name=..., /_mock/<code>/full,
//   /_mock/<code>/result, /_mock/<code>/close?reason=completed|timed_out, /_mock/down (toggle 503 without JSON).

const port = Number(Deno.args[Deno.args.indexOf("--port") + 1] || 8788);
const ALPH = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
type Room = {
  code: string; title: string; goal: string; template: string; state: string; host: string; token: string;
  names: string[]; mediator_ready: boolean; max: number; expires_at: string; result?: { for_you: string; shared: string };
  close_reason?: string; progress: number; locked: boolean;
};
const rooms = new Map<string, Room>();
let down = false;

const cors = {
  "access-control-allow-origin": "*",
  "access-control-allow-methods": "GET, POST, OPTIONS",
  "access-control-allow-headers": "authorization, content-type, mcp-protocol-version, accept",
};
const json = (status: number, body: unknown) =>
  new Response(JSON.stringify(body), { status, headers: { ...cors, "content-type": "application/json" } });
const err = (status: number, code: string) => json(status, { error: { code, message: code }, next: "agent-only sentence (must never appear on a page)" });
const rnd = (n: number) => Array.from(crypto.getRandomValues(new Uint8Array(n)), (b) => ALPH[b % 32]).join("");
const status = (r: Room) => ({
  code: r.code, title: r.title, template: r.template, state: r.state, participants: r.names.length,
  joined_names: [], locked: r.locked, progress: r.progress, mediator_ready: r.mediator_ready, expires_at: r.expires_at,
  // Same fields as the real core's public status (checked in real_core_test.ts): no close_reason, no max_participants.
});
const types: Record<string, string> = { html: "text/html; charset=utf-8", js: "text/javascript; charset=utf-8", css: "text/css; charset=utf-8" };

Deno.serve({ port, hostname: "127.0.0.1" }, async (req) => {
  const url = new URL(req.url);
  const p = url.pathname;
  if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
  if (p.startsWith("/web/")) {
    const rel = p.slice(5) || "index.html";
    if (rel.includes("..")) return new Response("no", { status: 400 });
    try {
      const body = await Deno.readFile("web/" + rel);
      return new Response(body, { headers: { "content-type": types[rel.split(".").pop()!] || "application/octet-stream", "cache-control": "no-store" } });
    } catch {
      return new Response("not found", { status: 404 });
    }
  }
  if (p === "/_mock/down") {
    down = !down;
    return json(200, { down });
  }
  if (down) return new Response("Service Unavailable", { status: 503, headers: cors });
  const ctl = p.match(/^\/_mock\/([0-9A-Z]{8})\/([a-z]+)$/);
  if (ctl) {
    const r = rooms.get(ctl[1]);
    if (!r) return err(404, "not_found");
    const what = ctl[2];
    if (what === "mediator") r.mediator_ready = true;
    if (what === "join") {
      if (r.locked) return err(409, "room_locked");
      r.names.push(url.searchParams.get("name") || "Guest " + "ABCDEFGHIJKLMNOP"[r.names.length % 16]);
    }
    if (what === "full") r.max = r.names.length;
    if (what === "result") {
      r.state = "closing";
      r.progress = 0.95;
      r.result = {
        for_you: "3 participants, 1 mutual match.\nDid not respond: none.\n<b>not bold</b> <script>alert(1)</script>",
        shared: "Mutual matches: 1.\n\nJoint project ideas:\n1. Museum audio guide\n2. Voice notes for field research",
      };
    }
    if (what === "close") {
      r.state = "closed";
      r.progress = 1;
      r.close_reason = url.searchParams.get("reason") || "completed";
      if (r.close_reason === "timed_out" && !r.result) r.result = { for_you: "", shared: "This room timed out without a result." };
    }
    if (what === "expire") r.expires_at = new Date(Date.now() - 1000).toISOString();
    return json(200, status(r));
  }
  if (p === "/rooms" && req.method === "POST") {
    const b = await req.json().catch(() => null);
    if (!b || typeof b.title !== "string") return err(400, "invalid_body");
    const code = rnd(8);
    const token = rnd(43);
    rooms.set(code, {
      code, title: b.title, goal: b.goal, template: b.template, state: "open", host: b.host_name, token,
      names: [b.host_name], mediator_ready: false, max: b.max_participants || 12, progress: 0, locked: false,
      expires_at: new Date(Date.now() + 30 * 60000).toISOString(),
    });
    return json(200, {
      code, join_url: `http://127.0.0.1:${port}/web/join.html?code=${code}`, host_seat: token, host_seat_id: "s_" + rnd(6),
      mediator_needed: true, share_sentence: "…", next: "agent-only sentence",
    });
  }
  const lr = p.match(/^\/rooms\/([^/]+)\/(lock|remove)$/);
  if (lr && req.method === "POST") {
    const r = rooms.get(lr[1]);
    if (!r) return err(404, "not_found");
    if (req.headers.get("authorization") !== "Bearer " + r.token) return err(401, "unauthorized");
    const b = await req.json().catch(() => ({}));
    if (lr[2] === "lock") {
      r.locked = b.locked === true;
      return json(200, { locked: r.locked, next: "agent-only sentence" });
    }
    const i = r.names.findIndex((_, k) => k > 0 && "s_" + String(k).padStart(6, "0") === b.seat_id);
    if (i < 0) return err(400, "invalid_body");
    r.names.splice(i, 1);
    return json(200, { ok: true, removed: b.seat_id, participants: r.names.length, next: "agent-only sentence" });
  }
  if (p === "/seat/status") {
    const tok = (req.headers.get("authorization") || "").replace(/^Bearer /, "");
    const r = [...rooms.values()].find((x) => x.token === tok);
    if (!r) return err(401, "unauthorized");
    return json(200, {
      ...status(r), joined_names: r.names, your_seat_id: "s_000000", your_role: "participant", is_host: true, open_questions: [],
      seats: r.names.map((n, k) => ({ seat_id: "s_" + String(k).padStart(6, "0"), display_name: n, role: "participant", is_host: k === 0, answers: 0 })),
    });
  }
  const m = p.match(/^\/rooms\/([^/]+)(\/start)?$/);
  if (m) {
    const r = rooms.get(m[1]);
    if (!r) return err(404, "not_found");
    if (!m[2]) return json(200, { ...status(r), next: "agent-only sentence" });
    if (req.headers.get("authorization") !== "Bearer " + r.token) return err(401, "unauthorized");
    if (r.state !== "open") return err(409, "wrong_state");
    if (!r.mediator_ready) return err(409, "mediator_not_ready");
    if (r.names.length < 2) return err(409, "not_enough_participants");
    r.state = "running";
    r.progress = 0.1;
    return json(200, { state: "running", next: "agent-only sentence" });
  }
  if (p === "/seat/result") {
    const tok = (req.headers.get("authorization") || "").replace(/^Bearer /, "");
    const r = [...rooms.values()].find((x) => x.token === tok);
    if (!r) return err(401, "unauthorized");
    return json(200, { state: r.state, ...(r.result ? { result: { ...r.result, generated_at: new Date().toISOString() } } : {}), next: "agent-only sentence" });
  }
  return err(404, "not_found");
});
console.log(`mock on http://127.0.0.1:${port}/web/index.html`);
