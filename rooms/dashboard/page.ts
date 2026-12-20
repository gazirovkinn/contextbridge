// v11 dashboard page: one self-contained HTML document (no external assets; styles.css is the site's own, served
// locally). All participant text is inserted with textContent, never as HTML.
// Layout (send-back of 20.12): header with counts and anchors; final texts of all audiences; guard decisions (kept lines
// collapsed); then the timeline by round: one column per seat, a question and its answer as one card, the mediator's
// steps between rounds as a collapsed strip. Re-rendered only when the data changed; expanded cards, open sections and
// scroll positions are kept.
export const PAGE = String.raw`<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Room dashboard (testing)</title>
<link rel="stylesheet" href="/styles.css">
<style>
  body { margin: 0; background: var(--bg); color: var(--ink); font-family: var(--font); }
  .banner { background: var(--warn-bg); color: var(--warn); border-bottom: 1px solid var(--line-strong); padding: var(--s2) var(--s4); font-size: var(--t-sm); }
  .wrap { display: grid; grid-template-columns: 230px minmax(0, 1fr); min-height: calc(100vh - 40px); }
  nav { border-right: 1px solid var(--line); background: var(--surface); padding: var(--s3); overflow: auto; }
  nav h2 { font-size: var(--t-md); margin: 0 0 var(--s2); }
  nav button { display: block; width: 100%; text-align: left; border: 1px solid var(--line); background: var(--surface); border-radius: var(--radius-sm);
    padding: var(--s2); margin-bottom: var(--s2); cursor: pointer; font: inherit; color: inherit; }
  nav button.on { border-color: var(--accent); background: var(--accent-soft); }
  nav small { color: var(--ink-2); display: block; font-size: var(--t-xs); }
  @media (max-width: 900px) {
    .wrap { grid-template-columns: minmax(0, 1fr); }
    nav { border-right: 0; border-bottom: 1px solid var(--line); max-height: 28vh; }
    nav #rooms { display: flex; gap: var(--s2); flex-wrap: wrap; }
    nav button { width: auto; margin: 0; }
  }
  main { padding: var(--s4); min-width: 0; }
  h1 { font-size: var(--t-xl); margin: 0 0 var(--s1); }
  h2.sec { font-size: var(--t-lg); margin: var(--s5) 0 var(--s2); }
  .meta { color: var(--ink-2); font-size: var(--t-sm); white-space: pre-wrap; }
  .counts, .anchors { display: flex; flex-wrap: wrap; gap: 6px; margin: var(--s2) 0; align-items: center; }
  .chip { background: var(--surface); border: 1px solid var(--line); border-radius: 999px; padding: 1px 9px; font-size: var(--t-xs); white-space: nowrap; }
  .chip.w { background: var(--err-bg); color: var(--err); border-color: var(--err); }
  .chip.s { background: var(--warn-bg); color: var(--warn); border-color: var(--warn); }
  .chip.r { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
  .anchors a { font-size: var(--t-sm); color: var(--accent); }
  .anchors button { font: inherit; font-size: var(--t-xs); border: 1px solid var(--line-strong); background: var(--surface); border-radius: var(--radius-sm); padding: 2px 8px; cursor: pointer; }
  .results { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: var(--s2); }
  .results .box { max-height: 340px; overflow: auto; }
  .results .box.open { max-height: none; }
  .results .box h3 { cursor: pointer; position: sticky; top: -6px; background: var(--surface); padding: 2px 0; }
  .goal { max-height: 4.6em; overflow: hidden; cursor: pointer; }
  .goal.open { max-height: none; }
  .box { background: var(--surface); border: 1px solid var(--line); border-radius: var(--radius-sm); padding: 6px 8px; font-size: var(--t-sm); white-space: pre-wrap; word-break: break-word; }
  .box h3 { margin: 0 0 4px; font-size: var(--t-sm); }
  table.dec { border-collapse: collapse; width: 100%; font-size: var(--t-xs); background: var(--surface); }
  table.dec th, table.dec td { border: 1px solid var(--line); padding: 4px 6px; text-align: left; vertical-align: top; word-break: break-word; }
  table.dec th:nth-child(-n+3), table.dec td:nth-child(-n+3) { white-space: nowrap; word-break: normal; }
  table.dec tr.withheld td.d { color: var(--err); font-weight: 600; }
  table.dec tr.would_withhold td.d { color: var(--warn); font-weight: 600; }
  table.dec tr.rephrased td.d { color: var(--accent); font-weight: 600; }
  details > summary { cursor: pointer; font-size: var(--t-sm); color: var(--ink-2); }
  .kept li { font-size: var(--t-xs); margin-bottom: 2px; }
  .tlbox { max-height: 78vh; overflow: auto; border: 1px solid var(--line); border-radius: var(--radius-sm); background: var(--bg); }
  .tlin { min-width: 100%; }
  .lanes { display: grid; gap: 6px; position: sticky; top: 0; z-index: 2; background: var(--surface-2); border-bottom: 1px solid var(--line-strong); padding: 6px; }
  .lanes div { font-weight: 600; font-size: var(--t-sm); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .strip { margin: 4px 6px; font-size: var(--t-xs); }
  .strip .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 4px; }
  .strip .chip { cursor: help; }
  .round { padding: 0 6px 8px; }
  .round h3 { font-size: var(--t-sm); margin: 6px 0; color: var(--accent); }
  .cols { display: grid; gap: 6px; align-items: start; }
  .col { display: flex; flex-direction: column; gap: 4px; min-width: 0; }
  .qa { background: var(--surface); border: 1px solid var(--line); border-left: 3px solid var(--accent); border-radius: var(--radius-sm); padding: 5px 7px;
    font-size: var(--t-sm); cursor: pointer; word-break: break-word; }
  .qa.open { border-left-color: var(--ok); }
  .qa .q { color: var(--ink-2); }
  .qa .a { margin-top: 3px; }
  .qa .raw { white-space: pre-wrap; }
  .qa .k { font-size: var(--t-xs); color: var(--ink-2); }
  .qa.unk .a { color: var(--ink-2); font-style: italic; }
  .none { font-size: var(--t-xs); color: var(--ink-2); }
  .empty { color: var(--ink-2); }
</style>
</head>
<body>
<div class="banner" role="alert"><strong>Testing view.</strong> This dashboard shows every participant's answers and everything the mediator wrote, in plaintext. Use it only with testers who know their answers are visible here.</div>
<div class="wrap">
  <nav><h2>Rooms</h2><div id="rooms"><p class="empty">Loading...</p></div></nav>
  <main id="main"><p class="empty">Pick a room. The list refreshes while rooms run.</p></main>
</div>
<script>
(function () {
  var current = null, raw = false, lastRoom = "", lastList = "", view = null;
  var expanded = {}, opened = {}; // card qids expanded; details ids open
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined && text !== null) e.textContent = text; return e; }
  function chip(text, cls, title) { var c = el("span", "chip" + (cls ? " " + cls : ""), text); if (title) c.title = title; return c; }
  function seatName(v, id) { for (var i = 0; i < v.seats.length; i++) if (v.seats[i].seat_id === id) return v.seats[i].name + " (" + v.seats[i].role + (v.seats[i].is_host ? ", host" : "") + ")"; return id; }
  function details(id, summaryText) {
    var d = el("details"); d.id = id; if (opened[id]) d.open = true;
    d.addEventListener("toggle", function () { opened[id] = d.open; });
    d.appendChild(el("summary", "", summaryText)); return d;
  }
  function loadRooms() {
    fetch("/api/rooms", { cache: "no-store" }).then(function (r) { return r.text(); }).then(function (t) {
      if (t === lastList) return; lastList = t;
      var d = JSON.parse(t), box = document.getElementById("rooms"); box.textContent = "";
      if (!d.rooms.length) { box.appendChild(el("p", "empty", "No transcripts yet.")); return; }
      d.rooms.forEach(function (r) {
        var b = el("button", r.code === current ? "on" : "");
        b.appendChild(el("strong", "", r.code));
        b.appendChild(el("small", "", (r.template || "?") + " - " + (r.title || "")));
        b.appendChild(el("small", "", r.state + " - " + (r.guard_profile || "?")));
        b.onclick = function () { if (current === r.code) return; current = r.code; lastRoom = ""; lastList = ""; expanded = {}; opened = {}; loadRooms(); loadRoom(); };
        box.appendChild(b);
      });
    }).catch(function () {});
  }
  function guardCounts(c) {
    var out = [], names = {};
    [c.withheld, c.would_withhold, c.rephrased_by].forEach(function (m) { Object.keys(m || {}).forEach(function (g) { names[g] = 1; }); });
    Object.keys(names).sort().forEach(function (g) {
      var parts = [];
      if (c.withheld[g]) parts.push(c.withheld[g] + " withheld");
      if (c.would_withhold[g]) parts.push(c.would_withhold[g] + " would withhold");
      if (c.rephrased_by && c.rephrased_by[g]) parts.push(c.rephrased_by[g] + " rephrased");
      out.push(chip(g + ": " + parts.join(", "), c.withheld[g] ? "w" : c.would_withhold[g] ? "s" : "r"));
    });
    return out;
  }
  function qaCard(c) {
    var open = raw || expanded[c.qid];
    var card = el("div", "qa" + (open ? " open" : "") + (c.unknown ? " unk" : ""));
    card.dataset.qid = c.qid;
    var qs = !open && c.q_summary ? c.q_summary : c.question;
    var as = c.answer === null ? "(no answer yet)" : c.unknown ? "(unknown) " + c.answer : (!open && c.a_summary ? c.a_summary : c.answer);
    var q = el("div", "q" + (open ? " raw" : "")); q.appendChild(el("span", "k", "Q " + (c.key || "") + "  ")); q.appendChild(document.createTextNode(qs));
    var a = el("div", "a" + (open ? " raw" : "")); a.appendChild(el("span", "k", "A  ")); a.appendChild(document.createTextNode(as));
    card.appendChild(q); card.appendChild(a);
    if (open && c.detail && (c.detail.evidence && c.detail.evidence.length || c.detail.contact)) card.appendChild(el("div", "k", JSON.stringify(c.detail)));
    card.onclick = function () { if (window.getSelection && String(window.getSelection())) return; expanded[c.qid] = !expanded[c.qid]; render(view, true); };
    return card;
  }
  function stripEl(id, items) {
    if (!items.length) return null;
    var d = details(id, items.length + " mediator step(s): " + items.filter(function (x) { return x.kind !== "event"; }).map(function (x) { return x.label; }).join(", "));
    d.className = "strip";
    var chips = el("div", "chips");
    items.forEach(function (x) { chips.appendChild(chip(x.ts.slice(11, 19) + " " + x.label, x.kind === "model" ? "r" : "", x.text)); });
    d.appendChild(chips); return d;
  }
  function render(v, keepScroll) {
    view = v;
    var tb = document.getElementById("tlbox"), st = tb ? [tb.scrollTop, tb.scrollLeft] : [0, 0], wy = window.scrollY;
    var m = document.getElementById("main"); m.textContent = "";
    m.appendChild(el("h1", "", v.code + " - " + (v.title || v.template)));
    m.appendChild(el("div", "meta", v.template + "  |  guards " + v.guard_profile + "  |  " + v.backend + "  |  " + v.state));
    var gl = el("div", "meta goal", "Goal (click to open): " + v.goal); gl.onclick = function () { gl.classList.toggle("open"); }; m.appendChild(gl);
    var c = v.counts, cs = el("div", "counts");
    [["rounds", c.rounds], ["Q&A", c.questions + "/" + c.answers], ["model calls", c.model_calls], ["model s", c.model_seconds], ["elapsed s", c.elapsed_s],
     ["tokens", c.tokens_in + "/" + c.tokens_out], ["usd", c.usd], ["kept", c.kept], ["withheld", sum(c.withheld)], ["would withhold", sum(c.would_withhold)], ["rephrased", c.rephrased]]
      .forEach(function (x) { cs.appendChild(chip(x[0] + ": " + x[1])); });
    guardCounts(c).forEach(function (x) { cs.appendChild(x); });
    m.appendChild(cs);
    var an = el("div", "anchors");
    [["#results", "Results"], ["#decisions", "Guard decisions"]].concat(v.rounds.map(function (r) { return ["#round-" + r.round, "Round " + r.round]; }))
      .forEach(function (x) { var a = el("a", "", x[1]); a.href = x[0]; an.appendChild(a); });
    var tg = el("button", "", raw ? "Summaries" : "Raw text"); tg.onclick = function () { raw = !raw; render(view, true); }; an.appendChild(tg);
    m.appendChild(an);
    m.appendChild(el("div", "meta", "Guard modes: " + Object.keys(v.guards).map(function (k) { return k + "=" + v.guards[k]; }).join(", ")));

    var h = el("h2", "sec", "Final texts, all audiences"); h.id = "results"; m.appendChild(h);
    if (!v.results.length) m.appendChild(el("p", "empty", "No result yet."));
    v.results.forEach(function (aud) {
      var grid = el("div", "results");
      Object.keys(aud).forEach(function (k) {
        var b = el("div", "box"); var bh = el("h3", "", (k.indexOf("for_seat:") === 0 ? "for " + seatName(v, k.slice(9)) : k) + "  (click to open)"); bh.onclick = function () { b.classList.toggle("open"); }; b.appendChild(bh);
        b.appendChild(document.createTextNode(aud[k])); grid.appendChild(b);
      });
      m.appendChild(grid);
    });

    var hd = el("h2", "sec", "Guard decisions"); hd.id = "decisions"; m.appendChild(hd);
    if (!v.decisions.length) m.appendChild(el("p", "empty", "No line was withheld, would have been withheld, or rephrased."));
    else {
      var t = el("table", "dec"), tr = el("tr");
      ["audience", "guard", "decision", "original text", "text that went out"].forEach(function (x) { tr.appendChild(el("th", "", x)); });
      t.appendChild(tr);
      v.decisions.forEach(function (d) {
        var r = el("tr", d.decision);
        r.appendChild(el("td", "", d.audience + (d.where ? " (" + d.where + ")" : "")));
        r.appendChild(el("td", "", d.guards.join(", ")));
        r.appendChild(el("td", "d", d.decision.replace("_", " ")));
        r.appendChild(el("td", "", d.original)); r.appendChild(el("td", "", d.out));
        t.appendChild(r);
      });
      m.appendChild(t);
    }
    var kd = details("kept", v.kept.length + " line(s) kept by every guard");
    var ul = el("ul", "kept");
    v.kept.forEach(function (k) { ul.appendChild(el("li", "", "[" + k.audience + ", " + k.where + "] " + k.text)); });
    kd.appendChild(ul); m.appendChild(kd);

    m.appendChild(el("h2", "sec", "Timeline by round"));
    var lanes = v.seats.map(function (s) { return s.seat_id; });
    var cols = "repeat(" + Math.max(1, lanes.length) + ", minmax(240px, 1fr))";
    var box = el("div", "tlbox"); box.id = "tlbox";
    var inner = el("div", "tlin"); inner.style.minWidth = Math.max(1, lanes.length) * 246 + 12 + "px";
    var head = el("div", "lanes"); head.style.gridTemplateColumns = cols;
    lanes.forEach(function (l) { head.appendChild(el("div", "", seatName(v, l))); });
    inner.appendChild(head);
    v.rounds.forEach(function (r) {
      var s = stripEl("strip-" + r.round, r.strip); if (s) inner.appendChild(s);
      var blk = el("div", "round"); blk.id = "round-" + r.round;
      blk.appendChild(el("h3", "", "Round " + r.round));
      var g = el("div", "cols"); g.style.gridTemplateColumns = cols;
      lanes.forEach(function (l) {
        var col = el("div", "col"), list = r.seats[l] || [];
        if (!list.length) col.appendChild(el("div", "none", "no questions"));
        list.forEach(function (c) { col.appendChild(qaCard(c)); });
        g.appendChild(col);
      });
      blk.appendChild(g); inner.appendChild(blk);
    });
    var tail = stripEl("strip-tail", v.tail); if (tail) inner.appendChild(tail);
    box.appendChild(inner); m.appendChild(box);
    if (keepScroll) { box.scrollTop = st[0]; box.scrollLeft = st[1]; window.scrollTo(0, wy); }
  }
  function sum(o) { var n = 0; Object.keys(o || {}).forEach(function (k) { n += o[k]; }); return n; }
  function loadRoom() {
    if (!current) return;
    fetch("/api/rooms/" + encodeURIComponent(current), { cache: "no-store" }).then(function (r) { return r.text(); }).then(function (t) {
      if (t === lastRoom) return; // unchanged: the DOM is left alone (clicks, selection, open cards stay)
      var first = lastRoom === ""; lastRoom = t;
      render(JSON.parse(t), !first);
    }).catch(function () {});
  }
  loadRooms();
  setInterval(function () { loadRooms(); loadRoom(); }, 2000);
})();
</script>
</body>
</html>`;
