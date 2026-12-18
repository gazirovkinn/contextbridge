"""Technical readiness of an offer's site for AI engines (owner: B3).

check_site(url, fetch=None, evidence=None) -> readiness (DESIGN section 5, readiness.json)

Checks: http_status, robots_ai_bots, sitemap, llms_txt (always info), structured_data,
content_in_html, meta_basics, ai_firewall (always info: "not tested").
Score rule (stated in the output): pass = 1, warn = 0.5, fail = 0; score = mean over the checks
whose status is pass, warn or fail; info checks are excluded.

Blocking at the firewall/CDN level for AI crawlers is NOT tested: testing it would mean
sending requests that pretend to be those crawlers, which this tool never does.
"""
from __future__ import annotations

import datetime as _dt
import re
import urllib.parse

from .net import RobotsTxt, same_site
from .recognise import jsonld_nodes, node_types, parse_html

# Known AI user agents. purpose: training | search | user (fetch on behalf of a user in a chat).
# "source" is the vendor page that documents the token; "verified" says whether we checked that page
# ourselves (see AGENT_SOURCES_CHECKED below, filled from the 12.12.2026 check).
AI_AGENTS = [
    {"token": "GPTBot", "vendor": "OpenAI", "purpose": "training", "source": "https://platform.openai.com/docs/bots"},
    {"token": "OAI-SearchBot", "vendor": "OpenAI", "purpose": "search", "source": "https://platform.openai.com/docs/bots"},
    {"token": "ChatGPT-User", "vendor": "OpenAI", "purpose": "user", "source": "https://platform.openai.com/docs/bots"},
    {"token": "ClaudeBot", "vendor": "Anthropic", "purpose": "training",
     "source": "https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler"},
    {"token": "Claude-SearchBot", "vendor": "Anthropic", "purpose": "search",
     "source": "https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler"},
    {"token": "Claude-User", "vendor": "Anthropic", "purpose": "user",
     "source": "https://support.claude.com/en/articles/8896518-does-anthropic-crawl-data-from-the-web-and-how-can-site-owners-block-the-crawler"},
    {"token": "anthropic-ai", "vendor": "Anthropic", "purpose": "training (legacy token)", "source": None},
    {"token": "Google-Extended", "vendor": "Google", "purpose": "training",
     "source": "https://developers.google.com/search/docs/crawling-indexing/google-common-crawlers"},
    {"token": "Googlebot", "vendor": "Google", "purpose": "search",
     "source": "https://developers.google.com/search/docs/crawling-indexing/google-common-crawlers"},
    {"token": "PerplexityBot", "vendor": "Perplexity", "purpose": "search", "source": "https://docs.perplexity.ai/guides/bots"},
    {"token": "Perplexity-User", "vendor": "Perplexity", "purpose": "user", "source": "https://docs.perplexity.ai/guides/bots"},
    {"token": "Bingbot", "vendor": "Microsoft/Bing", "purpose": "search",
     "source": "https://www.bing.com/webmasters/help/which-crawlers-does-bing-use-8c184ec0"},
    {"token": "Applebot", "vendor": "Apple", "purpose": "search", "source": "https://support.apple.com/en-us/119829"},
    {"token": "Applebot-Extended", "vendor": "Apple", "purpose": "training", "source": "https://support.apple.com/en-us/119829"},
    {"token": "meta-externalagent", "vendor": "Meta", "purpose": "training",
     "source": "https://developers.facebook.com/docs/sharing/webmasters/web-crawlers/"},
    {"token": "meta-externalfetcher", "vendor": "Meta", "purpose": "user",
     "source": "https://developers.facebook.com/docs/sharing/webmasters/web-crawlers/"},
    {"token": "Amazonbot", "vendor": "Amazon", "purpose": "search", "source": "https://developer.amazon.com/amazonbot"},
    {"token": "CCBot", "vendor": "Common Crawl", "purpose": "training", "source": "https://commoncrawl.org/ccbot"},
    {"token": "Bytespider", "vendor": "ByteDance", "purpose": "training", "source": None},
    {"token": "GrokBot", "vendor": "xAI", "purpose": "unknown", "source": None},
]
# Filled by the one-off check of 12.12.2026 (B3): token string found in the text of the source page
# fetched with our honest User-Agent. Anything not listed here is reported as "not verified".
_CHECKED = "verified 12.12.2026: token found in the text of the source page (HTTP 200, fetched by geolab.net)"
AGENT_SOURCES_CHECKED: dict[str, str] = {t: _CHECKED for t in (
    "GPTBot", "OAI-SearchBot", "ChatGPT-User", "ClaudeBot", "Claude-SearchBot", "Claude-User", "Google-Extended",
    "Googlebot", "PerplexityBot", "Perplexity-User", "Bingbot", "Applebot", "Applebot-Extended", "meta-externalagent",
    "meta-externalfetcher", "Amazonbot", "CCBot")}
