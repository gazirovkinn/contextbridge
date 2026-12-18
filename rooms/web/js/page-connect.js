// connect.html: install link (button + QR), connector URL, Claude Code command, QR of this page.
(function (root) {
  "use strict";
  const CBR = root.CBR;
  const { $, setText, drawQr, clear, wireCopy, initLang } = CBR.ui;
  const core = CBR.core;
  const cfg = CBR.config;

  function pageUrl() {
    const loc = root.location;
    if (loc.protocol !== "http:" && loc.protocol !== "https:") return null;
    return loc.origin + loc.pathname; // no query or fragment in the QR
  }

  function render() {
    const mcp = core.mcpUrl(cfg.BASE);
    const link = core.installLink(cfg.CONNECTOR_NAME, mcp);
    $("install-btn").href = link;
    setText($("mcp-url"), mcp);
    setText($("cc-cmd"), core.claudeCodeCommand(cfg.BASE));
    drawQr($("install-qr"), link, CBR.t("c_qr_install"));
    const page = pageUrl();
    if (page) {
      drawQr($("page-qr"), page, CBR.t("c_qr_page"));
      setText($("page-qr-cap"), CBR.t("c_qr_page"));
    } else {
      clear($("page-qr"));
      setText($("page-qr-cap"), CBR.t("c_qr_page_none"));
    }
  }

  initLang(render);
  render();
  wireCopy($("copy-mcp"), () => core.mcpUrl(cfg.BASE));
  wireCopy($("copy-cc"), () => core.claudeCodeCommand(cfg.BASE));
  wireCopy($("copy-create"), () => CBR.t("c_create_sentence"));
})(globalThis);
