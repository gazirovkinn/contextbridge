// Tests of the web pages without a browser: pure helpers, dictionaries, and static safety checks.
import { assert, assertEquals } from "./_assert.ts";

const WEB = new URL("../../web/", import.meta.url);
const webPath = (p: string) => decodeURIComponent(new URL(p, WEB).pathname);

await import("../../web/config.js");
await import("../../web/js/i18n.js");
await import("../../web/js/core.js");
// deno-lint-ignore no-explicit-any
const CBR = (globalThis as any).CBR;
const core = CBR.core;
const cfg = CBR.config;

// ---------- install link and config ----------
Deno.test("install link is exactly the documented URL for the deployed base", () => {
  const link = core.installLink(cfg.CONNECTOR_NAME, core.mcpUrl(cfg.DEPLOYED_BASE));
  assertEquals(
    link,
    "https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=ContextBridge%20Rooms&connectorUrl=https%3A%2F%2Flkwfhwelctdsbresdpby.supabase.co%2Ffunctions%2Fv1%2Frooms%2Fmcp",
  );
});

Deno.test("connector URL and Claude Code command", () => {
  assertEquals(core.mcpUrl("https://x.example/functions/v1/rooms/"), "https://x.example/functions/v1/rooms/mcp");
  assertEquals(
    core.claudeCodeCommand(cfg.DEPLOYED_BASE),
    "claude mcp add --transport http contextbridge-rooms https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms/mcp",
  );
});

Deno.test("BASE: deployed URL except on 127.0.0.1 / localhost, never from the query string", () => {
  const D = "https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms";
  assertEquals(cfg.DEPLOYED_BASE, D);
  assertEquals(cfg.CONNECTOR_NAME, "ContextBridge Rooms");
  const loc = (href: string) => new URL(href);
  assertEquals(cfg.resolveBase(loc("http://127.0.0.1:8788/web/index.html")), "http://127.0.0.1:8788");
  assertEquals(cfg.resolveBase(loc("http://localhost:8787/web/join.html?code=X")), "http://localhost:8787");
  assertEquals(cfg.resolveBase(loc("https://example.github.io/rooms/index.html?base=https://evil.example")), D);
  assertEquals(cfg.resolveBase(loc("file:///Users/x/rooms/web/index.html")), D);
  assertEquals(cfg.resolveBase(loc("http://127.0.0.1.evil.example/")), D);
  assertEquals(cfg.resolveBase(undefined), D);
  const src = Deno.readTextFileSync(webPath("config.js"));
  assert(!/location\.(search|hash)|URLSearchParams/.test(src), "config.js must not read the query string or hash");
});

// ---------- room code ----------
Deno.test("room code normaliser", () => {
  assertEquals(core.normalizeCode("abcd-efgh"), "ABCDEFGH");
  assertEquals(core.normalizeCode(" ab cd ef gh "), "ABCDEFGH");
  assertEquals(core.normalizeCode("O0IL-1234"), "00111234"); // O→0, I/L→1
  assertEquals(core.normalizeCode("ABCDEFGU"), null); // U is not in the alphabet
  assertEquals(core.normalizeCode("ABCDEFG"), null);
  assertEquals(core.normalizeCode("ABCDEFGHJ"), null);
  assertEquals(core.normalizeCode("ABCD<EFG"), null);
  assertEquals(core.normalizeCode("<script>"), null);
  assertEquals(core.normalizeCode("ABCD%20EF"), null);
  assertEquals(core.normalizeCode(undefined), null);
  assertEquals(core.normalizeCode("A".repeat(100)), null);
  assertEquals(core.formatCode("ABCDEFGH"), "ABCD-EFGH");
  for (const ch of core.CODE_ALPHABET) assert(!"ILOU".includes(ch));
  assertEquals(core.CODE_ALPHABET.length, 32);
});

