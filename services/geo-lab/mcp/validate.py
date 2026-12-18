"""Small validator for the subset of JSON Schema the geo-lab tool schemas use (standard library only).

Supported keywords: type (object, string, number, integer, array, boolean, null), properties, required,
additionalProperties (false), enum, const, minLength, maxLength, pattern, minItems, maxItems, items,
minimum, maximum. Anything else in a schema is ignored. Errors are (path, message) pairs; messages never echo
the offending value (it may be 100 KB or hostile), only its type and length.

URL arguments (SEC, S-B1, finding 2 / probe q04b): a string property named `url` or ending in `_url`, or any
string with `"format": "public-url"` or `"uri"`, must be a public http(s) URL on port 80 or 443: no loopback,
private, link-local or other non-public address (any IPv4 spelling, IPv6 forms included), no local names, no
user info. The check is geolab.net.check_public_url, the same guard the page fetcher uses. Names are resolved
with URL_RESOLVER; under GEOLAB_NO_LIVE=1 (tests) only an injected resolver is used, so tests never do DNS.
The fetcher checks again on every hop at fetch time (DNS may change between validation and fetch).
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "boolean": lambda v: isinstance(v, bool),
    "null": lambda v: v is None,
}
MAX_ERRORS = 10
URL_FORMATS = ("public-url", "uri", "url")
URL_RESOLVER = None   # None: socket.getaddrinfo when live, no resolution under GEOLAB_NO_LIVE=1


def _is_url_field(s: dict, path: str) -> bool:
    if s.get("format") in URL_FORMATS:
        return True
    name = path.rsplit(".", 1)[-1].split("[", 1)[0]
    return name == "url" or name.endswith("_url")


def url_problem(value: str):
    """None if the URL may be audited, else a short reason that does not echo the URL."""
    try:
        from geolab.net import check_public_url
    except ImportError:
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from geolab.net import check_public_url
    resolve = URL_RESOLVER is not None or os.environ.get("GEOLAB_NO_LIVE") != "1"
    ok, why = check_public_url(value, resolve=resolve, resolver=URL_RESOLVER)
    if ok:
        return None
    if why.startswith("resolve_failed") and not resolve:
        return None
    kind = why.split(":", 1)[0]
    label = re.search(r"\(([a-z\- ()]+?)\)(?: via name|$)", why)
    detail = label.group(1) if label else (why.split(":", 1)[1].strip()[:20] if ":" in why and kind in (
        "port_not_allowed", "scheme_not_allowed") else "")
    return f"URL not allowed ({kind}{': ' + detail if detail else ''}); only public http(s) addresses on port 80 or 443"


def _describe(v) -> str:
    if isinstance(v, str):
        return f"string of length {len(v)}"
    if isinstance(v, bool):
        return "boolean"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, list):
        return f"array of {len(v)} items"
    if isinstance(v, dict):
        return "object"
    return "null" if v is None else type(v).__name__


def validate(schema: dict, value, path: str = "$") -> list:
    errs: list = []
    _walk(schema or {}, value, path, errs)
    return errs[:MAX_ERRORS]


def _walk(s: dict, v, path: str, errs: list):
    if len(errs) >= MAX_ERRORS:
        return
    t = s.get("type")
    if t is not None:
        types = t if isinstance(t, list) else [t]
        if not any(_TYPES.get(x, lambda _v: True)(v) for x in types):
            errs.append((path, f"expected {' or '.join(types)}, got {_describe(v)}"))
            return
    if "const" in s and v != s["const"]:
        errs.append((path, f"must be {s['const']!r}"))
        return
    if "enum" in s and v not in s["enum"]:
        errs.append((path, "must be one of " + ", ".join(repr(x) for x in s["enum"])))
        return
    if isinstance(v, str):
        if "maxLength" in s and len(v) > s["maxLength"]:
            errs.append((path, f"longer than {s['maxLength']} characters ({len(v)})"))
            return
        if "minLength" in s and len(v) < s["minLength"]:
            errs.append((path, f"shorter than {s['minLength']} characters"))
            return
        if "pattern" in s and not re.search(s["pattern"], v):
            errs.append((path, f"does not match pattern {s['pattern']}"))
            return
        if _is_url_field(s, path):
            why = url_problem(v)
            if why:
                errs.append((path, why))
                return
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if "minimum" in s and v < s["minimum"]:
            errs.append((path, f"below minimum {s['minimum']}"))
        if "maximum" in s and v > s["maximum"]:
            errs.append((path, f"above maximum {s['maximum']}"))
    if isinstance(v, list):
        if "maxItems" in s and len(v) > s["maxItems"]:
            errs.append((path, f"more than {s['maxItems']} items ({len(v)})"))
            return
        if "minItems" in s and len(v) < s["minItems"]:
            errs.append((path, f"fewer than {s['minItems']} items"))
            return
        if isinstance(s.get("items"), dict):
            for i, x in enumerate(v):
                _walk(s["items"], x, f"{path}[{i}]", errs)
    if isinstance(v, dict):
        props = s.get("properties") or {}
        for k in s.get("required") or []:
            if k not in v:
                errs.append((f"{path}.{k}", "required field missing"))
        if s.get("additionalProperties") is False:
            for k in v:
                if k not in props:
                    name = k if isinstance(k, str) and len(k) <= 40 else "<long key>"
                    errs.append((f"{path}.{name}", "unknown field (additionalProperties is false)"))
        for k, sub in props.items():
            if k in v and isinstance(sub, dict):
                _walk(sub, v[k], f"{path}.{k}", errs)
