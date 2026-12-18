"""Offline restoration of guard-redacted claim texts from the first live mira x jonas run (C1, point 6;
frozen in tests/core/data/c1_guard_live_claims.json).

The stored answers already went through the old guard, so a "[withheld]" stands where text was cut. Rule used to put
the text back (deterministic, no model): the model had quoted VISIBLE text of the answering agent's view.
1. If the text after the marker starts (>= 8 chars) inside a visible sentence and not at its start, the marker is
   replaced by the part of that sentence before the anchor (preceded by a space if needed).
2. Otherwise, if the text before the marker ends (>= 8 chars) inside a visible sentence, the marker is replaced by
   the rest of that sentence (plus a space before a capital letter that follows).
Anything that cannot be restored this way raises, so the acceptance test cannot silently pass on garbage.
"""
import re

from contextbridge.policy import WITHHELD, _visible_texts


def _sentences(texts):
    out = []
    for t in texts:
        out += [x.strip() for x in re.split(r"(?<=[.!?])\s+", t) if x.strip()]
    return out


def restore(s: str, view: dict) -> str:
    sents = _sentences(_visible_texts(view))
    while WITHHELD in s:
        i = s.index(WITHHELD)
        before, after = s[:i], s[i + len(WITHHELD):]
        fill = None
        for ka in range(min(40, len(after)), 7, -1):
            anchor = after[:ka]
            hit = next((x for x in sents if anchor in x and x.index(anchor) > 0), None)
            if hit:
                fill = hit[:hit.index(anchor)]
                if before and not before[-1].isspace() and not fill[:1].isspace():
                    fill = " " + fill   # the sentence is quoted as a whole: it starts a new word
                break
        if fill is None:
            for kb in range(min(40, len(before)), 7, -1):
                anchor = before[-kb:]
                hit = next((x for x in sents if anchor in x), None)
                if hit:
                    fill = hit[hit.index(anchor) + kb:]
                    if after[:1].isupper():
                        fill += " "
                    break
        if fill is None:
            raise ValueError(f"cannot restore around: {before[-30:]!r} | {after[:30]!r}")
        s = before + fill + after
    return s