// ---------- validation mirrors DESIGN section 3 ----------
Deno.test("create form validation uses the server limits", () => {
  const ok = core.validateCreate({ title: " Team finder ", goal: "Line one\nLine two", template: "shortlist", host_name: "Mira O'Neil", max_participants: "", create_key: "  " });
  assert(ok.ok, JSON.stringify(ok.errors));
  assertEquals(ok.body, { title: "Team finder", goal: "Line one\nLine two", template: "shortlist", host_name: "Mira O'Neil" }, "a blank passphrase is not sent");
  const bad = core.validateCreate({ title: "x".repeat(121), goal: "", template: "hiring", host_name: "Mira <b>", max_participants: "101" });
  assertEquals(Object.keys(bad.errors).sort(), ["goal", "host_name", "max_participants", "template", "title"]);
  assertEquals(bad.errors.title, { key: "err_too_long", max: 120 });
  assertEquals(bad.errors.host_name.key, "err_name_chars");
  assert(core.validateCreate({ title: "t", goal: "g".repeat(2000), template: "open", host_name: "A", max_participants: "2" }).ok);
  assert(!core.validateCreate({ title: "t", goal: "g".repeat(2001), template: "open", host_name: "A" }).ok);
  assert(!core.validateCreate({ title: "t", goal: "g", template: "open", host_name: "A".repeat(31) }).ok);
  assert(core.validateCreate({ title: "t", goal: "g", template: "open", host_name: "A".repeat(30) }).ok);
  assert(!core.validateCreate({ title: "t", goal: "g", template: "open", host_name: "A", max_participants: "2.5" }).ok);
  // zero-width and bidi characters are removed; NFKC applied; a name of only invisible chars is empty
  assertEquals(core.validateCreate({ title: "a​b‮c", goal: "ｇｏａｌ", template: "open", host_name: "​" }).body.title, "abc");
  assertEquals(core.validateCreate({ title: "t", goal: "ｇｏａｌ", template: "open", host_name: "A" }).body.goal, "goal");
  assertEquals(core.validateCreate({ title: "t", goal: "g", template: "open", host_name: "​" }).errors.host_name.key, "err_required");
  assertEquals(core.validateName("Анна-Мария").error, null);
});

Deno.test("display names follow the server rule: 1 to 3 words, letters of one alphabet", () => {
  const err = (n: string) => core.validateName(n).error;
  assertEquals(err("Mira O'Neil"), null);
  assertEquals(err("Mira O'Neil-2"), "err_name_chars");
  assertEquals(err("Mira O'Neil-Smith"), null);
  assertEquals(err("Анна Мария Иванова"), null);
  assertEquals(err("Ünal Çelik"), null);
  assertEquals(err("A".repeat(30)), null);
  assertEquals(err("A".repeat(31)), "err_too_long");
  assertEquals(err("One Two Three Four"), "err_name_chars");
  assertEquals(err("Mira Анна"), "err_name_chars", "Latin and Cyrillic in one name");
  assertEquals(err("Mirа"), "err_name_chars", "a Cyrillic letter inside a Latin word");
  assertEquals(err("Μαρία Maria"), "err_name_chars", "Greek and Latin");
  assertEquals(err("Mira_1"), "err_name_chars");
  assertEquals(err("Mira."), "err_name_chars");
  assertEquals(err("Mira, Lee"), "err_name_chars");
  assertEquals(err("-Mira"), "err_name_chars");
  assertEquals(err("   "), "err_required");
  assertEquals(err("Mira   Lee"), null, "runs of spaces collapse to one, as the page sends them");
});

Deno.test("create_key is passed through when filled in, trimmed, at most 200 characters", () => {
  const base = { title: "t", goal: "g", template: "open", host_name: "Mira" };
  assertEquals(core.validateCreate({ ...base, create_key: "  open sesame " }).body.create_key, "open sesame");
  assert(!("create_key" in core.validateCreate(base).body));
  assert(!("create_key" in core.validateCreate({ ...base, create_key: "" }).body));
  assert(core.validateCreate({ ...base, create_key: "k".repeat(200) }).ok);
  const long = core.validateCreate({ ...base, create_key: "k".repeat(201) });
  assert(!long.ok);
  assertEquals(long.errors.create_key, { key: "err_too_long", max: 200 });
});