# not verified (no vendor page found/checked): anthropic-ai (legacy token), Bytespider (ByteDance), GrokBot (xAI;
# no documented crawler token known to us; the name is a placeholder so that a group for it is reported if present)

NOT_TESTED_FIREWALL = ("not tested: whether a firewall/CDN (for example Cloudflare's AI-bot blocking) refuses AI crawlers "
                       "cannot be checked without pretending to be those crawlers, which this tool does not do")

USEFUL_TYPES = {
    "coworking": {"core": [["LocalBusiness", "CoworkingSpace", "ProfessionalService", "Organization"]],
                  "useful": ["Offer", "Product", "PostalAddress", "OpeningHoursSpecification", "FAQPage", "AggregateRating"]},
    "student_club": {"core": [["Organization", "NGO", "EducationalOrganization", "CollegeOrUniversity"]],
                     "useful": ["Event", "WebSite", "FAQPage", "PostalAddress", "Offer"]},
    "course": {"core": [["Course", "EducationalOrganization", "Organization"]], "useful": ["Offer", "Event", "FAQPage"]},
    "restaurant": {"core": [["Restaurant", "CafeOrCoffeeShop", "LocalBusiness"]],
                   "useful": ["Menu", "PostalAddress", "OpeningHoursSpecification", "AggregateRating"]},
    "event_venue": {"core": [["EventVenue", "Place", "LocalBusiness"]], "useful": ["Event", "Offer", "PostalAddress"]},
    "generic": {"core": [["Organization", "LocalBusiness"]], "useful": ["Offer", "PostalAddress", "FAQPage"]},
}
# LocalBusiness subtypes that count as LocalBusiness
_LOCAL_SUBTYPES = {"ProfessionalService", "Store", "FoodEstablishment", "Restaurant", "CafeOrCoffeeShop",
                   "EntertainmentBusiness", "SportsActivityLocation", "LodgingBusiness", "CoworkingSpace"}

STATUS_POINTS = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
SCORE_RULE = "pass = 1, warn = 0.5, fail = 0; score = mean over checks with status pass/warn/fail; info checks excluded"


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _root(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme or 'https'}://{p.netloc}"


def _check(cid, label, status, detail, evidence_url="", data=None):
    return {"id": cid, "label": label, "status": status, "detail": detail, "evidence_url": evidence_url, "data": data or {}}


# ---------------------------------------------------------------- individual checks

def check_http(url: str, page: dict) -> dict:
    st = page.get("status", 0)
    chain = page.get("redirects") or []
    final = page.get("final_url") or url
    data = {"status": st, "final_url": final, "redirects": chain, "error": page.get("error")}
    if st == 0:
        return _check("http_status", "HTTP status and redirects", "fail", f"page not reachable: {page.get('error')}", url, data)
    if st >= 400:
        return _check("http_status", "HTTP status and redirects", "fail", f"HTTP {st}", url, data)
    notes = []
    status = "pass"
    if len(chain) > 2:
        status = "warn"
        notes.append(f"{len(chain)} redirects before the page")
    if final.startswith("http://"):
        status = "warn"
        notes.append("final URL is not https")
    detail = f"HTTP {st}" + (f" after {len(chain)} redirect(s) to {final}" if chain else "") + ("; " + "; ".join(notes) if notes else "")
    return _check("http_status", "HTTP status and redirects", status, detail, url, data)


