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
    render();
    const live = view && view.view_expired !== true && view.state !== "closed";
    if (live || res.network) timer = setTimeout(load, REFRESH_MS);
  }

  function itemNode(it) {
    const box = doc().createElement("div");
    box.className = "qa";
    const q = doc().createElement("p");
    q.className = "qa-q";
    q.textContent = typeof it.question === "string" ? it.question : "";
    box.appendChild(q);
    const a = doc().createElement("p");
    a.className = "qa-a";
    if (it.open === true) {
      a.className = "qa-a muted";
      a.textContent = CBR.t("my_open");
    } else if (it.unknown === true && !it.answer) {
      a.className = "qa-a muted";
      a.textContent = CBR.t("my_unknown");
    } else a.textContent = typeof it.answer === "string" ? it.answer : "";
    box.appendChild(a);
    if (it.open !== true && typeof it.confidence_label === "string" && /^[A-Z]{1,10}$/.test(it.confidence_label)) {
      const m = doc().createElement("p");
      m.className = "qa-meta hint";
      m.textContent = CBR.t("my_label", { label: it.confidence_label });
      box.appendChild(m);
    }
    return box;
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
    const box = $("my-rounds");
    clear(box);
    if (!has) return;
    const rounds = Array.isArray(view.rounds) ? view.rounds : [];
    if (rounds.length === 0) {
      const p = doc().createElement("p");
      p.className = "hint";
      p.textContent = CBR.t("my_none");
      box.appendChild(p);
      return;
    }
    for (const r of rounds) {
      if (!r || !Array.isArray(r.items)) continue;
      const lab = core.roundLabel(r.round);
      const h = doc().createElement("h2");
      h.textContent = CBR.t(lab.key, lab.vars);
      box.appendChild(h);
      for (const it of r.items) if (it && typeof it === "object") box.appendChild(itemNode(it));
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