Deno.test("a locked open room has its own status line; the new error codes have their own keys", () => {
  const now = Date.parse("2026-12-18T10:00:00Z");
  const open = { state: "open", mediator_ready: true, participants: 1, expires_at: "2026-12-18T10:20:00Z" };
  assertEquals(core.describeStatus({ ...open, locked: true }, now).key, "st_locked");
  assertEquals(core.describeStatus({ ...open, locked: false }, now).key, "st_open");
  assertEquals(core.describeStatus({ ...open, locked: true, state: "running" }, now).key, "st_running");
  const code = (status: number, c: string) => core.errorKey({ status, data: { error: { code: c } } });
  assertEquals(code(429, "rate_limited"), "e_rate_limited");
  assertEquals(code(409, "room_locked"), "e_room_locked");
  assertEquals(code(403, "create_key_required"), "e_create_key");
  for (const k of ["st_locked", "e_rate_limited", "e_room_locked", "e_create_key"]) assert(CBR.I18N.en[k] && CBR.I18N.ru[k], k);
});

// ---------- guest sentence and command ----------
Deno.test("join sentence carries the formatted code and the connector name; cb join command", () => {
  const en = core.joinSentence("en", "ABCDEFGH", "Mira", "ContextBridge Rooms");
  assert(en.includes("ABCD-EFGH") && en.includes("ContextBridge Rooms") && en.includes("Mira"));
  const ru = core.joinSentence("ru", "ABCDEFGH", "", "ContextBridge Rooms");
  assert(ru.includes("ABCD-EFGH") && ru.includes("спроси меня"));
  assertEquals(
    core.cbJoinCommand("ABCDEFGH", "Mira O'Neil", "http://127.0.0.1:8788/"),
    `cb join ABCDEFGH --brain ~/ContextBridge/brain/me --name "Mira O'Neil" --server http://127.0.0.1:8788`,
  );
});

// ---------- join link ----------
Deno.test("join link: public page → next to itself; file:// or local → server join_url", () => {
  const server = "https://pages.example/rooms/join.html?code=ABCDEFGH";
  assertEquals(core.joinUrl(new URL("https://team.github.io/rooms/index.html"), server, "ABCDEFGH"), "https://team.github.io/rooms/join.html?code=ABCDEFGH");
  assertEquals(core.joinUrl(new URL("file:///Users/x/web/index.html"), server, "ABCDEFGH"), server);
  assertEquals(core.joinUrl(new URL("http://127.0.0.1:8788/web/index.html"), server, "ABCDEFGH"), server);
  assertEquals(core.joinUrl(new URL("http://127.0.0.1:8788/web/index.html"), "javascript:alert(1)", "ABCDEFGH"), "http://127.0.0.1:8788/web/join.html?code=ABCDEFGH");
  assertEquals(core.joinUrl(new URL("http://127.0.0.1:8788/web/index.html"), null, "ABCDEFGH"), "http://127.0.0.1:8788/web/join.html?code=ABCDEFGH");
});

// ---------- status interpretation ----------
Deno.test("every room state maps to a plain message key", () => {
  const now = Date.parse("2026-12-18T10:00:00Z");
  const future = "2026-12-18T10:20:00Z", past = "2026-12-18T09:59:00Z";
  const d = (st: object) => core.describeStatus(st, now).key;
  assertEquals(d({ state: "open", mediator_ready: false, participants: 1, expires_at: future }), "st_waiting_mediator");
  assertEquals(d({ state: "open", mediator_ready: true, participants: 1, expires_at: future }), "st_open");
  assertEquals(d({ state: "open", mediator_ready: true, participants: 12, max_participants: 12, expires_at: future }), "st_full");
  assertEquals(d({ state: "open", mediator_ready: true, participants: 2, expires_at: past }), "st_timed_out");
  assertEquals(d({ state: "running", mediator_ready: true, participants: 3, expires_at: future }), "st_running");
  assertEquals(d({ state: "closing" }), "st_result_ready");
  assertEquals(d({ state: "closed", expires_at: past }), "st_closed"); // no guess from expiry
  assertEquals(d({ state: "closed", close_reason: "timed_out" }), "st_timed_out");
  assertEquals(d({ state: "weird" }), "st_unknown");
  assertEquals(d(null as unknown as object), "st_unknown");
  assert(core.describeStatus({ state: "closed" }, now).final);
});