def check_robots(url: str, offer_url: str, robots: dict) -> dict:
    """robots: {"status","url","text"} from the site's /robots.txt."""
    rurl = robots.get("url") or _root(url) + "/robots.txt"
    st = robots.get("status", 0)
    path = urllib.parse.urlsplit(offer_url).path or "/"
    rows = []
    if st == 200:
        rb = RobotsTxt(robots.get("text", ""))
        for a in AI_AGENTS:
            d_root = rb.decision(a["token"], "/")
            d_off = rb.decision(a["token"], path)
            rows.append({"token": a["token"], "vendor": a["vendor"], "purpose": a["purpose"],
                         "allowed_root": d_root["allowed"], "allowed_offer_path": d_off["allowed"],
                         "group": d_off["group"], "rule": d_off["rule"],
                         "source": a["source"] or "not verified",
                         "verified": AGENT_SOURCES_CHECKED.get(a["token"], "not verified")})
        explicit = sorted({g for grp in rb.groups for g in grp["agents"] if g != "*"})
    else:
        explicit = []
        everything = 400 <= st < 500
        for a in AI_AGENTS:
            rows.append({"token": a["token"], "vendor": a["vendor"], "purpose": a["purpose"],
                         "allowed_root": everything, "allowed_offer_path": everything, "group": "none",
                         "rule": None, "source": a["source"] or "not verified",
                         "verified": AGENT_SOURCES_CHECKED.get(a["token"], "not verified")})
    blocked_search = [r["token"] for r in rows if not r["allowed_offer_path"] and r["purpose"] in ("search", "user")]
    blocked_train = [r["token"] for r in rows if not r["allowed_offer_path"] and r["purpose"].startswith("training")]
    data = {"robots_status": st, "offer_path": path, "agents": rows, "groups_named": explicit}
    if st == 0 or st >= 500:
        return _check("robots_ai_bots", "robots.txt rules for AI crawlers", "fail",
                      f"robots.txt not reachable (status {st}); crawlers treat this as 'disallow everything' (RFC 9309)", rurl, data)
    if 400 <= st < 500:
        return _check("robots_ai_bots", "robots.txt rules for AI crawlers", "pass",
                      f"no robots.txt (HTTP {st}): every crawler may fetch every page", rurl, data)
    if blocked_search:
        status = "fail"
        detail = f"search/user agents blocked from {path}: {', '.join(blocked_search)}"
    elif blocked_train:
        status = "warn"
        detail = (f"training agents blocked from {path}: {', '.join(blocked_train)} (a legitimate choice; "
                  "it affects what future models know, not live search answers)")
    else:
        status = "pass"
        detail = f"all {len(rows)} known AI agents may fetch {path}"
    return _check("robots_ai_bots", "robots.txt rules for AI crawlers", status, detail, rurl, data)


def _sitemap_urls(xml: str) -> tuple[str, list[str]]:
    kind = "urlset" if "<urlset" in xml else ("sitemapindex" if "<sitemapindex" in xml else "")
    locs = [re.sub(r"\s+", "", x) for x in re.findall(r"<loc>\s*(.*?)\s*</loc>", xml, re.S)]
    return kind, locs


def check_sitemap(url: str, offer_url: str, robots_sitemaps: list[str], fetch) -> dict:
    tried = []
    candidates = list(dict.fromkeys(robots_sitemaps[:1] + [_root(url) + "/sitemap.xml", _root(url) + "/sitemap_index.xml",
                                                           _root(url) + "/sitemap-index.xml"]))[:3]
    found = None
    for su in candidates:
        r = fetch(su)
        kind, locs = _sitemap_urls(r.get("text", "")) if r.get("status") == 200 else ("", [])
        tried.append({"url": su, "status": r.get("status"), "kind": kind, "locs": len(locs), "error": r.get("error")})
        if kind:
            found = (su, kind, locs)
            break
    data = {"robots_sitemap_entries": robots_sitemaps, "tried": tried}
    if not found:
        return _check("sitemap", "XML sitemap", "warn",
                      "no readable sitemap (checked: " + ", ".join(candidates) + ")", candidates[-1] if candidates else "", data)
    su, kind, locs = found
    norm = lambda u: u.rstrip("/").replace("://www.", "://")
    listed = any(norm(l) == norm(offer_url) for l in locs) if kind == "urlset" else None
    data.update({"sitemap_url": su, "kind": kind, "entries": len(locs), "offer_url_listed": listed})
    detail = f"{kind} with {len(locs)} entries at {su}" + ("" if robots_sitemaps else " (not announced in robots.txt)")
    if listed is False and urllib.parse.urlsplit(offer_url).path not in ("", "/"):
        return _check("sitemap", "XML sitemap", "warn", detail + "; the offer URL is not listed", su, data)
    return _check("sitemap", "XML sitemap", "pass", detail, su, data)


def llms_txt_wording(evidence: list | None) -> tuple[str, str]:
    """Wording and evidence url for llms.txt, from the evidence base if it has the item."""
    default = ("no measurable effect per OtterlyAI experiment 1", "https://otterly.ai/blog/the-llms-txt-experiment/")
    for it in evidence or []:
        if "llms.txt" in (it.get("tactic") or "").lower():
            v = it.get("verdict")
            if v == "does_not_work":
                return default[0], it.get("url") or default[1]
            if v == "works":
                return "the evidence base reports a positive effect: " + (it.get("result") or "")[:160], it.get("url") or ""
            return f"evidence base verdict '{v}': " + (it.get("result") or "")[:160], it.get("url") or ""
    return default


