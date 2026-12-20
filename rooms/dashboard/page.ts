// v11 dashboard page: one self-contained HTML document (no external assets; styles.css is the site's own, served
// locally). All participant text is inserted with textContent, never as HTML.
export const PAGE = String.raw`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Room dashboard (testing)</title>
<link rel="stylesheet" href="/styles.css">
<style>
  body { margin: 0; background: var(--bg); color: var(--ink); font-family: var(--font); }
  .banner { background: var(--warn-bg); color: var(--warn); border-bottom: 1px solid var(--line-strong); padding: var(--s3) var(--s5); font-size: var(--t-sm); }
  .wrap { display: grid; grid-template-columns: 260px 1fr; min-height: calc(100vh - 44px); }
  nav { border-right: 1px solid var(--line); background: var(--surface); padding: var(--s4); overflow: auto; }
  nav h2 { font-size: var(--t-md); margin: 0 0 var(--s3); }
  nav button { display: block; width: 100%; text-align: left; border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius-sm);
    padding: var(--s2) var(--s3); margin-bottom: var(--s2); cursor: pointer; font: inherit; color: inherit; }
  nav button.on { border-color: var(--accent); background: var(--accent-soft); }
  nav small { color: var(--ink-2); display: block; font-size: var(--t-xs); }
  main { padding: var(--s5); overflow: auto; }
  h1 { font-size: var(--t-xl); margin: 0 0 var(--s2); }
  .meta { color: var(--ink-2); font-size: var(--t-sm); margin-bottom: var(--s3); white-space: pre-wrap; }
  .counts { display: flex; flex-wrap: wrap; gap: var(--s2); margin: var(--s3) 0; }
  .chip { background: var(--surface); border: 1px solid var(--line); border-radius: 999px; padding: 2px 10px; font-size: var(--t-xs); }
  .chip.w { background: var(--err-bg); color: var(--err); border-color: var(--err); }
  .chip.s { background: var(--warn-bg); color: var(--warn); border-color: var(--warn); }
  .bar { display: flex; gap: var(--s3); align-items: center; margin: var(--s3) 0; font-size: var(--t-sm); }
  .tl { display: grid; gap: 4px; }
  .tl .head { position: sticky; top: 0; background: var(--bg); font-weight: 600; font-size: var(--t-sm); padding: var(--s2) 0; border-bottom: 1px solid var(--line-strong); }
  .cell { min-height: 1px; }
  .card { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); padding: 6px 8px; font-size: var(--t-sm); white-space: pre-wrap; word-break: break-word; }
  .card .k { font-size: var(--t-xs); color: var(--ink-2); display: block; margin-bottom: 2px; }
  .card.q { border-left: 3px solid var(--accent); }
  .card.a { border-left: 3px solid var(--ok); }
  .card.m { background: var(--surface-2); }
  .card.withheld { border-color: var(--err); background: var(--err-bg); }
  .card.would_withhold { border-color: var(--warn); background: var(--warn-bg); }
  .card.rephrased { border-color: var(--accent); }
  .card details { margin-top: 4px; }
  .card pre { font-family: var(--font-mono); font-size: var(--t-xs); white-space: pre-wrap; max-height: 240px; overflow: auto; margin: 4px 0 0; }
  .results { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: var(--s3); }
  .results .card { font-size: var(--t-sm); }
  .results h3 { margin: 0 0 var(--s2); font-size: var(--t-sm); }
  h2.sec { font-size: var(--t-lg); margin: var(--s6) 0 var(--s3); }
  .empty { color: var(--ink-2); }
</style>
</head>
<body>
<div class="banner" role="alert"><strong>Testing view.</strong> This dashboard shows every participant's answers and everything the mediator wrote, in plaintext. Use it only with testers who know their answers are visible here.</div>
<div class="wrap">
  <nav><h2>Rooms</h2><div id="rooms"><p class="empty">Loading...</p></div></nav>
  <main id="main"><p class="empty">Pick a room on the left. The list refreshes while rooms run.</p></main>
</div>
<script>
(function () {
  var current = null, mode = "summary", hideEvents = false, lastJson = "";
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; }
  function get(path) { return fetch(path, { cache: "no-store" }).then(function (r) { return r.json(); }); }
  function seatName(v, id) { for (var i = 0; i < v.seats.length; i++) if (v.seats[i].seat_id === id) return v.seats[i].name + " (" + v.seats[i].role + (v.seats[i].is_host ? ", host" : "") + ")"; return id; }
  function loadRooms() {
    get("/api/rooms").then(function (d) {
      var box = document.getElementById("rooms"); box.textContent = "";
      if (!d.rooms.length) { box.appendChild(el("p", "empty", "No transcripts yet.")); return; }
      d.rooms.forEach(function (r) {
        var b = el("button", r.code === current ? "on" : "");
        b.appendChild(el("strong", "", r.code));
        b.appendChild(el("small", "", (r.template || "?") + " - " + (r.title || "")));
        b.appendChild(el("small", "", r.state + " - guards " + (r.guard_profile || "?") + " - " + r.events + " events"));
        b.onclick = function () { current = r.code; lastJson = ""; loadRooms(); loadRoom(); };
        box.appendChild(b);
      });
    }).catch(function () {});
  }
  function chip(text, cls) { return el("span", "chip" + (cls ? " " + cls : ""), text); }
  function render(v) {
    var m = document.getElementById("main"); m.textContent = "";
    m.appendChild(el("h1", "", v.code + " - " + (v.title || v.template)));
    m.appendChild(el("div", "meta", "Template " + v.template + "  |  guards " + v.guard_profile + "  |  backend " + v.backend + "  |  " + v.state + "\nGoal: " + v.goal));
    var c = v.counts, cs = el("div", "counts");
    [["rounds", c.rounds], ["questions", c.questions], ["answers", c.answers], ["model calls", c.model_calls], ["model time s", c.model_seconds],
     ["elapsed s", c.elapsed_s], ["tokens in/out", c.tokens_in + "/" + c.tokens_out], ["usd", c.usd], ["lines kept", c.kept], ["rephrased", c.rephrased]]
      .forEach(function (x) { cs.appendChild(chip(x[0] + ": " + x[1])); });
    Object.keys(c.withheld).forEach(function (g) { cs.appendChild(chip("withheld by " + g + ": " + c.withheld[g], "w")); });
    Object.keys(c.would_withhold).forEach(function (g) { cs.appendChild(chip("would withhold (" + g + "): " + c.would_withhold[g], "s")); });
    m.appendChild(cs);
    var gs = el("div", "meta", "Guard modes: " + Object.keys(v.guards).map(function (k) { return k + "=" + v.guards[k]; }).join(", "));
    m.appendChild(gs);
    var bar = el("div", "bar");
    var b1 = el("button", "", mode === "summary" ? "Show raw text" : "Show summaries");
    b1.onclick = function () { mode = mode === "summary" ? "raw" : "summary"; render(v); };
    var b2 = el("button", "", hideEvents ? "Show stage events" : "Hide stage events");
    b2.onclick = function () { hideEvents = !hideEvents; render(v); };
    bar.appendChild(b1); bar.appendChild(b2); bar.appendChild(el("span", "", "Refreshes every 2 s."));
    m.appendChild(bar);
    var lanes = ["mediator"].concat(v.seats.map(function (s) { return s.seat_id; }));
    var tl = el("div", "tl"); tl.style.gridTemplateColumns = "repeat(" + lanes.length + ", minmax(220px, 1fr))";
    lanes.forEach(function (l) { tl.appendChild(el("div", "head", l === "mediator" ? "Mediator" : seatName(v, l))); });
    v.entries.forEach(function (e) {
      if (hideEvents && e.kind === "event") return;
      var idx = lanes.indexOf(e.lane); if (idx < 0) idx = 0;
      for (var i = 0; i < lanes.length; i++) {
        if (i !== idx) { tl.appendChild(el("div", "cell")); continue; }
        var cls = "card " + (e.kind === "question" ? "q" : e.kind === "answer" ? "a" : "m") + (e.decision && e.decision !== "kept" ? " " + e.decision : "");
        var card = el("div", cls);
        var label = e.ts.slice(11, 19) + "  " + e.kind + (e.round !== undefined && e.round !== null ? " r" + e.round : "") +
          (e.decision ? "  [" + e.decision + (e.guards && e.guards.length ? ": " + e.guards.join(", ") : "") + "]" : "") +
          (e.detail && e.detail.where ? "  " + e.detail.where : "");
        card.appendChild(el("span", "k", label));
        var text = mode === "summary" && e.summary ? e.summary : e.text;
        card.appendChild(document.createTextNode(text));
        if (e.detail && (e.detail.output !== undefined && e.detail.output !== null || mode === "raw")) {
          var d = el("details"); d.appendChild(el("summary", "", "details"));
          d.appendChild(el("pre", "", JSON.stringify(e.detail, null, 1))); card.appendChild(d);
        }
        tl.appendChild(card);
      }
    });
    m.appendChild(tl);
    m.appendChild(el("h2", "sec", "Final texts, all audiences"));
    if (!v.results.length) m.appendChild(el("p", "empty", "No result yet."));
    v.results.forEach(function (aud) {
      var grid = el("div", "results");
      Object.keys(aud).forEach(function (k) {
        var card = el("div", "card");
        card.appendChild(el("h3", "", k.indexOf("for_seat:") === 0 ? "for " + seatName(v, k.slice(9)) : k));
        card.appendChild(document.createTextNode(aud[k]));
        grid.appendChild(card);
      });
      m.appendChild(grid);
    });
  }
  function loadRoom() {
    if (!current) return;
    fetch("/api/rooms/" + encodeURIComponent(current), { cache: "no-store" }).then(function (r) { return r.text(); }).then(function (t) {
      if (t === lastJson) return; lastJson = t;
      var y = window.scrollY; render(JSON.parse(t)); window.scrollTo(0, y);
    }).catch(function () {});
  }
  loadRooms();
  setInterval(function () { loadRooms(); loadRoom(); }, 2000);
})();
</script>
</body>
</html>`;
