// DOM helpers shared by the three pages. Text only ever goes in through textContent / text nodes.
(function (root) {
  "use strict";
  const CBR = (root.CBR = root.CBR || {});
  const doc = root.document;
  const SVG_NS = "http://www.w3.org/2000/svg";

  const $ = (id) => doc.getElementById(id);

  function setText(node, text) {
    if (node) node.textContent = text == null ? "" : String(text);
  }

  function show(node, visible) {
    if (node) node.hidden = !visible;
  }

  function clear(node) {
    while (node && node.firstChild) node.removeChild(node.firstChild);
  }

  /** Draws a QR code of `text` as an inline SVG into `container`; on failure shows a plain message. */
  function drawQr(container, text, label) {
    clear(container);
    try {
      const q = CBR.qr.encode(text);
      const quiet = 4;
      const dim = q.size + quiet * 2;
      const svg = doc.createElementNS(SVG_NS, "svg");
      svg.setAttribute("viewBox", `0 0 ${dim} ${dim}`);
      svg.setAttribute("role", "img");
      svg.setAttribute("aria-label", label || "QR code");
      svg.setAttribute("shape-rendering", "crispEdges");
      svg.setAttribute("class", "qr-svg");
      const bg = doc.createElementNS(SVG_NS, "rect");
      bg.setAttribute("width", String(dim));
      bg.setAttribute("height", String(dim));
      bg.setAttribute("fill", "#fff");
      svg.appendChild(bg);
      let d = "";
      for (let y = 0; y < q.size; y++) {
        for (let x = 0; x < q.size; x++) if (q.modules[y][x]) d += `M${x + quiet} ${y + quiet}h1v1h-1z`;
      }
      const path = doc.createElementNS(SVG_NS, "path");
      path.setAttribute("d", d);
      path.setAttribute("fill", "#000");
      svg.appendChild(path);
      container.appendChild(svg);
      return true;
    } catch {
      const p = doc.createElement("p");
      p.className = "qr-fallback";
      p.textContent = CBR.t("qr_unavailable");
      container.appendChild(p);
      return false;
    }
  }

  async function copyText(text) {
    try {
      if (root.navigator && root.navigator.clipboard && root.isSecureContext) {
        await root.navigator.clipboard.writeText(text);
        return true;
      }
    } catch { /* fall through */ }
    try {
      const ta = doc.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      doc.body.appendChild(ta);
      ta.select();
      const ok = doc.execCommand("copy");
      doc.body.removeChild(ta);
      return ok;
    } catch {
      return false;
    }
  }

  /**
   * Wires a copy button: getText() supplies the text; the button confirms and a live region announces.
   * labelKey (default "copy") is the button's own label, put back after the confirmation.
   */
  function wireCopy(button, getText, labelKey) {
    let timer = null;
    button.addEventListener("click", async () => {
      const ok = await copyText(getText());
      const label = ok ? CBR.t("copied") : CBR.t("copy_failed");
      button.textContent = ok ? "✓ " + label : label;
      button.classList.toggle("is-copied", ok);
      announce(label);
      clearTimeout(timer);
      timer = setTimeout(() => {
        button.textContent = CBR.t(labelKey || "copy");
        button.classList.remove("is-copied");
      }, 2200);
    });
  }

  function el(tag, cls, text) {
    const n = doc.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  /** v6: draws a result text as a readable document (paragraphs, headings, lists, next steps, build brief). Text only. */
  function renderDoc(node, text) {
    clear(node);
    for (const b of CBR.core.parseResultText(text)) {
      if (b.type === "p") node.appendChild(el("p", null, b.text));
      else if (b.type === "h") node.appendChild(el("h4", null, b.text));
      else if (b.type === "list") {
        const ul = el("ul");
        for (const it of b.items) ul.appendChild(el("li", null, it));
        node.appendChild(ul);
      } else if (b.type === "steps") {
        const box = el("section", "doc-steps");
        box.appendChild(el("h4", null, b.head.replace(/:$/, "")));
        const ul = el("ul");
        for (const it of b.items) ul.appendChild(el("li", null, it));
        box.appendChild(ul);
        if (b.tail) box.appendChild(el("p", null, b.tail));
        node.appendChild(box);
      } else if (b.type === "brief") {
        const box = el("section", "doc-brief");
        const head = el("div", "doc-brief-head");
        head.appendChild(el("h4", null, CBR.t("result_brief")));
        const btn = el("button", "btn-small", CBR.t("copy_brief"));
        btn.type = "button";
        wireCopy(btn, () => b.raw, "copy_brief");
        head.appendChild(btn);
        box.appendChild(head);
        box.appendChild(el("pre", null, b.body));
        node.appendChild(box);
      }
    }
  }

  function announce(text) {
    const live = $("live");
    if (!live) return;
    live.textContent = "";
    setTimeout(() => (live.textContent = text), 30);
  }

  /** Gentle poller: fn() returns "stop" to stop; failures (thrown) back off; faster when the tab is visible. */
  function makePoller(fn) {
    let timer = null;
    let stopped = false;
    let running = false;
    let failures = 0;
    function schedule() {
      clearTimeout(timer);
      if (!stopped) timer = setTimeout(tick, CBR.core.pollDelay(doc.hidden, failures));
    }
    async function tick() {
      if (stopped || running) return;
      running = true;
      try {
        const r = await fn();
        failures = 0;
        if (r === "stop") stopped = true;
      } catch {
        failures++;
      } finally {
        running = false;
      }
      schedule();
    }
    doc.addEventListener("visibilitychange", () => {
      if (!doc.hidden && !stopped && !running) {
        clearTimeout(timer);
        tick();
      }
    });
    return {
      start() {
        stopped = false;
        tick();
      },
      stop() {
        stopped = true;
        clearTimeout(timer);
      },
      now() {
        if (!stopped && !running) {
          clearTimeout(timer);
          tick();
        }
      },
    };
  }

  /** Language toggle button + re-render hook. */
  function initLang(onChange) {
    CBR.applyI18n(doc);
    const btn = $("lang-toggle");
    if (btn) {
      btn.addEventListener("click", () => {
        CBR.lang = CBR.lang === "ru" ? "en" : "ru";
        CBR.setLang(CBR.lang);
        CBR.applyI18n(doc);
        if (onChange) onChange();
      });
    }
  }

  /** Fills a status panel (shared by index and join): people count, mediator, progress, closes-at. Names are drawn by the host page only. */
  function renderStatusPanel(prefix, st) {
    const count = Number.isFinite(st.participants) ? st.participants : 0;
    setText($(prefix + "-count"), String(count)); // v6: the row label ("In the room") already names it
    const med = $(prefix + "-mediator");
    setText(med, st.mediator_ready ? CBR.t("mediator_on") : CBR.t("mediator_off"));
    if (med) med.className = st.mediator_ready ? "pill pill-ok" : "pill pill-warn";
    const pct = CBR.core.progressPercent(st);
    const bar = $(prefix + "-progress");
    if (bar) {
      bar.value = pct;
      bar.setAttribute("aria-valuetext", pct + "%");
    }
    setText($(prefix + "-progress-text"), pct + "%");
    const closes = $(prefix + "-closes");
    const exp = typeof st.expires_at === "string" ? new Date(st.expires_at) : null;
    if (closes && exp && !isNaN(exp.getTime()) && st.state !== "closed") {
      setText(closes, CBR.t("label_closes") + " " + exp.toLocaleTimeString(CBR.lang === "ru" ? "ru-RU" : "en-GB", { hour: "2-digit", minute: "2-digit" }));
      show(closes, true);
    } else show(closes, false);
  }

  /** Shows a message key in a status line; kind = ok | warn | error | info. */
  function setStatusLine(node, key, kind, vars) {
    if (!node) return;
    node.textContent = CBR.t(key, vars);
    node.className = "status-line status-" + (kind || "info");
    node.dataset.key = key;
  }

  function statusKind(key) {
    if (key === "st_closed_failed" || key === "st_closed_no_participants" || key === "st_closed_restarted") return "warn";
    if (key === "st_open" || key === "st_result_ready" || key === "st_result_ready_guest" || key === "start_done") return "ok";
    if (key === "st_running" || key === "st_loading" || key === "st_closed" || key === "st_closed_guest") return "info";
    return key === "st_waiting_mediator" || key === "st_full" || key === "st_locked" ? "warn" : "error";
  }

  CBR.ui = { $, setText, show, clear, drawQr, copyText, wireCopy, renderDoc, announce, makePoller, initLang, renderStatusPanel, setStatusLine, statusKind };
})(globalThis);
