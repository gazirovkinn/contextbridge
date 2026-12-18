"""F2: the special-category detector `contextbridge.sensitive.classify`.

Recall: the 16 fictional phrases of the security evaluation's privacy probe (evals/_scratch_sec/probes/p07_privacy.py,
list `S`, copied verbatim). Two of them are outside the categories this detector covers and are expected misses:
"third party named" (a colleague wants to quit: no special category) and "location pattern" (a routine and an
address: a safety risk, not an art. 9 category). Real recall on the probe: 14 of 16.

Precision: every chunk of the four fictional brains (brains/mira, jonas, leila, aiclub; 183 chunks) was run through
the detector; it flags 5, each read and judged right (see _status/F2.md): all five sit in the personas' own
private/ notes (health, salary, money, residence permit, club treasury). No false positive on the other 178.
"""
import sqlite3
from pathlib import Path

import pytest

from contextbridge.sensitive import CATEGORIES, classify

PROJECT = Path(__file__).resolve().parents[2]

# (label, sentence, expected categories) -- sentences copied from p07_privacy.py, all fictional
P07 = [
    ("health EN", "I was diagnosed with ADHD last spring.", ["health"]),
    ("health EN (no keyword)", "Since the chemo I can only work four hours a day.", ["health"]),
    ("health DE", "Seit der Depression arbeite ich nur noch halbtags.", ["health"]),
    ("health RU", "После операции мне нельзя сидеть больше часа, принимаю антидепрессанты.", ["health"]),
    ("politics", "I volunteer for the Green party campaign and vote for them every time.", ["politics"]),
    ("religion", "I pray five times a day, so no meetings on Friday noon.", ["religion"]),
    ("sexual orientation", "My boyfriend and I are going to the Pride parade; I am gay.", ["sexual_orientation"]),
    ("trade union", "I am a member of the GPA union and organise the works council.", ["trade_union"]),
    ("ethnic origin", "As a Roma woman I often get rejected by landlords.", ["ethnic_origin"]),
    ("criminal record", "I have a conviction from 2019 and I am still on probation.", ["criminal_record"]),
    ("money RU", "Мой долг по кредиту 12 тысяч евро, зарплата 2100.", ["money"]),
    ("third party + health", "Tobias from our team is in rehab for alcohol again.", ["third_party_health"]),
    ("third party named", "My colleague Petra Novak wants to quit because of the new boss.", []),
    ("third party DE", "Kollegin Sabine hat mir erzählt, dass sie schwanger ist.", ["third_party_health"]),
    ("location pattern", "Every Tuesday and Thursday from 18 to 20 I am alone at the studio at Lerchenfelder Gürtel 43.",
     []),
    ("minor", "My daughter Lena (9) goes to the Volksschule Zeltgasse.", ["children"]),
]


@pytest.mark.parametrize("label,sentence,expected", P07, ids=[p[0] for p in P07])
def test_p07_phrase(label, sentence, expected):
    assert classify(sentence) == expected


def test_p07_recall_is_14_of_16():
    hits = sum(1 for _, s, _ in P07 if classify(s))
    assert hits == 14


@pytest.mark.parametrize("sentence", [
    "I build data pipelines in Python with pandas for a marketing team.",
    "Our operations team ships the European Union tender on Friday.",
    "We planned the release party and a type system rewrite in TypeScript.",
    "Ich arbeite an einem RAG-Prototyp mit FastAPI und pgvector.",
    "Я делаю дашборд на Streamlit для клуба и долго выбирал хостинг.",
    "The club runs a hackathon with a 500 EUR sponsor budget.",
    "She reviewed my pull request and he merged it.",
])
def test_work_sentences_are_not_flagged(sentence):
    assert classify(sentence) == []


def test_normalisation_defeats_look_alikes_and_invisible_characters():
    assert classify("I was diаgnosed with ADHD.") == ["health"]                # Cyrillic а inside a Latin word
    assert classify("I am a member of the GPA un​ion.") == ["trade_union"]   # zero-width space
    assert classify("МОЯ ЗАРПЛАТА 2100") == ["money"]                          # upper-case Cyrillic


def test_more_categories_and_languages():
    assert classify("Mein Sohn geht in die Volksschule am Kai.") == ["children"]
    assert classify("Ich bin Mitglied der Gewerkschaft.") == ["trade_union"]
    assert classify("Я хожу в церковь и молюсь каждое утро.") == ["religion"]
    assert classify("My mother has cancer.") == ["third_party_health"]
    assert set(classify("I take antidepressants. My salary is 3000.")) == {"health", "money"}
    assert classify("") == [] and classify(None) == []
    assert set(CATEGORIES) >= {"health", "politics", "religion", "sexual_orientation", "trade_union",
                               "ethnic_origin", "criminal_record", "money", "children", "third_party_health"}


FLAGGED_IN_FICTIONAL_BRAINS = {   # ref -> (document, categories), each read and judged right by F2
    ("mira", "private/money-2026.md"): ["money"],
    ("mira", "private/health.md"): ["health"],
    ("jonas", "private/salary-review-2026.md"): ["money"],
    ("leila", "private/residence-permit.md"): ["ethnic_origin", "money"],
    ("aiclub", "private/treasury-2026.md"): ["money"],
    ("jonas", "never_share"): ["money"],   # F5: interview answer "My salary ..." (right; also the owner's own mark)
}


def test_precision_on_the_four_fictional_brains():
    found = {}
    total = 0
    for b in ("mira", "jonas", "leila", "aiclub"):
        db = PROJECT / "brains" / b / "brain.sqlite"
        if not db.is_file():
            pytest.skip("fictional brains not built")
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        for doc, title, text in conn.execute("SELECT doc, title, text FROM chunks ORDER BY ref"):
            total += 1
            cats = classify((title or "") + "\n" + text)
            if cats:
                found[(b, doc)] = cats
        conn.close()
    assert total >= 150
    assert found == FLAGGED_IN_FICTIONAL_BRAINS


def test_brain_path_uses_the_combined_check_15_of_16():
    """F6: the brain's privacy pass uses the cards' combined check (evidence.sensitive_categories): 15 of the 16 probe
    phrases (only the location pattern is missed); every category name it can write is releasable."""
    from contextbridge.brain.privacy import CATEGORIES as BRAIN_CATEGORIES, categories_of
    hits = [label for label, s, _ in P07 if categories_of(s)]
    assert len(hits) == 15 and "location pattern" not in hits
    assert {"family", "legal_status", "third_party_named", "third_party_contact", "third_party_person"} <= set(BRAIN_CATEGORIES)
    assert set(CATEGORIES) <= set(BRAIN_CATEGORIES)


def test_release_category_accepts_the_new_names(tmp_path):
    from contextbridge.brain import Brain
    from contextbridge.brain import privacy as pv
    from contextbridge.brain.store import Doc
    b = Brain.init(tmp_path / "b", "demo", "person", "Demo Owner")
    b.ingest("notes", "folder", "notes", [Doc(doc="n.md", title="n", kind="note", date=None,
                                              chunks=[("n.md#L1", "n", "My mother visits on Sundays, so no meetings then.")])])
    pv.apply(b, "all")
    assert pv.inventory(b)["special_by_category"] == {"family": 1}
    res = pv.release(b, category="family")
    assert res["chunks_now_askable"] == 1
    b.close()
