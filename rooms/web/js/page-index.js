// index.html: create a room, then show code, QR, live status, Start, and the host's result.
// The host seat token lives in localStorage of this browser only (never in a URL), for at most 12 hours.
(function (root) {
  "use strict";
  const CBR = root.CBR;
  const { $, setText, show, clear, drawQr, wireCopy, renderDoc, makePoller, initLang, renderStatusPanel, setStatusLine, statusKind } = CBR.ui;
  const core = CBR.core;
  const STORE_KEY = "cbr.host.v1";
  const MAX_AGE_MS = 12 * 60 * 60 * 1000;

  let host = null; // { code, seat, seat_id, title, join_url, base, saved_at }
  let lastStatus = null;
  let lastStatusKey = null;
  let result = null; // { for_you, shared, contact }
  let resultFinal = false;
  let resultExpired = false; // GET /seat/result said result_expired (60 minutes after close)
  let poller = null;
  let createError = null; // { key, detail }
  let fieldErrors = {};
  let seatInfo = null; // GET /seat/status of the host seat; null when it failed (then only the count is shown)
  let pendingRemove = null; // { seat_id, timer }: first click on "Remove" done, waiting for the confirming click
  let manageBusy = false;

  // ---- storage ----
  function loadHost() {
    try {
      const v = JSON.parse(root.localStorage.getItem(STORE_KEY) || "null");
      if (!v || typeof v.seat !== "string" || typeof v.saved_at !== "number") return null;
      if (!core.normalizeCode(String(v.code)) || v.base !== CBR.config.BASE || Date.now() - v.saved_at > MAX_AGE_MS) {
        root.localStorage.removeItem(STORE_KEY);
        return null;
      }
      return v;
    } catch {
      return null;
    }
  }

  function saveHost(v) {
    try {
      root.localStorage.setItem(STORE_KEY, JSON.stringify(v));
    } catch { /* storage blocked: the room still works until the page is closed */ }
  }

  function forgetHost() {
    try {
      root.localStorage.removeItem(STORE_KEY);
    } catch { /* ignore */ }
  }

  // ---- create form ----
  const FIELDS = { title: "f-title", goal: "f-goal", host_name: "f-name", max_participants: "f-max", create_key: "f-key", template: null };

  function showFieldErrors(errors) {
    for (const [field, id] of Object.entries(FIELDS)) {
      const errId = id ? id + "-err" : "f-template-err";
      const errNode = $(errId);
      const e = errors[field];
      if (e) {
        setText(errNode, CBR.t(e.key, { max: e.max }));
        show(errNode, true);
        if (id) $(id).setAttribute("aria-invalid", "true");
      } else {
        show(errNode, false);
        if (id) $(id).removeAttribute("aria-invalid");
      }
    }
  }

  function readForm() {
    const f = $("create-form");
    const tpl = f.querySelector('input[name="template"]:checked');
    const stance = f.querySelector('input[name="stance"]:checked');
    return {
      stance: stance ? stance.value : "honest",
      auto_act: $("f-auto-act").checked === true,
      title: $("f-title").value,
      goal: $("f-goal").value,
      template: tpl ? tpl.value : "",
      host_name: $("f-name").value,
      max_participants: $("f-max").value,
      create_key: $("f-key").value,
    };
  }

  function renderCreateError() {
    const msg = $("create-msg");
    const det = $("create-detail");
    if (!createError) {
      show(msg, false);
      show(det, false);
      return;
    }
    setStatusLine(msg, createError.key, "error");
    show(msg, true);
    if (createError.detail) {
      setText(det, CBR.t("server_detail", { detail: createError.detail }));
      show(det, true);
    } else show(det, false);
  }

  async function onCreate(ev) {
    ev.preventDefault();
    const v = core.validateCreate(readForm());
    fieldErrors = v.errors;
    showFieldErrors(fieldErrors);
    if (!v.ok) {
      createError = { key: "err_form" };
      renderCreateError();
      const first = Object.keys(FIELDS).find((k) => v.errors[k]);
      const id = first && FIELDS[first];
      if (id && $("more-options").contains($(id))) $("more-options").open = true;
      if (id) $(id).focus();
      return;
    }
    const btn = $("create-btn");
    btn.disabled = true;
    btn.textContent = CBR.t("creating");
    createError = null;
    renderCreateError();
    const res = await CBR.api.createRoom(v.body);
    btn.disabled = false;
    btn.textContent = CBR.t("btn_create");
    const d = res.data || {};
    if (!res.ok || typeof d.code !== "string" || typeof d.host_seat !== "string" || !core.normalizeCode(d.code)) {
      const key = res.ok ? "e_unexpected" : core.errorKey(res);
      // Only validation errors carry a useful field name; the server never echoes the value (DESIGN section 3).
      const detail = !res.ok && res.status === 400 && d.error && typeof d.error.message === "string" ? d.error.message.slice(0, 200) : null;
      createError = { key, detail };
      renderCreateError();
      return;
    }
    host = {
      code: core.normalizeCode(d.code),
      seat: d.host_seat,
      seat_id: typeof d.host_seat_id === "string" ? d.host_seat_id : null,
      title: v.body.title,
      template: v.body.template,
      stance: d.stance === "advocate" ? "advocate" : "honest",
      auto_act: d.auto_act === true,
      join_url: typeof d.join_url === "string" ? d.join_url : null,
      base: CBR.config.BASE,
      saved_at: Date.now(),
    };
    saveHost(host);
    enterRoom();
  }

  // ---- room view ----
  function enterRoom() {
    lastStatus = null;
    seatInfo = null;
    clearPending();
    show($("manage-msg"), false);
    lastStatusKey = "st_loading";
    result = null;
    resultFinal = false;
    resultExpired = false;
    show($("create-view"), false);
    show($("room-view"), true);
    $("self-token").hidden = true;
    renderSelf();
    renderRoomStatic();
    renderStatus();
    renderResult();
    if (poller) poller.stop();
    poller = makePoller(pollOnce);
    poller.start();
  }

  function joinLink() {
    return core.joinUrl(root.location, host.join_url, host.code);
  }

  function renderRoomStatic() {
    setText($("room-title"), (lastStatus && typeof lastStatus.title === "string" && lastStatus.title) || host.title || "");
    setText($("room-code"), core.formatCode(host.code));
    const link = joinLink();
    const a = $("join-link");
    a.href = link;
    setText(a, link);
    $("guest-view").href = "join.html?code=" + encodeURIComponent(host.code);
    drawQr($("join-qr"), link, CBR.t("scan_to_join") + " " + core.formatCode(host.code));
  }

  async function pollOnce() {
    const res = await CBR.api.roomStatus(host.code);
    if (res.network) {
      lastStatusKey = "st_unreachable";
      renderStatus();
      throw new Error("unreachable"); // poller backs off and keeps trying
    }
    if (!res.ok) {
      lastStatusKey = core.errorKey(res);
      renderStatus();
      if (res.status === 404) return "stop";
      throw new Error("status " + res.status);
    }
    lastStatus = res.data || {};
    const desc = core.describeStatus(lastStatus, Date.now());
    lastStatusKey = desc.key;
    if (typeof lastStatus.title === "string") setText($("room-title"), lastStatus.title);
    await fetchSeatInfo();
    if (lastStatus.state === "closing" || lastStatus.state === "closed") await fetchResult(lastStatus.state === "closed");
    renderStatus();
    renderResult();
    if (lastStatus.state === "closed" && resultFinal) return "stop";
    return undefined;
  }

  /** Names and remove buttons come from the host's own seat status; when it fails the page shows the count only. */
  async function fetchSeatInfo() {
    const st = lastStatus && lastStatus.state;
    if (st !== "open" && st !== "running") {
      seatInfo = null;
      return;
    }
    const res = await CBR.api.seatStatus(host.seat);
    seatInfo = res.ok && res.data && Array.isArray(res.data.seats) ? res.data : null;
  }

  async function fetchResult(closed) {
    if (resultFinal) return;
    const res = await CBR.api.seatResult(host.seat);
    if (!res.ok) {
      if (res.status === 401) {
        resultFinal = closed; // no key: nothing more to fetch
        lastStatusKey = "e_unauthorized";
      }
      return;
    }
    if (res.data && res.data.result_expired === true) {
      // A result fetched earlier stays visible in this tab; only a tab without one shows the expired line.
      resultExpired = !result;
      resultFinal = true;
      return;
    }
    const r = res.data && res.data.result;
    if (r && typeof r === "object") {
      result = {
        for_you: typeof r.for_you === "string" ? r.for_you : "",
        shared: typeof r.shared === "string" ? r.shared : "",
        contact: typeof r.contact === "string" ? r.contact : "",
      };
      resultFinal = true;
    } else if (closed) {
      resultFinal = true; // closed without a result for this seat
    }
  }

  /** The EU AI Act note shows for shortlist rooms: the chosen template on the form, the room's template in the room view. */
  function renderShortlistNote() {
    let tpl;
    if (host) tpl = (lastStatus && lastStatus.template) || host.template;
    else {
      const r = $("create-form").querySelector('input[name="template"]:checked');
      tpl = r ? r.value : "";
    }
    show($("shortlist-note"), tpl === "shortlist");
  }

  function renderStatus() {
    renderShortlistNote();
    if (!host) return;
    const key = lastStatusKey || "st_loading";
    setStatusLine($("room-status"), key, statusKind(key));
    renderStage();
    show($("reload-row"), key === "st_unreachable");
    if (lastStatus) renderStatusPanel("host", lastStatus);
    renderNames();
    renderRounds();
    renderMode();
    show($("new-room-top-row"), !!lastStatus && lastStatus.state === "closed");
    show($("new-room-bottom"), !(lastStatus && lastStatus.state === "closed")); // one "Create another room" button at a time
    renderLayout();
    renderLock();
    const btn = $("start-btn");
    const canStart = core.canStart(lastStatus) && key !== "st_unreachable";
    btn.disabled = !canStart || btn.dataset.busy === "1";
    const hint = core.startHintKey(lastStatus);
    setText($("start-hint"), hint ? CBR.t(hint) : "");
    show($("start-btn").parentElement, !lastStatus || lastStatus.state === "open");
  }

  /** v6: the stage in words: people join, interview, result. The current stage carries aria-current. */
  function renderStage() {
    const st = lastStatus && lastStatus.state;
    const cur = st === "running" ? 1 : st === "closing" || st === "closed" ? 2 : st === "open" ? 0 : -1;
    const items = $("stage-track").querySelectorAll("li");
    items.forEach((li, i) => {
      li.classList.toggle("is-done", cur > i);
      if (i === cur) li.setAttribute("aria-current", "step");
      else li.removeAttribute("aria-current");
    });
  }

  /**
   * v6: the host page follows the room. Open: the invite card (code, link, QR) leads. Running: nobody can join, so the
   * invite card shrinks to one line with the code and the status block comes first. Result or closed: the result comes
   * first and "take part yourself" is hidden. Nodes are moved, not rebuilt, so ids, listeners and tab order stay right.
   */
  let layoutPhase = null;
  function renderLayout() {
    const st = lastStatus && lastStatus.state;
    const phase = st === "running" ? "running" : st === "closing" || st === "closed" ? "result" : "open";
    const compact = phase !== "open";
    $("invite-card").classList.toggle("is-compact", compact);
    show($("join-qr-figure"), !compact);
    show($("join-box"), !compact);
    show($("explain-code"), !compact);
    show($("self-panel"), phase !== "result");
    $("room-grid").classList.toggle("is-single", phase === "result");
    if (phase === layoutPhase) return;
    layoutPhase = phase;
    const view = $("room-view");
    const foot = view.querySelector(".room-foot");
    const order = phase === "open"
      ? ["invite-card", "room-grid", "result-panel"]
      : phase === "running"
      ? ["room-grid", "invite-card", "result-panel"]
      : ["result-panel", "room-grid", "invite-card"];
    for (const id of order) view.insertBefore($(id), foot);
  }

  function clearPending() {
    if (pendingRemove) clearTimeout(pendingRemove.timer);
    pendingRemove = null;
  }

  function canManage() {
    const st = lastStatus && lastStatus.state;
    return !!seatInfo && (st === "open" || st === "running");
  }

  function renderNames() {
    const list = $("host-names");
    clear(list);
    const hint = $("host-names-hint");
    if (!seatInfo) {
      // seat status failed or the room is over: the count above is all there is
      show(hint, false);
      return;
    }
    const seats = seatInfo.seats.filter((x) => x && typeof x.seat_id === "string" && typeof x.display_name === "string");
    if (seats.length === 0) {
      const li = doc().createElement("li");
      li.className = "muted";
      li.textContent = CBR.t("nobody_yet");
      list.appendChild(li);
    }
    for (const seat of seats) {
      const li = doc().createElement("li");
      const name = doc().createElement("span");
      name.textContent = seat.display_name;
      li.appendChild(name);
      if (seat.is_host !== true && canManage()) {
        const b = doc().createElement("button");
        b.type = "button";
        b.className = "btn-small btn-remove";
        const confirming = !!pendingRemove && pendingRemove.seat_id === seat.seat_id;
        b.textContent = CBR.t(confirming ? "remove_confirm" : "remove_btn");
        b.setAttribute("aria-label", CBR.t(confirming ? "remove_confirm" : "remove_btn") + ": " + seat.display_name);
        b.addEventListener("click", () => onRemoveClick(seat.seat_id, seat.display_name));
        li.appendChild(b);
      }
      list.appendChild(li);
    }
    setText(hint, CBR.t("names_host_hint"));
    show(hint, true);
  }

  function doc() {
    return root.document;
  }

  /** v5: per-round progress from the host's own seat status: counts of seats only, never content. */
  function renderRounds() {
    const list = $("host-rounds");
    clear(list);
    const rounds = seatInfo && Array.isArray(seatInfo.rounds) ? seatInfo.rounds : null;
    const visible = !!rounds && !!lastStatus && lastStatus.state === "running";
    show($("host-rounds-dt"), visible);
    show($("host-rounds-dd"), visible);
    if (!visible) return;
    if (rounds.length === 0) {
      const li = doc().createElement("li");
      li.className = "muted";
      li.textContent = CBR.t("rounds_none");
      list.appendChild(li);
      return;
    }
    for (const r of rounds) {
      if (!r || !Number.isFinite(r.seats_asked) || !Number.isFinite(r.seats_answered)) continue;
      const lab = core.roundLabel(r.round);
      const li = doc().createElement("li");
      li.textContent = CBR.t("round_line", { round: CBR.t(lab.key, lab.vars), answered: String(r.seats_answered), asked: String(r.seats_asked) });
      list.appendChild(li);
    }
  }

  /** v5: one line under the status with the room's mode, as chosen on the form. */
  function renderMode() {
    const m = $("room-mode");
    if (!host || !host.stance) {
      show(m, false);
      return;
    }
    const keys = host.stance === "advocate"
      ? (host.auto_act ? "mode_line_advocate_auto" : "mode_line_advocate")
      : (host.auto_act ? "mode_line_honest_auto" : "mode_line_honest");
    setText(m, CBR.t(keys));
    show(m, true);
  }

  function showManage(key, kind) {
    const m = $("manage-msg");
    setStatusLine(m, key, kind);
    show(m, true);
  }

  async function onRemoveClick(seatId) {
    if (manageBusy) return;
    if (!pendingRemove || pendingRemove.seat_id !== seatId) {
      clearPending();
      pendingRemove = { seat_id: seatId, timer: setTimeout(() => { pendingRemove = null; renderNames(); }, 5000) };
      renderNames();
      return;
    }
    clearPending();
    manageBusy = true;
    renderNames();
    const res = await CBR.api.removeSeat(host.code, host.seat, seatId);
    manageBusy = false;
    if (res.ok) {
      showManage("remove_done", "ok");
      CBR.ui.announce(CBR.t("remove_done"));
    } else showManage(core.errorKey(res), "error");
    poller.now();
  }

  function renderLock() {
    const open = !!lastStatus && lastStatus.state === "open";
    const row = $("lock-row");
    show(row, open);
    if (!open) return;
    const locked = lastStatus.locked === true;
    const btn = $("lock-btn");
    btn.textContent = CBR.t(locked ? "unlock_btn" : "lock_btn");
    btn.disabled = manageBusy;
    setText($("lock-state"), CBR.t(locked ? "lock_state_locked" : "lock_state_open"));
  }

  async function onLock() {
    if (!lastStatus || manageBusy) return;
    const want = lastStatus.locked !== true;
    manageBusy = true;
    renderLock();
    const res = await CBR.api.lockRoom(host.code, host.seat, want);
    manageBusy = false;
    if (res.ok && res.data && typeof res.data.locked === "boolean") {
      lastStatus.locked = res.data.locked;
      show($("manage-msg"), false);
      CBR.ui.announce(CBR.t(res.data.locked ? "lock_state_locked" : "lock_state_open"));
    } else showManage(res.ok ? "e_unexpected" : core.errorKey(res), "error");
    renderLock();
    poller.now();
  }

  function setResultText(node, text) {
    // v6: drawn as a document (paragraphs, lists, next steps, build brief); every piece is a text node.
    renderDoc(node, text);
  }

  function renderResult() {
    const st = lastStatus && lastStatus.state;
    const visible = st === "running" || st === "closing" || st === "closed";
    show($("result-panel"), visible);
    if (!visible) return;
    const has = !!result;
    show($("result-waiting"), !has && st !== "closed");
    show($("result-for-you-box"), has && !!result.for_you);
    show($("result-shared-box"), has && !!result.shared);
    show($("result-contact-box"), has && !!result.contact);
    if (has) {
      setResultText($("result-for-you"), result.for_you);
      setResultText($("result-shared"), result.shared);
      setResultText($("result-contact"), result.contact);
    }
    show($("result-none"), !has && st === "closed" && resultFinal && !resultExpired);
    show($("result-expired"), !has && resultExpired);
  }

  async function onStart() {
    const btn = $("start-btn");
    btn.dataset.busy = "1";
    btn.disabled = true;
    btn.textContent = CBR.t("starting");
    const res = await CBR.api.startRoom(host.code, host.seat);
    btn.dataset.busy = "0";
    btn.textContent = CBR.t("btn_start");
    const msg = $("start-msg");
    if (res.ok) {
      setStatusLine(msg, "start_done", "ok");
      show(msg, true);
      CBR.ui.announce(CBR.t("start_done"));
    } else {
      setStatusLine(msg, core.errorKey(res), "error");
      show(msg, true);
    }
    poller.now();
  }

  function leaveRoom() {
    if (poller) poller.stop();
    forgetHost();
    host = null;
    lastStatus = null;
    seatInfo = null;
    clearPending();
    show($("manage-msg"), false);
    clear($("join-qr"));
    layoutPhase = null;
    show($("room-view"), false);
    show($("new-room-top-row"), false);
    show($("create-view"), true);
    show($("start-msg"), false);
    renderShortlistNote();
    $("f-title").focus();
  }

  function rerender() {
    renderCreateError();
    if (host) {
      renderSelf();
      renderRoomStatic();
      renderStatus();
      renderResult();
      const mm = $("manage-msg");
      if (!mm.hidden && mm.dataset.key) setStatusLine(mm, mm.dataset.key, mm.className.includes("error") ? "error" : "ok");
      const m = $("start-msg");
      if (!m.hidden && m.dataset.key) setStatusLine(m, m.dataset.key, m.className.includes("error") ? "error" : "ok");
    }
    showFieldErrors(fieldErrors); // re-translate visible field errors
  }

  // The host takes part through their own Claude (owner's feedback of 14.12: copying the token from the console was
  // too hard). The token is hidden by default: the host page is often on a projector, and the token opens the seat.
  function selfSentence() {
    return CBR.t("self_sentence").replace("{code}", core.formatCode(host.code)).replace("{seat}", host.seat);
  }

  function renderSelf() {
    const shown = !$("self-token").hidden;
    const btn = $("show-token");
    btn.dataset.i18n = shown ? "self_hide_btn" : "self_show_btn";
    btn.textContent = CBR.t(btn.dataset.i18n);
    btn.setAttribute("aria-expanded", shown ? "true" : "false");
    setText($("self-token"), shown && host ? host.seat : "");
  }

  async function onCopySelf() {
    if (!host) return;
    const btn = $("copy-self");
    const ok = await CBR.ui.copyText(selfSentence());
    const label = CBR.t(ok ? "copied" : "copy_failed");
    btn.textContent = ok ? "\u2713 " + label : label;
    CBR.ui.announce(label);
    setTimeout(() => (btn.textContent = CBR.t("self_copy_btn")), 2200);
  }

  function onShowToken() {
    const t = $("self-token");
    t.hidden = !t.hidden;
    renderSelf();
  }

  function init() {
    initLang(rerender);
    $("create-form").addEventListener("submit", onCreate);
    $("create-form").addEventListener("change", renderShortlistNote);
    $("start-btn").addEventListener("click", onStart);
    $("lock-btn").addEventListener("click", onLock);
    $("new-room").addEventListener("click", leaveRoom);
    $("new-room-top").addEventListener("click", leaveRoom);
    wireCopy($("copy-join"), () => joinLink(), "copy_link");
    wireCopy($("copy-code"), () => (host ? core.formatCode(host.code) : ""), "copy_code");
    wireCopy($("copy-result-for-you"), () => (result ? result.for_you : ""), "copy_text");
    wireCopy($("copy-result-shared"), () => (result ? result.shared : ""), "copy_text");
    wireCopy($("copy-result-contact"), () => (result ? result.contact : ""), "copy_text");
    $("reload-btn").addEventListener("click", () => root.location.reload());
    $("copy-self").addEventListener("click", onCopySelf);
    $("show-token").addEventListener("click", onShowToken);
    host = loadHost();
    if (host) enterRoom();
    else renderShortlistNote();
  }

  init();
})(globalThis);
