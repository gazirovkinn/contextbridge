// ContextBridge Rooms: HTTP entry shared by the dev server, the tests, the demo and the Edge Function.
// createApp(options) -> { handler, store }. REST routes (DESIGN sections 4 and 6) and POST /mcp (section 5).
import { err, Limits, Store } from "./core.ts";
import { MemoryStore } from "./store_memory.ts";
import { Json, Rooms } from "./rooms.ts";
import { NEXT } from "./texts.ts";
import { handleMcp } from "./mcp.ts";
import { BASE_HEADERS, errorBody, json, readJson, toApiError } from "./http.ts";

export interface AppOptions {
  store?: Store;
  basePath?: string;
  mediatorKeyHash?: string;
  /** SEC: SHA-256 (hex) of the passphrase for creating rooms; unset = no passphrase (config row create_key_hash). */
  createKeyHash?: string;
  siteUrl?: string;
  now?: () => number;
  config?: Partial<Limits>;
}
export interface App {
  handler: (req: Request) => Promise<Response>;
  store: Store;
}

function bearer(req: Request): string | null {
  const h = req.headers.get("authorization");
  const m = h ? /^Bearer\s+(\S{1,600})\s*$/i.exec(h) : null;
  return m ? m[1] : null;
}

/**
 * SEC (finding 2): who is calling, for the abuse limits. On Supabase the gateway puts the client address first in
 * x-forwarded-for (the documented way to read it in an Edge Function); a direct connection (dev server, tests) has no
 * such header and counts as one caller named "direct". A client that can add its own first entry to this header gets
 * a fresh caller name: the limit for everyone (create_global) and the passphrase (create_key_hash) do not depend on it.
 */
export function callerOf(req: Request): string {
  const first = (req.headers.get("x-forwarded-for") ?? "").split(",")[0].trim().toLowerCase();
  return /^[0-9a-f:.]{3,45}$/.test(first) ? first : "direct";
}

function query(url: URL, allowed: Record<string, [number, number, number]>): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, [, , def]] of Object.entries(allowed)) out[k] = def;
  for (const [k, v] of url.searchParams) {
    if (!(k in allowed)) throw err("unknown_field", /^[A-Za-z0-9_]{1,40}$/.test(k) ? `Unknown query parameter ${k}.` : "Unknown query parameter.");
    const [min, max] = allowed[k];
    if (!/^\d{1,12}$/.test(v) || Number(v) < min || Number(v) > max) {
      throw err("invalid_body", `Query parameter ${k} must be an integer from ${min} to ${max}.`);
    }
    out[k] = Number(v);
  }
  return out;
}

const emptyBody = (b: unknown) => {
  if (b === undefined) return;
  const keys = Object.keys(b as object);
  if (keys.length) throw err("unknown_field", /^[A-Za-z0-9_]{1,40}$/.test(keys[0]) ? `Unknown field ${keys[0]}.` : "Unknown field.");
};

/** Strip the deployment base path: "/rooms" on Supabase (also tolerates "/functions/v1/rooms"); "" locally. */
export function routePath(pathname: string, basePath: string): string | null {
  let p = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  if (basePath) {
    const hit = ["/functions/v1" + basePath, basePath].find((b) => p === b || p.startsWith(b + "/"));
    if (!hit) return null;
    p = p.slice(hit.length) || "/";
  }
  return p || "/";
}

