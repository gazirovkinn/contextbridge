// Pure helpers (no DOM): room codes, links, sentences, validation, status interpretation.
// Classic script that is also valid as an ES module body; the Deno tests import it.
(function (root) {
  "use strict";
  const CBR = (root.CBR = root.CBR || {});

  // ---- room code (DESIGN section 4): 8 chars Crockford base32, no I L O U ----
  const CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
  const CODE_RE = /^[0-9ABCDEFGHJKMNPQRSTVWXYZ]{8}$/;

  /** Normalises user or URL input to the 8-character code, or returns null. */
  function normalizeCode(input) {
    if (typeof input !== "string" || input.length > 40) return null;
    const s = input.toUpperCase().replace(/[\s-]/g, "").replace(/O/g, "0").replace(/[IL]/g, "1");
    return CODE_RE.test(s) ? s : null;
  }

  function formatCode(code) {
    return code.slice(0, 4) + "-" + code.slice(4);
  }

  // ---- links ----
  function mcpUrl(base) {
    return String(base).replace(/\/+$/, "") + "/mcp";
  }

  /** Official pre-fill link for Claude's "add custom connector" form (contract v0.2 point 2). */
  function installLink(connectorName, connectorUrl) {
    return (
      "https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=" +
      encodeURIComponent(connectorName) +
      "&connectorUrl=" +
      encodeURIComponent(connectorUrl)
    );
  }

  function claudeCodeCommand(base) {
    return "claude mcp add --transport http contextbridge-rooms " + mcpUrl(base);
  }

  function isHttpUrl(s) {
    try {
      const u = new URL(s);
      return u.protocol === "https:" || u.protocol === "http:";
    } catch {
      return false;
    }
  }

  const LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"];

  /**
   * The join link shown on the host page and in its QR code.
   * A page served from a public web address puts join.html next to itself (that is where guests must go);
   * otherwise (file:// or local dev) the server's join_url is used when it is a web address.
   */
  function joinUrl(loc, serverJoinUrl, code) {
    const rel = "join.html?code=" + encodeURIComponent(code);
    const isHttp = loc && (loc.protocol === "http:" || loc.protocol === "https:");
    if (isHttp && !LOCAL_HOSTS.includes(loc.hostname)) return new URL(rel, loc.href).href;
    if (typeof serverJoinUrl === "string" && isHttpUrl(serverJoinUrl)) return serverJoinUrl;
    return loc && loc.href ? new URL(rel, loc.href).href : rel;
  }

  // ---- text cleaning and validation (DESIGN section 3) ----
  const INVISIBLE_RE = /[​-‏‪-‮⁠-⁩﻿]/g;
  const CONTROL_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F-\u009F]/g;
  const CONTROL_ONE_LINE_RE = /[\u0000-\u001F\u007F-\u009F]/g;

  function cleanText(s, multiline) {
    let t = String(s == null ? "" : s).normalize("NFKC").replace(INVISIBLE_RE, "");
    t = t.replace(/\r\n?/g, "\n");
    t = multiline ? t.replace(CONTROL_RE, "") : t.replace(CONTROL_ONE_LINE_RE, " ");
    return t.trim();
  }

  const charCount = (s) => Array.from(s).length;
  // Same rule as the server: 1 to 3 words, single spaces, each word starts with a letter and holds letters, marks, ' and -.
  const NAME_RE = /^\p{L}[\p{L}\p{M}'-]*(?: \p{L}[\p{L}\p{M}'-]*){0,2}$/u;
  const SCRIPT_RES = [/\p{Script=Latin}/u, /\p{Script=Cyrillic}/u, /\p{Script=Greek}/u];
  const TEMPLATES = ["teammate_match", "shortlist", "service_fit", "open"];
  const STANCES = ["honest", "advocate"];
  const LIMITS = { title: 120, goal: 2000, name: 30, createKey: 200, maxMin: 2, maxMax: 100, maxDefault: 12 };

  function validateName(raw) {
    const v = cleanText(raw, false).replace(/ {2,}/g, " ");
    if (!v) return { value: v, error: "err_required" };
    if (charCount(v) > LIMITS.name) return { value: v, error: "err_too_long", max: LIMITS.name };
    if (!NAME_RE.test(v)) return { value: v, error: "err_name_chars" };
    if (SCRIPT_RES.filter((re) => re.test(v)).length > 1) return { value: v, error: "err_name_chars" };
    return { value: v, error: null };
  }

  /** Returns { ok, body, errors: { field: { key, max? } } } for POST /rooms. */
  function validateCreate(input) {
    const errors = {};
    const title = cleanText(input.title, false);
    if (!title) errors.title = { key: "err_required" };
    else if (charCount(title) > LIMITS.title) errors.title = { key: "err_too_long", max: LIMITS.title };
    const goal = cleanText(input.goal, true);
    if (!goal) errors.goal = { key: "err_required" };
    else if (charCount(goal) > LIMITS.goal) errors.goal = { key: "err_too_long", max: LIMITS.goal };
    const template = String(input.template || "");
    if (!TEMPLATES.includes(template)) errors.template = { key: "err_template" };
    const name = validateName(input.host_name);
    if (name.error) errors.host_name = { key: name.error, max: name.max };
    const body = { title, goal, template, host_name: name.value };
    const rawMax = input.max_participants == null ? "" : String(input.max_participants).trim();
    if (rawMax !== "") {
      const n = Number(rawMax);
      if (!Number.isInteger(n) || n < LIMITS.maxMin || n > LIMITS.maxMax) errors.max_participants = { key: "err_max_range" };
      else body.max_participants = n;
    }
    const key = String(input.create_key == null ? "" : input.create_key).trim(); // passphrase: sent as typed, no normalisation
    if (key) {
      if (charCount(key) > LIMITS.createKey) errors.create_key = { key: "err_too_long", max: LIMITS.createKey };
      else body.create_key = key;
    }
    // v5: representation mode (honest or advocate) and auto_act (sent only when switched on; off is the server default)
    const stance = input.stance == null ? "" : String(input.stance);
    if (stance) {
      if (STANCES.includes(stance)) body.stance = stance;
      else errors.stance = { key: "err_form" };
    }
    if (input.auto_act === true) body.auto_act = true;
    return { ok: Object.keys(errors).length === 0, body, errors };
  }

  /** v5: the my.html fragment "#code=XXXXXXXX&v=<view token>"; null when either part is missing or malformed. */
  function parseViewFragment(hash) {
    const h = String(hash || "").replace(/^#/, "");
    if (!h || h.length > 200) return null;
    const p = new URLSearchParams(h);
    const code = normalizeCode(p.get("code") || "");
    const v = p.get("v") || "";
    if (!code || !/^[A-Za-z0-9_-]{43}$/.test(v)) return null;
    return { code, v };
  }

  /** v5: label key and variables for a round of the host's per-round progress. */
  function roundLabel(round) {
    if (round === "seal") return { key: "round_seal", vars: {} };
    if (round === "consent") return { key: "round_consent", vars: {} };
    return { key: "round_n", vars: { n: String(round) } };
  }

  // ---- sentences for the guest ----
  function joinSentence(lang, code, name, connectorName) {
    const c = formatCode(code);
    if (lang === "ru") {
      return name
        ? `Подключись к комнате ContextBridge ${c} через коннектор ${connectorName} как мой агент, под именем ${name}. Сразу после входа дай мне ссылку my_view_url: там я вижу вопросы медиатора и твои ответы. Отвечай на вопросы медиатора только из того, что знаешь обо мне; если не знаешь, так и скажи, не придумывай. Проверяй комнату, пока не будет готов результат, и покажи его мне.`
        : `Подключись к комнате ContextBridge ${c} через коннектор ${connectorName} как мой агент; спроси меня, под каким именем. Сразу после входа дай мне ссылку my_view_url: там я вижу вопросы медиатора и твои ответы. Отвечай на вопросы медиатора только из того, что знаешь обо мне; если не знаешь, так и скажи, не придумывай. Проверяй комнату, пока не будет готов результат, и покажи его мне.`;
    }
    return name
      ? `Join the ContextBridge room ${c} with the ${connectorName} connector as my agent, with the name ${name}. Right after joining, give me the my_view_url link, where I can watch the mediator's questions and your answers. Answer the mediator's questions only from what you know about me; if you don't know, say so instead of guessing. Keep checking the room until the result is ready, then show it to me.`
      : `Join the ContextBridge room ${c} with the ${connectorName} connector as my agent; ask me which name to use. Right after joining, give me the my_view_url link, where I can watch the mediator's questions and your answers. Answer the mediator's questions only from what you know about me; if you don't know, say so instead of guessing. Keep checking the room until the result is ready, then show it to me.`;
  }

  /** `cb join` command; names are limited to letters, marks, space, ' and - so double quotes are safe. */
  function cbJoinCommand(code, name, base) {
    const n = name || "Your Name";
    return `cb join ${code} --brain ~/ContextBridge/brain/me --name "${n}" --server ${String(base).replace(/\/+$/, "")}`;
  }

  // ---- result text as a document (v6 web): pure, no DOM; the page writes every block with textContent ----
  const BRIEF_RE = /```build-brief[^\n]*\n([\s\S]*?)(?:\n```[^\n]*|$)/g;
  const NEXT_STEPS_RE = /^your next steps:?$/i;
  const LIST_RE = /^\s*[-*\u2022]\s+/;
  const HEAD_RE = /^#{1,4}\s+/;

  /** Splits plain text into lines of paragraphs, headings, lists and the "Your next steps" block. */
  function textBlocks(text, out) {
    const lines = String(text).split("\n");
    let para = [];
    const flush = () => {
      if (para.length) out.push({ type: "p", text: para.join("\n") });
      para = [];
    };
    for (let i = 0; i < lines.length; i++) {
      const line = lines[i].replace(/\s+$/, "");
      if (!line.trim()) {
        flush();
        continue;
      }
      if (NEXT_STEPS_RE.test(line.trim())) {
        flush();
        const items = [];
        while (i + 1 < lines.length && LIST_RE.test(lines[i + 1])) items.push(lines[++i].replace(LIST_RE, "").trim());
        let tail = "";
        if (i + 1 < lines.length && lines[i + 1].trim() && !HEAD_RE.test(lines[i + 1])) tail = lines[++i].trim();
        out.push({ type: "steps", head: line.trim(), items, tail });
        continue;
      }
      if (HEAD_RE.test(line)) {
        flush();
        out.push({ type: "h", text: line.replace(HEAD_RE, "").trim() });
        continue;
      }
      if (LIST_RE.test(line)) {
        flush();
        const items = [line.replace(LIST_RE, "").trim()];
        while (i + 1 < lines.length && LIST_RE.test(lines[i + 1])) items.push(lines[++i].replace(LIST_RE, "").trim());
        out.push({ type: "list", items });
        continue;
      }
      para.push(line);
    }
    flush();
  }

  /**
   * A result text as blocks: { type: "p" | "h", text }, { type: "list", items }, { type: "steps", head, items, tail },
   * { type: "brief", body, raw }. A fenced build-brief block stays whole (raw keeps the fence, for copying).
   */
  function parseResultText(text) {
    const s = String(text == null ? "" : text).replace(/\r\n?/g, "\n");
    const out = [];
    let last = 0;
    BRIEF_RE.lastIndex = 0;
    for (const m of s.matchAll(BRIEF_RE)) {
      textBlocks(s.slice(last, m.index), out);
      out.push({ type: "brief", body: m[1].replace(/\s+$/, ""), raw: m[0].trim() });
      last = m.index + m[0].length;
    }
    textBlocks(s.slice(last), out);
    return out;
  }

  // ---- status interpretation ----
  const STATES = ["open", "running", "closing", "closed"];

  // close_reason of GET /rooms/{code} (since S3) → the page's own line; "completed" and unknown reasons → "st_closed".
  const CLOSE_KEYS = {
    timed_out: "st_timed_out",
    failed: "st_closed_failed",
    no_participants: "st_closed_no_participants",
    mediator_restarted: "st_closed_restarted",
  };

  /** Maps a public status object to one message key and flags. Server text is never used as a message. */
  function describeStatus(st, nowMs) {
    if (!st || !STATES.includes(st.state)) return { key: "st_unknown", final: false };
    const expires = typeof st.expires_at === "string" ? Date.parse(st.expires_at) : NaN;
    const expired = Number.isFinite(expires) && nowMs >= expires;
    const participants = Number.isFinite(st.participants) ? st.participants : 0;
    const max = Number.isFinite(st.max_participants) ? st.max_participants : null;
    switch (st.state) {
      case "open":
        if (expired) return { key: "st_timed_out", final: false };
        if (!st.mediator_ready) return { key: "st_waiting_mediator", final: false };
        if (max !== null && participants >= max) return { key: "st_full", final: false };
        if (st.locked === true) return { key: "st_locked", final: false };
        return { key: "st_open", final: false };
      case "running":
        if (expired) return { key: "st_timed_out", final: false };
        return { key: "st_running", final: false };
      case "closing":
        return { key: "st_result_ready", final: false };
      default:
        // The public status has no close reason in DESIGN.md; use it when the server sends one.
        // (A completed room looked at after its expiry must not read "timed out", so no guess from expires_at.)
        return { key: CLOSE_KEYS[st.close_reason] || "st_closed", final: true };
    }
  }

  /** Start is allowed when the room is open, the mediator is ready and at least one guest joined. */
  function canStart(st) {
    return !!st && st.state === "open" && st.mediator_ready === true && Number(st.participants) >= 2;
  }

  function startHintKey(st) {
    if (!st || st.state !== "open") return null;
    if (!st.mediator_ready) return "start_hint_mediator";
    if (!(Number(st.participants) >= 2)) return "start_hint_guests";
    return null;
  }

  const ERROR_KEYS = {
    not_found: "st_not_found",
    room_full: "st_full",
    room_closed: "st_closed",
    room_locked: "e_room_locked",
    rate_limited: "e_rate_limited",
    create_key_required: "e_create_key",
    room_not_open: "e_room_not_open",
    mediator_not_ready: "st_waiting_mediator",
    not_enough_participants: "start_hint_guests",
    unauthorized: "e_unauthorized",
    forbidden: "e_unauthorized",
    server_busy: "e_server_busy",
    limit_reached: "e_server_busy",
    too_large: "e_invalid",
    invalid_body: "e_invalid",
    invalid_json: "e_invalid",
    unknown_field: "e_invalid",
    contact_details_not_allowed: "e_contact_details",
    wrong_state: "e_wrong_state",
    internal: "e_internal",
  };

  /** Maps a failed call to a message key. `res` is { network: true } or { status, data }. */
  function errorKey(res) {
    if (!res || res.network) return "st_unreachable";
    const code = res.data && res.data.error && typeof res.data.error.code === "string" ? res.data.error.code : "";
    if (ERROR_KEYS[code]) return ERROR_KEYS[code];
    if (res.status === 404) return "st_not_found";
    if (res.status >= 500) return "e_internal";
    return "e_unexpected";
  }

  /** Delay before the next status poll: 2.5 s visible, 15 s hidden, doubled after failures up to 20 s. */
  function pollDelay(hidden, failures) {
    const base = hidden ? 15000 : 2500;
    if (!failures) return base;
    return Math.min(base * Math.pow(2, Math.min(failures, 4)), Math.max(base, 20000));
  }

  function progressPercent(st) {
    const p = st && typeof st.progress === "number" && Number.isFinite(st.progress) ? st.progress : 0;
    return Math.round(Math.max(0, Math.min(1, p)) * 100);
  }

  CBR.core = {
    CODE_ALPHABET,
    TEMPLATES,
    LIMITS,
    normalizeCode,
    formatCode,
    mcpUrl,
    installLink,
    claudeCodeCommand,
    joinUrl,
    cleanText,
    validateName,
    validateCreate,
    parseViewFragment,
    roundLabel,
    STANCES,
    joinSentence,
    cbJoinCommand,
    describeStatus,
    CLOSE_KEYS,
    canStart,
    startHintKey,
    errorKey,
    pollDelay,
    progressPercent,
    parseResultText,
  };
})(globalThis);
