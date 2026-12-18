// join.html?code=…: three steps for a guest plus the live room status.
// The code from the URL is validated against the code alphabet before any use.
(function (root) {
  "use strict";
  const CBR = root.CBR;
  const { $, setText, show, drawQr, wireCopy, makePoller, initLang, renderStatusPanel, setStatusLine, statusKind } = CBR.ui;
  const core = CBR.core;
  const cfg = CBR.config;

  let code = null;
  let lastStatus = null;
  let statusKey = "st_loading";
  let poller = null;
  let guestName = "";

  function codeFromUrl() {
    try {
      const raw = new URLSearchParams(root.location.search).get("code");
      return raw ? core.normalizeCode(raw) : null;
    } catch {
      return null;
    }
  }

  function connectorUrl() {
    return core.mcpUrl(cfg.BASE);
  }

  function renderSteps() {
    setText($("join-h"), CBR.t("join_heading", { code: core.formatCode(code) }));
    root.document.title = core.formatCode(code) + " · " + CBR.t("app_name");
    const link = core.installLink(cfg.CONNECTOR_NAME, connectorUrl());
    $("install-btn").href = link;
    drawQr($("install-qr"), link, CBR.t("step1_button"));
    setText($("mcp-url"), connectorUrl());
    setText($("sentence"), sentence());
    setText($("cb-cmd"), core.cbJoinCommand(code, guestName, cfg.BASE));
  }

  function sentence() {
    return core.joinSentence(CBR.lang, code, guestName, cfg.CONNECTOR_NAME);
  }

  function onName() {
    const raw = $("guest-name").value;
    const err = $("guest-name-err");
    if (!raw.trim()) {
      guestName = "";
      show(err, false);
      $("guest-name").removeAttribute("aria-invalid");
    } else {
      const v = core.validateName(raw);
      if (v.error) {
        guestName = "";
        setText(err, CBR.t(v.error, { max: v.max }));
        show(err, true);
        $("guest-name").setAttribute("aria-invalid", "true");
      } else {
        guestName = v.value;
        show(err, false);
        $("guest-name").removeAttribute("aria-invalid");
      }
    }
    setText($("sentence"), sentence());
    setText($("cb-cmd"), core.cbJoinCommand(code, guestName, cfg.BASE));
  }

  function renderStatus() {
    setStatusLine($("join-status"), statusKey, statusKind(statusKey));
    if (lastStatus) {
      show($("shortlist-note"), lastStatus.template === "shortlist");
      renderStatusPanel("guest", lastStatus);
      if (typeof lastStatus.title === "string") setText($("join-room-title"), lastStatus.title);
    }
  }

  async function pollOnce() {
    const res = await CBR.api.roomStatus(code);
    if (res.network) {
      statusKey = "st_unreachable";
      renderStatus();
      throw new Error("unreachable");
    }
    if (!res.ok) {
      statusKey = core.errorKey(res);
      renderStatus();
      if (res.status === 404) return "stop";
      throw new Error("status " + res.status);
    }
    lastStatus = res.data || {};
    const d = core.describeStatus(lastStatus, Date.now());
    statusKey = d.key === "st_result_ready" ? "st_result_ready_guest" : d.key === "st_closed" ? "st_closed_guest" : d.key;
    renderStatus();
    return lastStatus.state === "closed" ? "stop" : undefined;
  }

  function showCodeForm() {
    show($("code-view"), true);
    show($("join-view"), false);
    $("code-form").addEventListener("submit", (ev) => {
      ev.preventDefault();
      const c = core.normalizeCode($("code-input").value);
      if (!c) {
        setStatusLine($("code-msg"), "st_bad_code", "error");
        $("code-input").setAttribute("aria-invalid", "true");
        $("code-input").focus();
        return;
      }
      // relative link, so it works from file://, /web/ and any static host
      root.location.href = "join.html?code=" + encodeURIComponent(c);
    });
  }

  function rerender() {
    if (code) {
      renderSteps();
      onName();
      renderStatus();
    }
  }

  function init() {
    initLang(rerender);
    code = codeFromUrl();
    if (!code) {
      showCodeForm();
      return;
    }
    show($("join-view"), true);
    renderSteps();
    renderStatus();
    $("guest-name").addEventListener("input", onName);
    wireCopy($("copy-mcp"), connectorUrl);
    wireCopy($("copy-sentence"), sentence);
    wireCopy($("copy-cmd"), () => core.cbJoinCommand(code, guestName, cfg.BASE));
    poller = makePoller(pollOnce);
    poller.start();
  }

  init();
})(globalThis);