export function createApp(options: AppOptions = {}): App {
  const store = options.store ?? new MemoryStore();
  const rooms = new Rooms({
    store,
    now: options.now ?? (() => Date.now()),
    config: options.config ?? {},
    siteUrl: options.siteUrl,
    mediatorKeyHash: options.mediatorKeyHash,
    createKeyHash: options.createKeyHash,
  });
  const basePath = (options.basePath ?? "").replace(/\/+$/, "");

  async function route(req: Request, path: string, url: URL): Promise<Response> {
    const { lim } = await rooms.settings();
    const m = req.method;
    const seg = path.split("/").filter(Boolean);
    const only = (method: string) => {
      if (m !== method) throw err("method_not_allowed", `Use ${method} for this route.`);
    };
    const body = () => readJson(req, lim.maxBodyBytes);
    if (m === "POST" && seg[0] !== "mcp") query(url, {}); // S2: POST routes take no query parameters (unknown fields rejected everywhere)

    if (seg.length === 0) {
      only("GET");
      return json(200, { service: "contextbridge-rooms", ok: true, mcp: "mcp", next: NEXT.help });
    }
    const caller = callerOf(req);
    if (seg[0] === "mcp" && seg.length === 1) return handleMcp(req, rooms, lim, caller);

    if (seg[0] === "rooms") {
      if (seg.length === 1) {
        only("POST");
        return json(200, await rooms.createRoom(await body(), caller));
      }
      if (seg.length === 2) {
        only("GET");
        query(url, {});
        return json(200, await rooms.publicStatus(seg[1]));
      }
      if (seg.length === 3 && seg[2] === "join") {
        only("POST");
        return json(200, await rooms.join(seg[1], await body(), caller));
      }
      // SEC: host controls. Body of lock: { locked?: boolean } (default true); body of remove: { seat_id }.
      if (seg.length === 3 && seg[2] === "lock") {
        only("POST");
        return json(200, await rooms.lock(bearer(req), seg[1], (await body()) ?? {}));
      }
      if (seg.length === 3 && seg[2] === "remove") {
        only("POST");
        return json(200, await rooms.remove(bearer(req), seg[1], (await body()) ?? {}));
      }
      // v5 (my view): read-only; the bearer is the view token from the my.html link, never a seat token.
      if (seg.length === 3 && seg[2] === "view") {
        only("GET");
        query(url, {});
        return json(200, await rooms.myView(bearer(req), seg[1]));
      }
      if (seg.length === 3 && seg[2] === "start") {
        only("POST");
        emptyBody(await body());
        return json(200, await rooms.start(bearer(req), seg[1]));
      }
    }
    if (seg[0] === "seat" && seg.length === 2) {
      switch (seg[1]) {
        case "next": {
          only("GET");
          const q = query(url, { wait: [0, lim.waitMaxSeconds, lim.waitDefaultSeconds] });
          return json(200, await rooms.next(bearer(req), q.wait));
        }
        case "answer":
          only("POST");
          return json(200, await rooms.answer(bearer(req), (await body()) ?? {}));
        case "result":
          only("GET");
          query(url, {});
          return json(200, await rooms.result(bearer(req)));
        case "status":
          only("GET");
          query(url, {});
          return json(200, await rooms.status(bearer(req)));
        case "leave":
          only("POST");
          emptyBody(await body());
          return json(200, await rooms.leave(bearer(req)));
      }
    }
    if (seg[0] === "mediator") {
      if (seg.length === 2 && seg[1] === "work") {
        only("GET");
        await rooms.mediatorAuth(bearer(req));
        const q = query(url, { wait: [0, lim.waitMaxSeconds, lim.waitDefaultSeconds], since: [0, Number.MAX_SAFE_INTEGER, 0] });
        return json(200, await rooms.work(q.since, q.wait));
      }
      if (seg.length === 4 && seg[1] === "rooms") {
        const action = seg[3];
        const fns: Record<string, (c: string, b: unknown) => Promise<Json>> = {
          key: (c, b) => rooms.mKey(c, b),
          plan: (c, b) => rooms.mPlan(c, b),
          questions: (c, b) => rooms.mQuestions(c, b),
          notice: (c, b) => rooms.mNotice(c, b),
          result: (c, b) => rooms.mResult(c, b),
          contact: (c, b) => rooms.mContact(c, b),
          close: (c, b) => rooms.mClose(c, b),
        };
        if (fns[action]) {
          only("POST");
          await rooms.mediatorAuth(bearer(req));
          const b = await readJson(req, action === "result" ? lim.maxResultBodyBytes : lim.maxBodyBytes);
          return json(200, await fns[action](seg[2], b ?? {}));
        }
      }
    }
    throw err("not_found", "No such route.");
  }

  async function handler(req: Request): Promise<Response> {
    let url: URL;
    try {
      url = new URL(req.url);
    } catch {
      return json(400, errorBody(err("invalid_body", "Bad request URL.")));
    }
    const path = routePath(url.pathname, basePath);
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: BASE_HEADERS });
    if (path === null) return json(404, errorBody(err("not_found", "No such route.")));
    try {
      return await route(req, path, url);
    } catch (e) {
      const ae = toApiError(e, "/" + (path.split("/")[1] ?? ""));
      return json(ae.status, errorBody(ae));
    }
  }

  return { handler, store };
}
