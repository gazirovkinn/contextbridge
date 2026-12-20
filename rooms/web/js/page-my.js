// my.html (v5): a seat's own view of the room: the mediator's questions to this seat and its agent's answers.
// The link is my.html#code=XXXXXXXX&v=<view token>. The view token is read-only (it cannot answer, leave or read the
// result); it is read from the fragment, which browsers never send to a server, and goes only into the Authorization
// header of GET /rooms/{code}/view. Nothing of other seats is ever returned.
(function (root) {
  "use strict";
  const CBR = root.CBR;
  const { $, setText, show, clear, initLang, setStatusLine, statusKind } = CBR.ui;
  const core = CBR.core;
  const REFRESH_MS = 10000;

  let link = null; // { code, v }
  let view = null; // last GET /rooms/{code}/view body
  let statusKey = "st_loading";
  let timer = null;
  let checkedAt = null; // time of the last answer from the server, shown in the live line

  function doc() {
    return root.document;
  }

  async function load() {
    clearTimeout(timer);
    if (!link) return;
    const res = await CBR.api.myView(link.code, link.v);
    if (res.network) statusKey = "st_unreachable";
    else if (res.status === 401) {
      statusKey = "my_unauthorized";
      view = null;
    } else if (!res.ok || !res.data || typeof res.data.state !== "string") statusKey = core.errorKey(res);
    else {
      view = res.data;
      statusKey = view.view_expired === true ? "my_expired" : core.describeStatus({ ...view, mediator_ready: true }, Date.now()).key;
    }
    if (!res.network) checkedAt = new Date();
    render();
    const live = view && view.view_expired !== true && view.state !== "closed";
    if (live || res.network) timer = setTimeout(load, REFRESH_MS);
  }

  /** v6: one question and its answer, side by side on wide screens: "the mediator asked" and "your agent answered". */
  function itemNode(it) {
    const li = doc().createElement("li");
    li.className = "qa";
    const qs = doc().createElement("div");
    qs.className = "qa-side qa-side-q";
    const qw = doc().createElement("span");
    qw.className = "qa-who";
    qw.textContent = CBR.t("my_asked");
    qs.appendChild(qw);
    const q = doc().createElement("p");
    q.className = "qa-q";
    q.textContent = typeof it.question === "string" ? it.question : "";
    qs.appendChild(q);
    li.appendChild(qs);
    const as = doc().createElement("div");
    as.className = "qa-side qa-side-a";
    const aw = doc().createElement("span");
    aw.className = "qa-who";
    aw.textContent = CBR.t("my_answered");
    as.appendChild(aw);
    const a = doc().createElement("p");
    a.className = "qa-a";
    if (it.open === true) {
      a.className = "qa-a muted";
      as.className = "qa-side qa-side-a is-open";
      a.textContent = CBR.t("my_open");
    } else if (it.unknown === true && !it.answer) {
      a.className = "qa-a muted";
      as.className = "qa-side qa-side-a is-unknown";
      a.textContent = CBR.t("my_unknown_short");
    } else a.textContent = typeof it.answer === "string" ? it.answer : "";
    as.appendChild(a);
    if (it.open !== true && typeof it.confidence_label === "string" && /^[A-Z]{1,10}$/.test(it.confidence_label)) {
      const m = doc().createElement("p");
      m.className = "qa-meta hint";
      m.textContent = CBR.t("my_label", { label: it.confidence_label });
      as.appendChild(m);
    }
    li.appendChild(as);
    return li;
  }

  /** v6: whether the page still updates by itself, and when it last heard from the server. */
  function renderLive() {
    const node = $("my-live");
    if (!link || !checkedAt) {
      setText(node, "");
      return;
    }
    const time = checkedAt.toLocaleTimeString(CBR.lang === "ru" ? "ru-RU" : "en-GB", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
    const live = !!view && view.view_expired !== true && view.state !== "closed";
    setText(node, CBR.t(live ? "my_live" : "my_live_stopped", { time }));
  }

  function render() {
    const st = $("my-status");
    setStatusLine(st, statusKey, statusKey.startsWith("my_") ? "warn" : statusKind(statusKey));
    const has = !!view && view.view_expired !== true;
    show($("my-facts"), !!view);
    show($("my-room-title"), !!view && !!view.title);
    if (view) {
      setText($("my-room-title"), typeof view.title === "string" ? view.title : "");
      setText($("my-seat"), typeof view.your_name === "string" ? view.your_name : "");
      setText($("my-code"), core.formatCode(link.code));
      const keys = view.stance === "advocate"
        ? (view.auto_act === true ? "mode_line_advocate_auto" : "mode_line_advocate")
        : (view.auto_act === true ? "mode_line_honest_auto" : "mode_line_honest");
      setText($("my-mode"), CBR.t(keys));
    }
    show($("my-mode"), !!view);
    const res = $("my-result");
    if (has && view.result_ready === true) {
      setStatusLine(res, "my_result_ready", "ok");
      show(res, true);
    } else if (has && view.closed_without_result === true) {
      setStatusLine(res, "my_closed_no_result", "info");
      show(res, true);
    } else if (has && view.state !== "open") {
      setStatusLine(res, "my_result_wait", "info");
      show(res, true);
    } else show(res, false);
    renderLive();
    const box = $("my-rounds");
    clear(box);
    if (!has) return;
    const rounds = Array.isArray(view.rounds) ? view.rounds : [];
    if (rounds.length === 0) {
      const p = doc().createElement("p");
      p.className = "hint empty";
      p.textContent = CBR.t("my_none");
      box.appendChild(p);
      return;
    }
    for (const r of rounds) {
      if (!r || !Array.isArray(r.items)) continue;
      const lab = core.roundLabel(r.round);
      const sec = doc().createElement("section");
      sec.className = "round";
      const h = doc().createElement("h2");
      h.textContent = CBR.t(lab.key, lab.vars);
      sec.appendChild(h);
      const ol = doc().createElement("ol");
      ol.className = "qa-list";
      for (const it of r.items) if (it && typeof it === "object") ol.appendChild(itemNode(it));
      sec.appendChild(ol);
      box.appendChild(sec);
    }
  }

  function init() {
    initLang(render);
    $("my-refresh").addEventListener("click", load);
    link = core.parseViewFragment(root.location.hash);
    if (!link) {
      statusKey = "my_bad_link";
      render();
      return;
    }
    load();
  }

  init();
})(globalThis);