Deno.test("Start is enabled only with the mediator ready and at least one guest", () => {
  assert(!core.canStart({ state: "open", mediator_ready: false, participants: 3 }));
  assert(!core.canStart({ state: "open", mediator_ready: true, participants: 1 }));
  assert(core.canStart({ state: "open", mediator_ready: true, participants: 2 }));
  assert(!core.canStart({ state: "running", mediator_ready: true, participants: 2 }));
  assert(!core.canStart(null));
  assertEquals(core.startHintKey({ state: "open", mediator_ready: false, participants: 1 }), "start_hint_mediator");
  assertEquals(core.startHintKey({ state: "open", mediator_ready: true, participants: 1 }), "start_hint_guests");
  assertEquals(core.startHintKey({ state: "open", mediator_ready: true, participants: 2 }), null);
});

Deno.test("errors map to own message keys, never to server text", () => {
  assertEquals(core.errorKey({ network: true }), "st_unreachable");
  assertEquals(core.errorKey({ status: 404, data: { error: { code: "not_found", message: "x" }, next: "agent text" } }), "st_not_found");
  assertEquals(core.errorKey({ status: 409, data: { error: { code: "room_full" } } }), "st_full");
  assertEquals(core.errorKey({ status: 409, data: { error: { code: "mediator_not_ready" } } }), "st_waiting_mediator");
  assertEquals(core.errorKey({ status: 410, data: { error: { code: "room_closed" } } }), "st_closed");
  assertEquals(core.errorKey({ status: 401, data: { error: { code: "unauthorized" } } }), "e_unauthorized");
  assertEquals(core.errorKey({ status: 429, data: { error: { code: "server_busy" } } }), "e_server_busy");
  assertEquals(core.errorKey({ status: 502, data: null }), "e_internal");
  assertEquals(core.errorKey({ status: 418, data: {} }), "e_unexpected");
  for (const k of ["st_unreachable", "st_not_found", "st_full", "st_waiting_mediator", "st_closed", "e_unauthorized", "e_server_busy", "e_internal", "e_unexpected", "e_invalid", "e_rate_limited", "e_room_locked", "e_create_key", "st_locked", "e_room_not_open", "e_contact_details", "e_wrong_state", "start_hint_guests"]) {
    assert(k in CBR.I18N.en, `key ${k} in dictionary`);
  }
});

Deno.test("polling is gentle: 2.5 s visible, 15 s hidden, backs off after failures", () => {
  assertEquals(core.pollDelay(false, 0), 2500);
  assertEquals(core.pollDelay(true, 0), 15000);
  assertEquals(core.pollDelay(false, 1), 5000);
  assertEquals(core.pollDelay(false, 10), 20000);
  assertEquals(core.pollDelay(true, 10), 20000);
  for (let f = 0; f < 20; f++) assert(core.pollDelay(false, f) >= 2000 && core.pollDelay(false, f) <= 20000);
});

Deno.test("progress percent is clamped", () => {
  assertEquals(core.progressPercent({ progress: 0.456 }), 46);
  assertEquals(core.progressPercent({ progress: 7 }), 100);
  assertEquals(core.progressPercent({ progress: "1" }), 0);
  assertEquals(core.progressPercent({}), 0);
});

// ---------- dictionaries ----------
Deno.test("both dictionaries have the same keys and no empty values", () => {
  const en = Object.keys(CBR.I18N.en).sort();
  const ru = Object.keys(CBR.I18N.ru).sort();
  assertEquals(ru, en);
  for (const lang of ["en", "ru"]) for (const k of en) assert(String(CBR.I18N[lang][k]).trim().length > 0, `${lang}.${k} empty`);
  // placeholders match
  for (const k of en) {
    const ph = (s: string) => (s.match(/\{[a-z_]+\}/g) || []).sort().join();
    assertEquals(ph(CBR.I18N.ru[k]), ph(CBR.I18N.en[k]), `placeholders of ${k}`);
  }
});

const htmlFiles = ["index.html", "join.html", "connect.html", "my.html"];
const jsFiles = ["config.js", "js/i18n.js", "js/core.js", "js/qr.js", "js/ui.js", "js/api.js", "js/page-index.js", "js/page-join.js", "js/page-connect.js", "js/page-my.js"];