def check_llms_txt(url: str, fetch, evidence) -> dict:
    lu = _root(url) + "/llms.txt"
    r = fetch(lu)
    st = r.get("status", 0)
    present = st == 200 and bool(r.get("text", "").strip()) and "<html" not in r.get("text", "")[:500].lower()
    wording, ev_url = llms_txt_wording(evidence)
    detail = ("llms.txt present" if present else f"no llms.txt (HTTP {st})") + f"; {wording}"
    return _check("llms_txt", "llms.txt", "info", detail, lu, {"present": present, "status": st, "evidence_url": ev_url})


def check_structured_data(main_url: str, parsed_pages: list[dict], category_key: str) -> dict:
    nodes = jsonld_nodes([j for p in parsed_pages for j in p.get("jsonld", [])])
    types = sorted({t for n in nodes for t in node_types(n)})
    micro = sorted({it.rstrip("/").rsplit("/", 1)[-1] for p in parsed_pages for it in p.get("itemtypes", [])})
    have = set(types) | set(micro)
    if have & _LOCAL_SUBTYPES:
        have.add("LocalBusiness")
    spec = USEFUL_TYPES.get(category_key or "generic", USEFUL_TYPES["generic"])
    missing_core = [alts[0] for alts in spec["core"] if not (set(alts) & have)]
    missing_useful = [t for t in spec["useful"] if t not in have]
    errors = sum(p.get("jsonld_errors", 0) for p in parsed_pages)
    data = {"jsonld_types": types, "microdata_types": micro, "missing_core": missing_core,
            "missing_useful": missing_useful, "jsonld_parse_errors": errors, "category_key": category_key,
            "pages_checked": [p.get("url") for p in parsed_pages]}
    if not have:
        return _check("structured_data", "Structured data (JSON-LD)", "warn",
                      f"no JSON-LD or microdata found; useful for this kind of offer: {', '.join([a[0] for a in spec['core']] + spec['useful'])}",
                      main_url, data)
    if missing_core:
        return _check("structured_data", "Structured data (JSON-LD)", "warn",
                      f"found {', '.join(sorted(have))}; missing core type {', '.join(missing_core)}; also useful: {', '.join(missing_useful)}",
                      main_url, data)
    detail = f"found {', '.join(sorted(have))}" + (f"; also useful: {', '.join(missing_useful)}" if missing_useful else "")
    return _check("structured_data", "Structured data (JSON-LD)", "pass", detail, main_url, data)


_SHELL_MARKERS = [("enable javascript", "noscript asks to enable JavaScript"),
                  ("javascript aktivieren", "noscript asks to enable JavaScript"),
                  ("__next_data__", "Next.js data blob"), ("window.__nuxt", "Nuxt state"),
                  ("data-reactroot", "React root"), ("ng-version", "Angular root"),
                  ("wix.com", "Wix site"), ("framerusercontent", "Framer site"), ("webflow", "Webflow site")]


def check_content_in_html(url: str, html: str, parsed: dict) -> dict:
    text = parsed.get("text", "")
    chars = len(text)
    words = len(text.split())
    html_l = (html or "").lower()
    markers = sorted({lbl for m, lbl in _SHELL_MARKERS if m in html_l})
    if parsed.get("root_shell"):
        markers.append("empty app root element (id=root/app/__next)")
    visible_share = round(chars / max(1, chars + parsed.get("script_chars", 0)), 3)
    data = {"text_chars": chars, "words": words, "h1": parsed.get("h1", [])[:3], "h1_count": len(parsed.get("h1", [])),
            "title": parsed.get("title", ""), "meta_description": parsed.get("meta", {}).get("description", ""),
            "visible_text_share": visible_share, "html_chars": parsed.get("html_chars", 0),
            "script_count": parsed.get("script_count", 0), "shell_signs": markers,
            "noscript_text": parsed.get("noscript_text", "")[:200],
            "rule": "fail if < 200 visible chars; warn if < 600 chars or no h1; visible_text_share = visible text / (visible text + script/style/noscript text)"}
    if chars < 200:
        return _check("content_in_html", "Main content in HTML without JavaScript", "fail",
                      f"only {chars} characters of visible text without scripts" + (f"; signs of a client-rendered shell: {', '.join(markers)}" if markers else ""),
                      url, data)
    if chars < 600 or not parsed.get("h1"):
        why = []
        if chars < 600:
            why.append(f"only {chars} characters of visible text")
        if not parsed.get("h1"):
            why.append("no h1")
        return _check("content_in_html", "Main content in HTML without JavaScript", "warn", "; ".join(why), url, data)
    return _check("content_in_html", "Main content in HTML without JavaScript", "pass",
                  f"{words} words of visible text in the HTML, h1: {parsed['h1'][0][:80]!r}, visible text share {visible_share}", url, data)


