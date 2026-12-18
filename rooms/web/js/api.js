// REST client for the seat-side API (DESIGN.md section 4). The only network target is CBR.config.BASE.
// Results: { ok: true, status, data } | { ok: false, status, data } | { ok: false, network: true }.
// The `next` field of responses is meant for agents and is never shown on the pages.
(function (root) {
  "use strict";
  const CBR = (root.CBR = root.CBR || {});

  async function call(method, path, opts) {
    const o = opts || {};
    const headers = { accept: "application/json" };
    if (o.body !== undefined) headers["content-type"] = "application/json";
    if (o.token) headers.authorization = "Bearer " + o.token;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), o.timeoutMs || 10000);
    let res;
    try {
      res = await fetch(CBR.config.BASE.replace(/\/+$/, "") + path, {
        method,
        headers,
        body: o.body !== undefined ? JSON.stringify(o.body) : undefined,
        signal: ctrl.signal,
        cache: "no-store",
        credentials: "omit",
        referrerPolicy: "no-referrer",
      });
    } catch {
      clearTimeout(timer);
      return { ok: false, network: true };
    }
    let data = null;
    try {
      data = await res.json();
    } catch {
      data = null;
    } finally {
      clearTimeout(timer);
    }
    if (data === null && !res.ok && res.status >= 500) return { ok: false, network: true, status: res.status };
    return { ok: res.ok, status: res.status, data };
  }

  const enc = (code) => encodeURIComponent(code);

  CBR.api = {
    createRoom: (body) => call("POST", "/rooms", { body }),
    roomStatus: (code) => call("GET", "/rooms/" + enc(code)),
    startRoom: (code, token) => call("POST", "/rooms/" + enc(code) + "/start", { token, body: {} }),
    seatResult: (token) => call("GET", "/seat/result", { token }),
    seatStatus: (token) => call("GET", "/seat/status", { token }),
    lockRoom: (code, token, locked) => call("POST", "/rooms/" + enc(code) + "/lock", { token, body: { locked: locked === true } }),
    removeSeat: (code, token, seatId) => call("POST", "/rooms/" + enc(code) + "/remove", { token, body: { seat_id: seatId } }),
    // v5: a seat's own view; the token is the read-only view token from the my.html fragment
    myView: (code, viewToken) => call("GET", "/rooms/" + enc(code) + "/view", { token: viewToken }),
  };
})(globalThis);