Deno.test("every key used in the pages and scripts exists in the dictionary", () => {
  const used = new Set<string>();
  for (const f of htmlFiles) {
    const s = Deno.readTextFileSync(webPath(f));
    for (const m of s.matchAll(/data-i18n(?:-ph|-aria)?="([a-z0-9_]+)"/g)) used.add(m[1]);
  }
  for (const f of jsFiles) {
    const s = Deno.readTextFileSync(webPath(f));
    for (const m of s.matchAll(/(?:CBR\.t|setStatusLine\([^,]+,)\(?\s*"([a-z0-9_]+)"/g)) used.add(m[1]);
    for (const m of s.matchAll(/"((?:st|e|err|start|result)_[a-z0-9_]+)"/g)) used.add(m[1]);
  }
  for (const k of used) assert(k in CBR.I18N.en, `missing key ${k}`);
  assert(used.size > 60, `found ${used.size} keys`);
});

// ---------- static safety checks ----------
Deno.test("no source file uses innerHTML, outerHTML, insertAdjacentHTML or document.write", () => {
  for (const f of [...jsFiles, ...htmlFiles]) {
    const s = Deno.readTextFileSync(webPath(f));
    for (const bad of ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"]) {
      assert(!s.includes(bad), `${f} uses ${bad}`);
    }
  }
});

Deno.test("pages load nothing from outside: local scripts and stylesheet only, no inline script, no external URL in CSS", () => {
  for (const f of htmlFiles) {
    const s = Deno.readTextFileSync(webPath(f));
    const scripts = [...s.matchAll(/<script\b([^>]*)>/g)];
    assert(scripts.length >= 5, `${f} scripts`);
    for (const m of scripts) {
      const src = /\bsrc="([^"]+)"/.exec(m[1]);
      assert(src, `${f}: inline <script> found`);
      assert(!/^[a-z]+:|^\/\//i.test(src![1]) && !src![1].startsWith("/"), `${f}: script src not relative: ${src![1]}`);
    }
    for (const m of s.matchAll(/<link\b([^>]*)>/g)) {
      const href = /\bhref="([^"]+)"/.exec(m[1]);
      assert(href && !/^[a-z]+:|^\/\//i.test(href[1]) && !href[1].startsWith("/"), `${f}: link not relative`);
    }
    for (const m of s.matchAll(/<(img|iframe|object|embed|source|video|audio)\b/g)) throw new Error(`${f}: ${m[1]} element`);
    // every local href/src is relative (works from file://, /web/ and any static host)
    for (const m of s.matchAll(/\b(?:href|src)="([^"]+)"/g)) {
      const v = m[1];
      if (/^https:\/\/(claude\.com|code\.claude\.com)\/docs\//.test(v)) continue; // documentation links (not loaded)
      assert(!/^[a-z]+:|^\/\//i.test(v) && !v.startsWith("/"), `${f}: non-relative URL ${v}`);
    }
    assert(s.includes('http-equiv="Content-Security-Policy"'), `${f}: CSP`);
    assert(!/\son[a-z]+="/i.test(s), `${f}: inline event handler`);
  }
  const css = Deno.readTextFileSync(webPath("styles.css"));
  assert(!/url\(|@import|@font-face/i.test(css), "CSS loads nothing");
});

Deno.test("the only network calls go to CBR.config.BASE", () => {
  for (const f of jsFiles) {
    const s = Deno.readTextFileSync(webPath(f));
    const fetches = [...s.matchAll(/\bfetch\(/g)].length;
    if (f === "js/api.js") {
      assertEquals(fetches, 1, "api.js has one fetch");
      assert(/fetch\(CBR\.config\.BASE/.test(s), "api.js fetches BASE");
    } else assertEquals(fetches, 0, `${f} must not fetch`);
    for (const bad of ["XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "import(", "importScripts"]) assert(!s.includes(bad), `${f} uses ${bad}`);
  }
});

Deno.test("seat token never goes into a URL; next sentences are never rendered", () => {
  const idx = Deno.readTextFileSync(webPath("js/page-index.js"));
  assert(/localStorage\.setItem\(STORE_KEY/.test(idx));
  assert(!/(location|href)[^;\n]*seat/i.test(idx), "seat near a URL");
  for (const f of jsFiles) {
    const s = Deno.readTextFileSync(webPath(f));
    assert(!/\.next\b/.test(s.replace(/poller\.now|\.now\(/g, "")), `${f} reads a next field`);
  }
});

// ---------- v5 ----------
Deno.test("v5 create form: stance honest by default, advocate on choice, auto_act only when switched on", () => {
  const base = { title: "t", goal: "g", template: "open", host_name: "Mira" };
  assertEquals(core.validateCreate({ ...base, stance: "honest", auto_act: false }).body, { ...base, stance: "honest" });
  assertEquals(core.validateCreate({ ...base, stance: "advocate", auto_act: true }).body, { ...base, stance: "advocate", auto_act: true });
  assert(!core.validateCreate({ ...base, stance: "optimistic" }).ok, "unknown stance refused");
  assert(!("auto_act" in core.validateCreate({ ...base, auto_act: "true" }).body), "only a real true is sent");
  assertEquals(core.STANCES, ["honest", "advocate"]);
  const html = Deno.readTextFileSync(webPath("index.html"));
  assert(/<input type="radio" name="stance" value="honest" checked>/.test(html), "honest checked by default");
  assert(/<input type="radio" name="stance" value="advocate">/.test(html), "advocate option");
  assert(/<input type="checkbox" id="f-auto-act" name="auto_act" aria-describedby="f-auto-act-warn">/.test(html), "auto_act box, not checked");
  assert(!/id="f-auto-act"[^>]*checked/.test(html), "auto_act off by default");
  assert(html.includes('data-i18n="f_auto_act_warn"'), "one-line warning");
  assert(html.indexOf('id="new-room-top"') < html.indexOf('id="room-code"'), "Create another room at the top of the host page");
  assert(html.includes('id="host-rounds"'), "per-round progress");
});

Deno.test("v5 my.html: view link parsed from the fragment only; token goes into the Authorization header", () => {
  const v = "A".repeat(42) + "b";
  assertEquals(core.parseViewFragment("#code=abcd-efgh&v=" + v), { code: "ABCDEFGH", v });
  assertEquals(core.parseViewFragment("#code=ABCDEFGH"), null);
  assertEquals(core.parseViewFragment("#v=" + v), null);
  assertEquals(core.parseViewFragment("#code=ABCDEFGH&v=short"), null);
  assertEquals(core.parseViewFragment("#code=ABCDEFGH&v=" + v + "%3Cscript"), null);
  assertEquals(core.parseViewFragment(""), null);
  assertEquals(core.roundLabel(2), { key: "round_n", vars: { n: "2" } });
  assertEquals(core.roundLabel("seal").key, "round_seal");
  const page = Deno.readTextFileSync(webPath("js/page-my.js"));
  assert(/location\.hash/.test(page) && !/location\.(search|href)|URLSearchParams\(root\.location\.search/.test(page), "fragment only");
  assert(!/localStorage|sessionStorage|document\.cookie/.test(page), "the view token is not stored");
  const api = Deno.readTextFileSync(webPath("js/api.js"));
  assert(/myView: \(code, viewToken\) => call\("GET", "\/rooms\/" \+ enc\(code\) \+ "\/view", \{ token: viewToken \}\)/.test(api), "GET with bearer");
  const html = Deno.readTextFileSync(webPath("my.html"));
  assert(html.includes('<meta name="referrer" content="no-referrer">') && html.includes('name="robots" content="noindex"'), "no referrer, no index");
  for (const k of ["my_page_title", "my_lead", "my_refresh", "my_seat"]) assert(html.includes(`data-i18n="${k}"`), k);
});

Deno.test("v5 the room code next to the QR is sized by its own column (never clipped)", () => {
  const css = Deno.readTextFileSync(webPath("styles.css"));
  assert(/\.stage-code \{ container-type: inline-size; min-width: 0; \}/.test(css), "container on the code column");
  const m = /\.stage-code \.code-big[^{]*\{ font-size: clamp\([0-9.]+rem, ([0-9.]+)cqi, [0-9.]+rem\); \}/.exec(css);
  assert(m, "cqi font size");
  // 9 characters (ABCD-EFGH), monospace advance at most 0.62em, letter-spacing 0.04em: width = 9 * 0.66em of the font size
  assert(Number(m![1]) * 9 * 0.66 <= 100, "fits the column: " + m![1]);
  assert(css.indexOf(".stage-code .code-big") > css.indexOf(".stage .code-big"), "declared after the older rules");
});
