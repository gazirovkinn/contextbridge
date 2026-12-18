"""E4: the answer drawer's JS executed in node with a minimal fake DOM (no browser, no network).

Checks the click path number -> answer -> role in words -> phrase highlighted by its span -> links, the
"one list item together with X" wording, disputed facts as "нужен человек" and failed answers as a category."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from geolab import dashboard
from tests.test_e4_gated_page import gated_report

HARNESS = r"""
const fs = require("fs");
const [pagePath, idsJson] = process.argv.slice(-2);
const html = fs.readFileSync(pagePath, "utf8");
const ids = JSON.parse(idsJson);
const jsonText = html.match(/<script type="application\/json" id="report-data">([\s\S]*?)<\/script>/)[1];
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)];
const js = scripts[scripts.length - 1][1];
class El { constructor(tag){this.tagName=tag;this.children=[];this._text="";this.className="";this.attrs={};this.hidden=false;this.listeners={};}
  appendChild(c){this.children.push(c);return c;} removeChild(c){this.children=this.children.filter(x=>x!==c);}
  replaceChild(n,o){const i=this.children.indexOf(o); if(i>=0) this.children[i]=n;}
  get firstChild(){return this.children[0]||null;}
  set textContent(t){this._text=String(t);this.children=[];} get textContent(){return this._text+this.children.map(c=>c.textContent).join("");}
  setAttribute(k,v){this.attrs[k]=String(v);} getAttribute(k){return k in this.attrs?this.attrs[k]:null;}
  addEventListener(t,f){(this.listeners[t]=this.listeners[t]||[]).push(f);} focus(){} closest(sel){return sel===".trace-trigger"&&this.isTrigger?this:null;}
  querySelectorAll(){return [];} }
class Text { constructor(t){this.textContent=String(t);this.children=[];this.tagName="#text";} }
const els = {}; ["trace-drawer","trace-backdrop","trace-title","trace-sub","trace-body","trace-close"].forEach(i=>els[i]=new El("div"));
els["report-data"] = new El("script"); els["report-data"].textContent = jsonText;
const docL = {};
global.document = { getElementById:i=>els[i]||null, createElement:t=>new El(t), createTextNode:t=>new Text(t),
  addEventListener:(t,f)=>{(docL[t]=docL[t]||[]).push(f);} };
eval(js);
function walk(n, out){ if(n.tagName==="mark") out.marks.push({text:n.textContent, cls:n.className, title:n.getAttribute("title")});
  if(n.tagName==="a") out.links.push(n.getAttribute("href")); (n.children||[]).forEach(c=>walk(c,out)); return out; }
const res = {};
for (const id of ids) {
  const trig = new El("button"); trig.isTrigger = true;
  trig.setAttribute("data-den-ids", id); trig.setAttribute("data-num-ids", id); trig.setAttribute("data-label", id);
  docL.click.forEach(f=>f({target:trig}));
  const out = walk(els["trace-body"], {marks:[], links:[]});
  out.text = els["trace-body"].textContent; out.open = !els["trace-drawer"].hidden;
  res[id] = out;
}
console.log(JSON.stringify(res));
"""


@unittest.skipUnless(shutil.which("node"), "node not installed")
class DrawerJsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rep = gated_report()
        cls.tmp = tempfile.mkdtemp()
        page = os.path.join(cls.tmp, "page.html")
        open(page, "w", encoding="utf-8").write(dashboard.render(cls.rep))
        cls.ids = ["a-claude-cli-p01-r1", "a-gemini-p01-r1", "a-claude-cli-p03-r1", "a-gemini-p02-r2"]
        out = subprocess.run(["node", "-e", HARNESS, page, json.dumps(cls.ids)], capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise RuntimeError(out.stderr[-800:])
        cls.res = json.loads(out.stdout.strip().splitlines()[-1])

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_role_in_words_phrase_marked_by_span_and_links(self):
        r = self.res["a-claude-cli-p01-r1"]
        self.assertTrue(r["open"])
        self.assertIn("Kestrel Space: роль: рекомендован", r["text"])
        f = next(x for x in self.rep["full"]["facts"] if x["answer_id"] == "a-claude-cli-p01-r1" and x["kind"] == "mention")
        self.assertIn({"text": f["phrase"], "cls": "fact-mark", "title": "mention: рекомендован"}, r["marks"])
        self.assertIn("https://kestrelspace.example/pricing", r["links"])
        self.assertIn("место: 1", r["text"])

    def test_shared_item_wording(self):
        r = self.res["a-gemini-p01-r1"]
        self.assertIn("NordicDesk: рекомендован одним пунктом вместе с Kestrel Space", r["text"])

    def test_disputed_fact_needs_a_person_and_is_marked_apart(self):
        r = self.res["a-claude-cli-p03-r1"]
        self.assertIn("нужен человек", r["text"])
        self.assertIn("(в доли не входит)", r["text"])
        self.assertFalse(any(m["cls"] == "fact-mark" for m in r["marks"]))

    def test_failed_answer_shows_category_not_engine_text(self):
        r = self.res["a-gemini-p02-r2"]
        self.assertIn("время вышло", r["text"])
        self.assertIn("исключён из долей", r["text"])
        self.assertNotIn("300 s", r["text"])


if __name__ == "__main__":
    unittest.main()
