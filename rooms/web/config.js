// ContextBridge Rooms web: configuration (DESIGN.md section 9).
// BASE = the deployed function URL; when this page is served from 127.0.0.1 or localhost
// (the dev server serves web/ under /web/ and the API at its root), the page's own origin.
// There is deliberately no way to set BASE from the URL.
(function (root) {
  "use strict";
  const CBR = (root.CBR = root.CBR || {});
  const DEPLOYED_BASE = "https://lkwfhwelctdsbresdpby.supabase.co/functions/v1/rooms";
  const CONNECTOR_NAME = "ContextBridge Rooms";
  const LOCAL_HOSTS = ["127.0.0.1", "localhost", "[::1]"];

  function isLocalHttp(loc) {
    return !!loc && (loc.protocol === "http:" || loc.protocol === "https:") && LOCAL_HOSTS.includes(loc.hostname);
  }

  function resolveBase(loc) {
    return isLocalHttp(loc) ? loc.origin : DEPLOYED_BASE;
  }

  CBR.config = {
    DEPLOYED_BASE,
    CONNECTOR_NAME,
    isLocalHttp,
    resolveBase,
    BASE: resolveBase(root.location),
  };
})(globalThis);
