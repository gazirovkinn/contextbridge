"""Replace every string leaf (and by_* dict keys) of a report with hostile payloads; check rendered HTML."""
import sys, json, itertools, re, importlib.util
from html.parser import HTMLParser
mod_path, rep_path = sys.argv[1], sys.argv[2]
spec=importlib.util.spec_from_file_location("dash", mod_path); dash=importlib.util.module_from_spec(spec); spec.loader.exec_module(dash)
PAY=['<script>alert(1)</script>','"><img src=x onerror=alert(2)>',"' onmouseover='alert(3)",'</script><script>alert(4)</script>',
     'javascript:alert(5)',' JaVaScRiPt:alert(6)','data:text/html,<script>alert(7)</script>','x y z','<!--<script>','</style><script>alert(8)</script>',
     'https://ok.example/"onmouseover="alert(9)','vbscript:msgbox(1)','<svg/onload=alert(10)>','{{constructor}}','a,b,"c"']
cyc=itertools.cycle(PAY)
def walk(o,path=""):
    if isinstance(o,dict):
        out={}
        for k,v in o.items():
            nk=k
            if path.endswith(("by_engine","by_intent","by_language","by_prompt")): nk=next(cyc)+k
            out[nk]=walk(v,path+"."+k)
        return out
    if isinstance(o,list): return [walk(x,path) for x in o]
    if isinstance(o,str): return next(cyc)+o if not path.endswith(("url","urls","evidence_url","evidence_urls","cited_urls","final_url")) else next(cyc)
    return o
rep=walk(json.load(open(rep_path)))
html=dash.render(rep)
ALLOWED={'a','article','aside','body','br','button','code','dd','div','dl','dt','h1','h2','h3','head','html','label','li','main','meta','nav','ol','option','p','pre','script','section','select','span','strong','style','table','tbody','td','th','thead','title','tr','ul','em','small','details','summary','abbr','b','i','caption','tfoot','col','colgroup','sup','sub'}
class P(HTMLParser):
    def __init__(s): super().__init__(convert_charrefs=True); s.bad=[]; s.scripts=0; s.json=None; s._inj=False; s.buf=[]
    def handle_starttag(s,t,a):
        if t not in ALLOWED: s.bad.append(("tag",t))
        if t=="script":
            s.scripts+=1; d=dict(a)
            if d.get("id")=="report-data": s._inj=True; s.buf=[]
        for k,v in a:
            if k.startswith("on"): s.bad.append(("attr",t,k,v))
            if k in("href","src","action","formaction","srcdoc","style") and k!="style":
                if not (v or "").startswith(("http://","https://","#")): s.bad.append(("url",t,k,v))
            if k=="style" and re.search(r"url\(|expression|javascript",v or "",re.I): s.bad.append(("style",t,v))
    def handle_endtag(s,t):
        if t=="script" and s._inj: s.json="".join(s.buf); s._inj=False
    def handle_data(s,d):
        if s._inj: s.buf.append(d)
p=P(); p.feed(html); p.close()
print("render ok, bytes",len(html)); print("script start tags:",p.scripts,"(expect 2)")
print("violations:",len(p.bad)); [print("  ",b) for b in p.bad[:15]]
rt=json.loads(p.json); exp=json.loads(json.dumps(dash.embedded_view(rep))) if hasattr(dash,"embedded_view") else rep
print("embedded JSON roundtrip equal:", rt==exp)
print("raw '</script' occurrences in page:", len(re.findall(r"</script",html,re.I)), "(expect 2)")
print("raw U+2028 in page:", " " in html)
open(sys.argv[3],"w").write(html) if len(sys.argv)>3 else None
