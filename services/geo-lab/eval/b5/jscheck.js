// DOM-free check of the dashboard's inline JS: minimal fake DOM, simulate clicks on every trace button.
const fs = require("fs");
const html = fs.readFileSync(process.argv[2], "utf8");
const jsonText = html.match(/<script type="application\/json" id="report-data">([\s\S]*?)<\/script>/)[1];
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
const js = scripts[scripts.length - 1][1];
function unesc(s){return s.replace(/&quot;/g,'"').replace(/&#x27;/g,"'").replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&amp;/g,"&");}
const buttons = [...html.matchAll(/<button type="button" class="([^"]*trace-trigger[^"]*)"([^>]*)>/g)].map(m => {
  const attrs = {}; for (const a of m[2].matchAll(/([\w-]+)="([^"]*)"/g)) attrs[a[1]] = unesc(a[2]); return attrs; });
class El { constructor(tag){this.tagName=tag;this.children=[];this._text="";this.className="";this.attrs={};this.hidden=false;this.listeners={};}
  appendChild(c){this.children.push(c);return c;} removeChild(c){this.children=this.children.filter(x=>x!==c);}
  get firstChild(){return this.children[0]||null;}
  set textContent(t){this._text=String(t);this.children=[];} get textContent(){return this._text+this.children.map(c=>c.textContent).join("");}
  setAttribute(k,v){this.attrs[k]=String(v);} getAttribute(k){return k in this.attrs?this.attrs[k]:null;}
  addEventListener(t,f){(this.listeners[t]=this.listeners[t]||[]).push(f);} focus(){} closest(sel){return sel===".trace-trigger"&&this.isTrigger?this:null;}
  querySelectorAll(){return [];} }
class Text { constructor(t){this.textContent=t;this.children=[];} }
const ids = {}; ["trace-drawer","trace-backdrop","trace-title","trace-sub","trace-body","trace-close","answers-list","answers-count","answers-empty-filter"].forEach(i=>ids[i]=new El("div"));
ids["report-data"] = new El("script"); ids["report-data"].textContent = jsonText;
const docListeners = {};
global.document = { getElementById:i=>ids[i]||null, createElement:t=>new El(t), createTextNode:t=>new Text(t),
  addEventListener:(t,f)=>{(docListeners[t]=docListeners[t]||[]).push(f);} };
eval(js);
const report = JSON.parse(jsonText);
const answers = new Map(((report.full||{}).answers||[]).map(a=>[a.answer_id,a]));
let fails = 0, checked = 0;
for (const b of buttons) {
  const trig = new El("button"); trig.isTrigger = true; for (const [k,v] of Object.entries(b)) trig.setAttribute(k,v);
  docListeners.click.forEach(f=>f({target:trig}));
  const den = (b["data-den-ids"]||"").split(",").filter(Boolean), num = new Set((b["data-num-ids"]||"").split(",").filter(Boolean));
  const cards = ids["trace-body"].children;
  const shown = cards.map(c => c.children[0].children[0].children[0].textContent);
  const badges = cards.map(c => c.children[0].children[0].children.map(x=>x.textContent));
  let ok = JSON.stringify(shown) === JSON.stringify(den) && !ids["trace-drawer"].hidden;
  cards.forEach((c,i) => { const inNum = badges[i].includes("В числителе"); if (answers.has(den[i]) && inNum !== num.has(den[i])) ok = false;
    if (answers.has(den[i]) && !c.textContent.includes(answers.get(den[i]).raw_text||"")) ok = false; });
  const sub = ids["trace-sub"].textContent; if (sub !== `В числителе: ${num.size} из ${den.length} ответов`) ok = false;
  checked++; if (!ok) { fails++; if (fails < 5) console.log("FAIL", b["data-metric"], shown.length, den.length, sub); }
}
// Escape closes drawer
docListeners.keydown.forEach(f=>f({key:"Escape"}));
console.log(`buttons checked: ${checked}, failures: ${fails}, drawer hidden after Escape: ${ids["trace-drawer"].hidden}`);
