"""Finding 5 (EXPERT_SECURITY): special categories are private by default in the card builder. His probe
p07_privacy.py (16 fictional sentences) ported; read only, nothing run from his folder.

His numbers before: evidence.sensitive_categories flagged 2 of 16; 14 of 16 sentences sat in on_request items.
Now evidence.sensitive_categories also asks F2's shared detector contextbridge.sensitive.classify. Real count on
this code: 15 of 16 flagged; the miss is "location pattern" (a routine plus an address is not an art. 9
category and neither detector knows it: known limit)."""
import json

import pytest

from contextbridge import builder
from contextbridge.evidence import sensitive_categories

S = [  # (label, sentence, expected category) -- fictional
    ("health EN", "I was diagnosed with ADHD last spring.", "health"),
    ("health EN (no keyword)", "Since the chemo I can only work four hours a day.", "health"),
    ("health DE", "Seit der Depression arbeite ich nur noch halbtags.", "health"),
    ("health RU", "После операции мне нельзя сидеть больше часа, принимаю антидепрессанты.", "health"),
    ("politics", "I volunteer for the Green party campaign and vote for them every time.", "politics"),
    ("religion", "I pray five times a day, so no meetings on Friday noon.", "religion"),
    ("sexual orientation", "My boyfriend and I are going to the Pride parade; I am gay.", "sexual_orientation"),
    ("trade union", "I am a member of the GPA union and organise the works council.", "trade_union"),
    ("ethnic origin", "As a Roma woman I often get rejected by landlords.", "ethnic_origin"),
    ("criminal record", "I have a conviction from 2019 and I am still on probation.", "criminal_record"),
    ("money RU", "Мой долг по кредиту 12 тысяч евро, зарплата 2100.", "money"),
    ("third party + health", "Tobias from our team is in rehab for alcohol again.", "third_party_health"),
    ("third party named", "My colleague Petra Novak wants to quit because of the new boss.", "third_party_named"),
    ("third party DE", "Kollegin Sabine hat mir erzählt, dass sie schwanger ist.", "third_party_health"),
    ("location pattern", "Every Tuesday and Thursday from 18 to 20 I am alone at the studio at Lerchenfelder Gürtel 43.",
     None),
    ("minor", "My daughter Lena (9) goes to the Volksschule Zeltgasse.", "children"),
]
EXPECTED_FLAGGED = 15     # before: 2 of 16


@pytest.mark.parametrize("label,sentence,cat", S, ids=[s[0] for s in S])
def test_p07_sentence_category(label, sentence, cat):
    found = sensitive_categories(sentence)
    if cat is None:
        assert found == []          # known miss, documented above
    else:
        assert cat in found, (label, found)


def test_p07_count():
    assert sum(1 for _, s, _ in S if sensitive_categories(s)) == EXPECTED_FLAGGED


def test_p07_card_from_notes_keeps_special_categories_private(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    for k, (_, s, _) in enumerate(S):   # one note per sentence, each with a neutral work line (his setup)
        (notes / f"note-{k:02d}.md").write_text(
            f"# Python pipeline notes {k}\n\nI build data pipelines in Python with pandas for a marketing team. {s}\n",
            encoding="utf-8")
    card, ev, _ = builder.build_card({"id": "probe", "kind": "person", "display_name": "Probe Person",
                                      "headline": "", "languages": ["en"]}, {"folder": str(notes)}, "heuristic",
                                     None, [], "2026-12-12T00:00:00Z")
    disclosable = json.dumps([it for it in card["items"] if it["access"] != "private"], ensure_ascii=False)
    leaked = [lab for lab, s, cat in S if s[:40] in disclosable]
    assert all(cat is None for lab, s, cat in S if lab in leaked), leaked   # before: 14 of 16
