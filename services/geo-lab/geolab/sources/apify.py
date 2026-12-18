"""Apify stub with the interface of geolab.net.fetch (owner: B3).

The deck lists Apify for page text of the client, competitors and cited sources. In this round pages are
fetched by geolab.net (honest User-Agent, robots.txt, pauses). This stub keeps the slot: `fetch(url, timeout=15)`
returns the same dict shape, and raises until a real actor call is wired in by a person with an Apify token.
"""
from __future__ import annotations


class ApifyNotConfigured(RuntimeError):
    pass


def fetch(url: str, timeout: float = 15) -> dict:
    """Same return shape as net.fetch: {"status","final_url","headers","text","redirects","error"}."""
    raise ApifyNotConfigured("Apify is not wired in this round; use geolab.net.fetch")


def make_fetch(dataset_items: list[dict]):
    """Adapter for already-scraped Apify dataset items ({"url", "text"|"markdown"|"html"}) -> fetch callable.
    Lets a person run an Apify crawler outside this tool and feed its output into recognise/gaps."""
    by_url = {}
    for it in dataset_items or []:
        u = it.get("url") or it.get("loadedUrl")
        if u:
            by_url[u.rstrip("/")] = it

    def _fetch(url: str, timeout: float = 15) -> dict:
        it = by_url.get(url.rstrip("/"))
        if not it:
            return {"status": 404, "final_url": url, "headers": {}, "text": "", "redirects": [], "error": "not in dataset"}
        text = it.get("html") or it.get("text") or it.get("markdown") or ""
        return {"status": 200, "final_url": it.get("loadedUrl") or url, "headers": {"content-type": "text/html"},
                "text": text, "redirects": [], "error": None}
    return _fetch