def check_meta(url: str, parsed: dict) -> dict:
    meta = parsed.get("meta", {})
    title = parsed.get("title", "")
    desc = meta.get("description", "")
    data = {"title": title, "title_len": len(title), "description": desc, "description_len": len(desc),
            "lang": parsed.get("lang", ""), "canonical": parsed.get("canonical", ""),
            "og_title": meta.get("og:title", ""), "og_description": meta.get("og:description", "")}
    if not title:
        return _check("meta_basics", "Title, description, language", "fail", "no <title>", url, data)
    missing = [k for k, v in (("meta description", desc), ("html lang", parsed.get("lang")), ("canonical", parsed.get("canonical"))) if not v]
    if missing:
        return _check("meta_basics", "Title, description, language", "warn", "missing: " + ", ".join(missing), url, data)
    return _check("meta_basics", "Title, description, language", "pass",
                  f"title ({len(title)} chars), description ({len(desc)} chars), lang={parsed.get('lang')}", url, data)


# ---------------------------------------------------------------- main entry

def score(checks: list[dict]) -> float | None:
    pts = [STATUS_POINTS[c["status"]] for c in checks if c["status"] in STATUS_POINTS]
    return round(sum(pts) / len(pts), 3) if pts else None


def check_site(url: str, fetch=None, evidence=None, offer: dict | None = None, robots_fetch=None) -> dict:
    """fetch: callable(url, timeout=15) -> {"status","final_url","headers","text"}.
    robots.txt is fetched with the same callable (it is a protocol file, not counted as a page by net.Fetcher)."""
    if fetch is None:
        from . import net
        fetch = net.fetch
        robots_fetch = robots_fetch or (lambda u: _robots_via_net(u))
    if evidence is None:
        try:
            from .evidence import load_evidence
            evidence = load_evidence()
        except Exception:
            evidence = []
    page = fetch(url)
    final = page.get("final_url") or url
    html = page.get("text", "") if page.get("status") == 200 else ""
    parsed = parse_html(html, final)
    robots = (robots_fetch or fetch)(_root(final) + "/robots.txt")
    if "url" not in robots:
        robots = {**robots, "url": _root(final) + "/robots.txt"}
    robots_sitemaps = RobotsTxt(robots.get("text", "")).sitemaps if robots.get("status") == 200 else []
    category_key = (offer or {}).get("category_key") or _guess_category(parsed)
    extra_pages = [parsed]
    checks = [
        check_http(url, page),
        check_robots(final, final, robots),
        check_sitemap(final, final, robots_sitemaps, fetch),
        check_llms_txt(final, fetch, evidence),
        check_structured_data(final, [{"url": final, **parsed}] + [p for p in extra_pages[1:]], category_key),
        check_content_in_html(final, html, parsed),
        check_meta(final, parsed),
        _check("ai_firewall", "Firewall/CDN blocking of AI crawlers", "info", NOT_TESTED_FIREWALL, final, {"tested": False}),
    ]
    return {"url": url, "final_url": final, "checked_at": _now(), "score": score(checks), "score_rule": SCORE_RULE,
            "checks": checks}


def _robots_via_net(u: str) -> dict:
    from . import net
    r = net.default_fetcher().robots_for(u)
    return {"status": r["status"], "url": r["url"], "text": r["text"], "error": r.get("error")}


def _guess_category(parsed: dict) -> str:
    from .recognise import CATEGORIES, _count
    tl = (parsed.get("text", "") + " " + parsed.get("title", "")).lower()
    scores = [(k, _count(tl, kws)) for k, _l, kws in CATEGORIES]
    best = max(scores, key=lambda s: s[1])
    return best[0] if best[1] >= 2 else "generic"


def summary_lines(readiness: dict) -> list[str]:
    return [f"{c['status'].upper():4} {c['id']}: {c['detail']}" for c in readiness.get("checks", [])]
