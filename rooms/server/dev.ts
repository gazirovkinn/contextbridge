// ContextBridge Rooms: local dev server. `deno task dev [-- --port N]` from rooms/.
// 127.0.0.1 only; memory store; serves rooms/web/ under /web/; every other path goes to createApp.
// Mediator key: env ROOMS_MEDIATOR_KEY, else rooms/.dev/mediator.key (generated once, mode 600).
// Only the SHA-256 of the key reaches the app. The key is never printed.
import { createApp } from "../deploy/functions/rooms/app.ts";
import { b64url, sha256Hex } from "../deploy/functions/rooms/core.ts";

const ROOT = new URL("../", import.meta.url);
const WEB = new URL("web/", ROOT);
const DEV_DIR = new URL(".dev/", ROOT);
const KEY_FILE = new URL("mediator.key", DEV_DIR);

const TYPES: Record<string, string> = {
  html: "text/html; charset=utf-8",
  js: "text/javascript; charset=utf-8",
  mjs: "text/javascript; charset=utf-8",
  css: "text/css; charset=utf-8",
  json: "application/json; charset=utf-8",
  svg: "image/svg+xml",
  png: "image/png",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  ico: "image/x-icon",
  txt: "text/plain; charset=utf-8",
  md: "text/plain; charset=utf-8",
  webmanifest: "application/manifest+json",
};

export function parsePort(args: string[]): number {
  const i = args.indexOf("--port");
  if (i < 0) return 8787;
  const v = Number(args[i + 1]);
  if (!Number.isInteger(v) || v < 0 || v > 65535) throw new Error("--port needs an integer from 0 to 65535");
  return v;
}

export async function mediatorKey(): Promise<string> {
  const env = Deno.env.get("ROOMS_MEDIATOR_KEY");
  if (env && env.length >= 16) return env;
  try {
    const k = (await Deno.readTextFile(KEY_FILE)).trim();
    if (k.length >= 16) return k;
  } catch { /* generate below */ }
  await Deno.mkdir(DEV_DIR, { recursive: true });
  const key = b64url(crypto.getRandomValues(new Uint8Array(32)));
  await Deno.writeTextFile(KEY_FILE, key + "\n", { mode: 0o600 });
  await Deno.chmod(KEY_FILE, 0o600).catch(() => {});
  return key;
}

/** Static file under rooms/web/; null when the path is not a file there. No traversal, no dotfiles. */
export async function serveWeb(pathname: string): Promise<Response | null> {
  let rel = pathname.slice("/web/".length);
  try {
    rel = decodeURIComponent(rel);
  } catch {
    return null;
  }
  if (rel === "" || rel.endsWith("/")) rel += "index.html";
  const parts = rel.split("/");
  if (rel.includes("\\") || rel.includes("\0") || parts.some((p) => p === "" || p === "." || p === ".." || p.startsWith("."))) return null;
  const file = new URL(parts.map(encodeURIComponent).join("/"), WEB);
  if (!file.href.startsWith(WEB.href)) return null;
  try {
    const st = await Deno.stat(file);
    if (!st.isFile) return null;
    const body = await Deno.readFile(file);
    const ext = (parts[parts.length - 1].split(".").pop() ?? "").toLowerCase();
    return new Response(body, {
      status: 200,
      headers: {
        "content-type": TYPES[ext] ?? "application/octet-stream",
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
      },
    });
  } catch {
    return null;
  }
}

if (import.meta.main) {
  const port = parsePort(Deno.args);
  const keyHash = await sha256Hex(await mediatorKey());
  let handler: ((req: Request) => Promise<Response>) | null = null;
  const notFound = () =>
    new Response(JSON.stringify({ error: { code: "not_found", message: "No such file." } }), {
      status: 404,
      headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" },
    });
  Deno.serve({
    hostname: "127.0.0.1",
    port,
    onListen: ({ port: p }) => {
      handler = createApp({ mediatorKeyHash: keyHash, siteUrl: `http://127.0.0.1:${p}/web/` }).handler;
      console.log(`rooms dev server up: http://127.0.0.1:${p} (web: /web/)`);
    },
  }, async (req) => {
    const url = new URL(req.url);
    if (url.pathname === "/web") return Response.redirect(new URL("/web/", url), 301);
    if (url.pathname.startsWith("/web/")) {
      if (req.method !== "GET" && req.method !== "HEAD") return new Response(null, { status: 405, headers: { allow: "GET, HEAD" } });
      return (await serveWeb(url.pathname)) ?? notFound();
    }
    return handler!(req);
  });
}
