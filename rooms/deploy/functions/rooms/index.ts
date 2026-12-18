// Supabase Edge Function entry for ContextBridge Rooms (function name "rooms", verify_jwt = false:
// the function authenticates seats by token hash and the mediator by key hash itself).
// Limits that apply: 150 s wall clock per request (long polls are capped at 25 s by the core);
// HTML responses are rewritten to text/plain by Supabase, so the function serves JSON only and the
// web pages are static elsewhere (GitHub Pages). No import outside this folder, no npm or URL import.
import { createApp } from "./app.ts";
import { PgStore } from "./store_pg.ts";

const app = createApp({ store: PgStore.fromEnv(), basePath: "/rooms" });

Deno.serve(app.handler);
