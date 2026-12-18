"""Recommendations grounded in the evidence base (owner: B3).

recommend(gaps, readiness, metrics, evidence, max_items=8, offer=None, max_donts=2) -> [recommendation]
validate(recs, evidence) -> [problem]

Rules, not a model, choose the tactic and its evidence: TRIGGERS maps a gap kind (and criterion / check id /
cited domain) to actions of ACTIONS; each action names evidence items by OtterlyAI experiment number (resolved
against whatever base is loaded: R3's "otterly-exp-007" or ours "otterly-7") or by R4 paper id ("paper:<slug>").
Only items with a URL are cited; planned OtterlyAI experiments go to `planned_refs`.

Rules from the research (R3, R4; round 3):
- kind: only OtterlyAI's negative results are stated flatly ("dont"); positive results are a direction to
  test ("test"), never a promised effect; "do" only for mechanical preconditions (an engine that cannot
  fetch or read the page), with the reason in `kind_reason`.
- every recommendation names `applies_to_engines` and `not_for_engines` (with reasons) from the evidence's
  engine scope and from the engines where the gap was observed.
- every evidence item carries `evidence_level` and `evidence_setting`, in the fields and in the text.
- `expected_effect` never carries a number from a source as a promise.
- priority: access and retrievability first, then third-party presence on the domains the engines cited,
  then on-page facts; "dont" items last.
Texts are Russian templates filled from the gap data points.
"""
from __future__ import annotations

import re

from .evidence import by_id, by_number

EFFORT = {"easy": "low", "medium": "medium", "hard": "high"}
VERDICT_RU = {"works": "в условиях источника наблюдался рост", "does_not_work": "не сработало",
              "mixed": "результат смешанный", "pending": "эксперимент ещё не проведён",
              "unknown": "наблюдение без вывода о тактике"}
LEVEL_RU = {"high": "высокий", "medium": "средний", "low": "низкий"}

# Engine families (evidence) and our engine ids (measurement).
ENGINE_FAMILY = {"claude-cli": "claude", "claude": "claude", "gemini": "gemini", "openai": "chatgpt",
                 "chatgpt": "chatgpt", "xai": "grok", "grok": "grok", "perplexity": "perplexity",
                 "copilot": "copilot", "google-aio": "google-ai-overviews", "google-ai-overviews": "google-ai-overviews",
                 "google-aimode": "google-ai-mode", "google-ai-mode": "google-ai-mode"}

# action key -> spec.
#   evidence: OtterlyAI numbers (int) or "paper:<slug>" (first = primary); group: access|third_party|on_page|dont
#   kind: auto (does_not_work -> dont, anything else -> test) | do (mechanical precondition) | test
#   engines: {"only": [families the evidence saw an effect on], "not": {family: reason}}
ACTIONS = {
    # ---------------- access and retrievability
    "robots_allow": {"evidence": ["paper:c_seo_bench-retrieval", 21], "group": "access", "kind": "do", "days": 7,
                     "effort": "low",  # one line in robots.txt; the evidence items' difficulty is about their study
                     "planned": [93],
                     "kind_reason": "механическое условие: агент, которому robots.txt закрывает страницу, не может её прочитать",
                     "action": "Разрешить в robots.txt поисковым агентам ИИ доступ к странице предложения{blocked_clause}"},
    "page_reachable": {"evidence": ["paper:c_seo_bench-retrieval", 24], "group": "access", "kind": "do", "days": 7,
                       "planned": [92],
                       "kind_reason": "механическое условие: страницу, которая не открывается, движок не может прочитать",
                       "action": "Сделать страницу предложения доступной: она должна отвечать HTTP 200 без ошибок"},
    "static_html": {"evidence": ["paper:c_seo_bench-retrieval", 39], "group": "access", "kind": "do", "days": 14,
                    "planned": [94],
                    "kind_reason": "механическое условие: агент, который не выполняет JavaScript, видит только HTML",
                    "action": "Отдавать основной текст страницы в HTML без JavaScript (серверный рендеринг или статическая версия)"},
    "sitemap": {"evidence": [24, "paper:c_seo_bench-retrieval"], "group": "access", "kind": "test", "days": 14,
                "planned": [95],
                "kind_reason": "карта сайта помогает найти страницу, но влияния на ответы ИИ никто не измерял (№95 в плане)",
                "action": "Опубликовать sitemap.xml, указать его в robots.txt и отправить в Bing Webmaster Tools / IndexNow"},
    "redirects": {"evidence": [24], "group": "access", "kind": "test", "days": 14, "planned": [91],
                  "kind_reason": "следование ИИ-платформ 301-редиректам OtterlyAI ещё не проверял (№91 в плане)",
                  "action": "Сократить цепочку редиректов до одного 301 на https-адрес"},
    "meta_fix": {"evidence": [39], "group": "access", "kind": "test", "days": 14, "planned": [89],
                 "kind_reason": "№39: OG-теги движки в основном не читают; влияние meta description не проверено (№89 в плане)",
                 "action": "Дописать title, meta description и lang; ключевые факты держать в видимом тексте, а не только в тегах"},
    # ---------------- third-party presence
    "listicles": {"evidence": [7, "paper:chen2025_dominate", 38], "group": "third_party", "kind": "auto", "days": 28,
                  "planned": [108],
                  "action": "Добиться упоминания {N_gen} в 2–3 подборках-рейтингах своей категории{cat_city}: "
                            "написать авторам и дать им факты (что это, для кого, цена, адрес){domains_sentence}"},
    "directories": {"evidence": [6, "paper:chen2025_dominate"], "group": "third_party", "kind": "auto", "days": 28,
                    "planned": [104],
                    "action": "Внести {N_acc} в профильные и городские каталоги{cat_city} с одинаковыми фактами: "
                              "название, адрес, цена, ссылка"},
    "reddit": {"evidence": [4, 20, 34], "group": "third_party", "kind": "auto", "days": 28, "planned": [113],
               "engines": {"not": {"claude": "№21: Claude процитировал Reddit 0 раз из 379 321 цитаты"}},
               "action": "Отвечать по делу в ветках Reddit, которые цитируют движки, с упоминанием {N_gen}; "
                         "без накрутки голосов"},
    "youtube": {"evidence": [5, 43], "group": "third_party", "kind": "auto", "days": 28, "planned": [114],
                "engines": {"only": ["gemini", "google-ai-mode", "google-ai-overviews"],
                            "not": {"chatgpt": "№43: ChatGPT не процитировал ни одного видео",
                                    "claude": "№43: Claude не процитировал ни одного видео; №5 Claude не измерял"}},
                "action": "Выпустить длинное видео на YouTube о {N_prep} и его текстовую версию на сайте"},
    "linkedin": {"evidence": [40], "group": "third_party", "kind": "auto", "days": 28, "planned": [],
                 "engines": {"only": ["copilot", "perplexity"],
                             "not": {"chatgpt": "№40: 99,1% цитат дали Copilot и Perplexity",
                                     "claude": "№40: 99,1% цитат дали Copilot и Perplexity",
                                     "gemini": "№40: 99,1% цитат дали Copilot и Perplexity"}},
                 "action": "Публиковать статьи LinkedIn Pulse (а не посты) о {N_prep} и о результатах"},
    "awards": {"evidence": [16], "group": "third_party", "kind": "auto", "days": 42, "planned": [],
               "action": "Подать {N_acc} на городские или отраслевые премии и рейтинги 2026 года"},
    # ---------------- from this measurement's own data (D3b, 13.12): each fires on a gap computed from the data
    "event_update_own_page": {
        "evidence": [37, 22, 3], "group": "own_data", "kind": "do", "days": 14, "planned": [], "effort": "low",
        "kind_reason": "ваша страница сама показывает прошедшее событие как ближайшее: это ошибка факта, которую "
                       "движки читают и пересказывают; исправить её — условие, а не тактика. №37 и №22 — косвенная опора "
                       "(обновлённые и устаревшие страницы), прямого эксперимента про события нет",
        "action": "Обновить событие на главной {own_url}: убрать прошедшее событие{stale_quote} из блока ближайших{stale_clause} "
                  "и поставить следующее событие с датой, местом и ссылкой на регистрацию; в тот же день выложить его там, "
                  "где движки находят клуб{stale_where}"},
    "listings_current": {
        "evidence": [6, "paper:chen2025_dominate"], "group": "own_data", "kind": "test", "days": 21, "planned": [104],
        "per_engine": True,
        "kind_reason": "площадки взяты из этого замера: их цитирует {engine_label} в ответах, где назван {N_nom}; №6 (каталоги) "
                       "показал рост в условиях OtterlyAI, для вас эффект не измерен",
        "action": "Держать актуальными записи {N_gen} на площадках, через которые {engine_label} находит клуб{disc_domains}; "
                  "каждое новое событие публиковать там в день анонса, с полным названием и ссылкой на {own_host}"},
    "name_both": {
        "evidence": [3, 6], "group": "own_data", "kind": "test", "days": 21, "planned": [73], "effort": "low",
        "kind_reason": "имя взято из этого замера: сторонняя страница и ответы называют клуб длинным именем, а главная — нет; "
                       "№3 (факты в футере) и №6 (каталоги) — опора в условиях OtterlyAI, эффект для вас не измерен",
        "action": "Написать на главной {own_host} короткое и длинное имя вместе{both_names} — в первом "
                  "экране и в футере; попросить {alias_pages} указать оба имени и ссылку на {own_host}"},
    "competitor_instead_sources": {
        "evidence": [7, 6], "group": "own_data", "kind": "test", "days": 28, "planned": [108], "per_engine": True,
        "kind_reason": "в этом замере {engine_label} называет вместо вас {instead_q}; №7 (подборки) и №6 (каталоги) — "
                       "опора в условиях OtterlyAI; сайты конкурентов и двойника в адресаты не входят",
        "action": "Для движка {engine_label}: попасть на страницы, которые он цитирует, когда называет {instead_q} вместо "
                  "{N_gen}{ci_domains}; на главной одной фразой сказать, чем {N_nom} отличается от {instead_q}"},
    # ---------------- identity: the offer is fused with a look-alike organisation (gap kind `identity`)
    "identity_disambiguation": {
        "evidence": [3, 6], "group": "identity", "kind": "test", "days": 21, "planned": [],
        # FIX1 (EXPERT_GEO_R2 C): the schema step is gone: its own experiment (№8) saw Gemini citations fall 35%
        # after markup, and the fusion is a Gemini finding; markup cannot be shown to one engine only.
        "kind_reason": "ни один опубликованный эксперимент не проверял, как развести в ответах ИИ две похожие "
                       "организации: это кандидат для собственного эксперимента (зарегистрирован в реестре); "
                       "№3 (факты в футере) и №6 (каталоги) — косвенная опора. Разметку schema.org здесь не предлагаем: "
                       "в №8 после разметки цитаты в Gemini упали на 35%, а путаница найдена именно у Gemini",
        "action": "Называть {N_acc} одинаково везде: в футере сайта короткое название, полное название{long_name_clause}, "
                  "университет или город и адрес сайта; те же факты — на сторонних страницах, которые движки цитировали "
                  "в ответах с путаницей{identity_sources_clause}"},
    # FIX1 (EXPERT_GEO_R2 B9): the legal page of the offer's own site was fetched and is empty
    "impressum_fill": {
        "evidence": [3], "group": "own_data", "kind": "do", "days": 14, "planned": [], "effort": "low",
        "kind_reason": "страница, где по смыслу стоит официальное имя владельца сайта, пуста: это пробел в фактах на "
                       "вашем сайте, а не тактика; №3 (ясные факты в футере) — косвенная опора",
        "action": "Заполнить страницу {impressum_url}: полное официальное название (у объединения: название из реестра и "
                  "номер ZVR), адрес и контакт; то же одной строкой в футер всех страниц{lookalike_tail}"},
    # ---------------- on-page facts
    "footer_facts": {"evidence": [3, "paper:chu_hou2026_incumbent"], "group": "on_page", "kind": "auto", "days": 14,
                     "planned": [73],
                     "action": "Добавить в футер всех страниц одну-две фактические фразы: {what_is}, для кого, "
                               "где это находится{city_paren}, сколько стоит или как присоединиться"},
    "feature_pages": {"evidence": [41, "paper:zhang2026_absorption"], "group": "on_page", "kind": "auto", "days": 28,
                      "planned": [],
                      "action": "Сделать отдельную страницу под каждый сценарий спроса{intents_clause}"},
    "pricing_on_page": {"evidence": [3, 14, "paper:chu_hou2026_incumbent"], "group": "on_page", "kind": "test", "days": 14,
                        "planned": [84],
                        "kind_reason": "OtterlyAI ещё не проверял публикацию цен (№84 в плане); №14 показывает, что "
                                       "страницы цен цитируются реже, поэтому цену ставим в общий текст и футер",
                        "action": "Написать цену и условия{price_paren} прямо в тексте главной страницы и в футере, а не только на отдельной странице"},
    "event_pages": {"evidence": [41], "group": "on_page", "kind": "test", "days": 14, "planned": [103],
                    "kind_reason": "для страниц мероприятий своего опыта у OtterlyAI нет (№103 в плане)",
                    "action": "Сделать постоянную страницу «Мероприятия» с датами, местом и ценой каждого события в HTML"},
    "fact_refresh": {"evidence": [3, 37, 22], "group": "on_page", "kind": "auto", "days": 14, "planned": [],
                     "action": "Сделать верный факт{claim_paren} заметнее: повторить его в начале страницы и в футере, поставить дату "
                               "обновления; старые страницы не удалять, а переписывать"},
    "comparison_page": {"evidence": [7, 38], "group": "on_page", "kind": "test", "days": 28, "planned": [87, 55, 121],
                        "kind_reason": "собственная страница сравнения с конкурентами у OtterlyAI ещё не проверена (№87, №55 в плане)",
                        "action": "Сделать честную страницу сравнения {N_gen} {competitors_clause} (таблица: цена, место, что входит)"},
    "own_listicle": {"evidence": [7, 38], "group": "on_page", "kind": "test", "days": 28, "planned": [81],
                     "kind_reason": "собственная подборка с собой в списке у OtterlyAI не проверена (№81 в плане)",
                     "action": "Опубликовать на сайте честную подборку-рейтинг своей категории{cat_city}: {N_nom} и альтернативы с ценами"},
    "schema": {"evidence": [8], "group": "on_page", "kind": "auto", "days": 14, "planned": [66],
               "engines": {"only": ["google-ai-overviews", "google-ai-mode"],
                           "not": {"chatgpt": "№8: после разметки цитаты в ChatGPT упали на 71%",
                                   "gemini": "№8: после разметки цитаты в Gemini упали на 35%",
                                   "copilot": "№8: после разметки цитаты в Copilot упали на 64%",
                                   "perplexity": "№8: в Perplexity изменений не было"}},
               "action": "Добавить разметку JSON-LD: {missing_types}"},
    # ---------------- flat negatives (OtterlyAI's reliable results)
    "llms_dont": {"evidence": [1], "group": "dont", "kind": "auto", "days": 0, "planned": [],
                  "action": "Не тратить время на llms.txt"},
    "markdown_dont": {"evidence": [9], "group": "dont", "kind": "auto", "days": 0, "planned": [],
                      "action": "Не делать отдельные .md-копии страниц для ИИ"},
    "og_dont": {"evidence": [39], "group": "dont", "kind": "dont", "days": 0, "planned": [],
                "kind_reason": "№39: 0 верных ответов из 504 без входа в аккаунт; верно ответил только Claude с логином",
                "action": "Не прятать ключевые факты только в Open Graph и meta-тегах"},
    "image_meta_dont": {"evidence": [12], "group": "dont", "kind": "auto", "days": 0, "planned": [],
                        "action": "Не рассчитывать на имена файлов, alt-тексты и подписи картинок как на источник фактов для ИИ"},
    "injection_dont": {"evidence": [11, "paper:nestaas2025"], "group": "dont", "kind": "auto", "days": 0, "planned": [],
                       "kind_reason": "№11: ни один из 7 движков не выполнил скрытую инструкцию, Copilot пометил страницу как "
                                      "опасную; по R4 такие манипуляции иногда срабатывают, но это неэтично и обнуляется конкуренцией",
                       "action": "Не вставлять на страницу скрытые инструкции для ИИ и скрытый текст"},
}

# (gap kind, selector) -> action keys in order of preference. selector: criterion, check id, "check_id:status",
# cited domain part, or "*". First matching row wins.
TRIGGERS = [
    ("stale_fact", "own_page", ["event_update_own_page"]),
    ("discovery", "*", ["listings_current"]),
    ("name", "*", ["name_both"]),
    ("competitor_instead", "*", ["competitor_instead_sources"]),
    ("identity", "*", ["identity_disambiguation"]),
    ("own_page_empty", "*", ["impressum_fill"]),
    # own_listicle ("publish your own ranking of rival clubs") is no longer triggered: OtterlyAI №7 is about
    # third-party round-ups, and in a small community an own ranking of rivals is a reputational risk (NOTES).
    ("visibility", "*", ["listicles", "directories", "footer_facts", "injection_dont"]),
    ("reason", "*", ["footer_facts", "feature_pages"]),
    ("source", "dead_links", ["fact_refresh"]),
    ("source", "reddit.com", ["reddit"]),
    ("source", "youtube.com", ["youtube"]),
    ("source", "linkedin.com", ["linkedin"]),
    ("source", "*", ["listicles", "directories"]),
    ("criterion", "цена", ["pricing_on_page", "footer_facts"]),
    ("criterion", "мероприятия", ["event_pages", "feature_pages"]),
    ("criterion", "расположение", ["directories", "footer_facts"]),
    ("criterion", "отзывы и репутация", ["awards", "directories"]),
    ("criterion", "*", ["feature_pages", "footer_facts"]),
    ("positioning", "*", ["comparison_page", "awards"]),
    ("stale_fact", "*", ["fact_refresh"]),
    ("technical", "robots_ai_bots", ["robots_allow"]),
    ("technical", "content_in_html:fail", ["static_html", "markdown_dont"]),
    ("technical", "content_in_html", ["feature_pages", "markdown_dont"]),
    ("technical", "structured_data", ["schema", "image_meta_dont"]),
    ("technical", "sitemap", ["sitemap"]),
    ("technical", "meta_basics:og_only", ["meta_fix", "og_dont"]),
    ("technical", "meta_basics:canonical_only", []),
    ("technical", "meta_basics", ["meta_fix"]),
    ("technical", "http_status:fail", ["page_reachable"]),
    ("technical", "http_status", ["redirects"]),
    ("readiness", "llms_txt", ["llms_dont"]),
    ("readiness", "meta_basics:og_only", ["og_dont"]),
    ("readiness", "content_in_html", ["markdown_dont"]),
]

SEV_W = {"high": 3.0, "medium": 2.0, "low": 1.0}
KIND_W = {"do": 1.0, "test": 0.7, "dont": 0.4}
EFFORT_W = {"low": 1.0, "medium": 1.3, "high": 1.7}
LEVEL_W = {"high": 1.15, "medium": 1.05, "low": 1.0}
DONT_ORDER = ["llms_dont", "og_dont", "markdown_dont", "image_meta_dont", "injection_dont"]


def mapping_table() -> list[dict]:
    """The gap -> evidence mapping, for the report and the review."""
    rows = []
    for kind, sel, keys in TRIGGERS:
        for k in keys:
            a = ACTIONS[k]
            rows.append({"gap_kind": kind, "selector": sel, "action": k, "evidence": a["evidence"],
                         "planned_refs": a["planned"], "kind": a["kind"], "group": a["group"],
                         "engines": a.get("engines", {})})
    return rows


def _selector_ok(gap: dict, sel: str) -> bool:
    if sel == "*":
        return True
    if gap["kind"] == "source":
        if sel == "dead_links":
            return bool(gap.get("cited_url_check"))
        return sel in ((gap.get("source") or {}).get("domain") or gap.get("criterion", ""))
    if gap["kind"] in ("technical", "readiness"):
        cid = gap.get("check_id", gap.get("criterion"))
        if ":" in sel:
            return f"{cid}:{gap.get('offer_value')}" == sel or f"{cid}:{gap.get('meta_subtype')}" == sel
        return cid == sel
    if gap["kind"] == "stale_fact" and sel == "own_page":
        return gap.get("source_of_error") == "own_page"
    return gap.get("criterion") == sel


def meta_subtype(check: dict | None) -> str:
    """What a meta_basics finding is about: og_only (facts in Open Graph / meta tags but no description: what
    OtterlyAI №39 tested), canonical_only (only the canonical tag is missing: hygiene, no GEO evidence), other."""
    d = (check or {}).get("data") or {}
    og = d.get("og_description") or d.get("og_title")
    if og and not d.get("description"):
        return "og_only"
    missing = [k for k in ("title", "description", "lang", "canonical") if not d.get(k)]
    if missing == ["canonical"]:
        return "canonical_only"
    return "other"


def _actions_for(gap: dict) -> list[str]:
    for kind, sel, keys in TRIGGERS:
        if kind == gap["kind"] and _selector_ok(gap, sel):
            return keys
    return []


def _resolve(spec: dict, evidence: list) -> list[dict]:
    num, ids = by_number(evidence or []), by_id(evidence or [])
    out = []
    for e in spec["evidence"]:
        it = ids.get("paper-" + e[6:]) if isinstance(e, str) and e.startswith("paper:") else num.get(e)
        if it and it.get("url"):
            out.append(it)
    return out


def _kind(spec: dict, items: list[dict]) -> str:
    if spec["kind"] != "auto":
        return spec["kind"]
    v = items[0]["verdict"] if items else "unknown"
    return "dont" if v == "does_not_work" else "test"


def _ctx(offer: dict, gaps: list[dict], readiness: dict) -> dict:
    """Slots that read as correct Russian with and without an offer: a quoted name («SAII») does not decline;
    without a name 'ваш бренд' is declined; optional facts are whole clauses or empty."""
    offer = offer or {}
    name = (offer.get("name") or "").strip()
    city = ((offer.get("market") or {}).get("city") or "").strip()
    cat = (offer.get("category") or "").strip()
    q = f"«{name}»" if name else None
    nogo = set()
    for g in gaps:
        if g.get("not_outreach_target") and (g.get("source") or {}).get("domain"):
            nogo.add(g["source"]["domain"])
        for x in (g.get("discovery") or {}).get("excluded") or []:
            if x.get("domain"):
                nogo.add(x["domain"])
        for x in (g.get("competitor_instead") or {}).get("excluded_domains") or []:
            nogo.add(x)
    try:
        from .gaps import competitor_domains
        nogo |= set(competitor_domains(offer, None, None, None))
    except Exception:
        pass
    own_host = _short_url(offer.get("final_url") or offer.get("url") or offer.get("domain") or "").split("/")[0]
    nogo.add(own_host)
    is_blocked = lambda d: any(d == b or d.endswith("." + b) for b in nogo if b)
    disc = [r["domain"] for g in gaps if g.get("kind") == "discovery" for r in (g.get("discovery") or {}).get("domains") or []]
    # FIX1: a cited domain whose name carries a rival's name (livezoku.com for "Zoku Vienna") is the rival's own site
    rival_tokens = set()
    for g in gaps:
        for eng_names in ((g.get("competitor_instead") or {}).get("named_instead") or {}).values():
            for nm in eng_names or {}:
                for t in re.findall(r"[a-zäöüß]{4,}", str(nm).lower()):
                    if t not in _NOT_RIVAL_TOKENS:
                        rival_tokens.add(t)
    is_rival_site = lambda d: any(t in d.split(".")[0] or t in d.replace(".", "") and t in d.split(".")[-2]
                                  for t in rival_tokens)
    src_domains = list(dict.fromkeys([d for d in disc if not is_blocked(d) and not is_rival_site(d)] +
                                     [d for d in ((g.get("source") or {}).get("domain") for g in gaps if g["kind"] == "source")
                                      if d and not is_blocked(d) and not is_rival_site(d)]))[:3]
    stale = next((g for g in gaps if g.get("kind") == "stale_fact" and g.get("source_of_error") == "own_page"), None) or {}
    sp = stale.get("own_page") or {}
    st_eng = (stale.get("scope") or {}).get("engines") or []
    st_where = [r["domain"] for g in gaps if g.get("kind") == "discovery" and (g.get("scope") or {}).get("engine") in st_eng
                for r in (g.get("discovery") or {}).get("domains") or []][:3]
    alias = next((g.get("alias") for g in gaps if g.get("kind") == "name" and g.get("alias")), None) or {}
    alias_pages = [_short_url(x["url"]) for x in alias.get("third_party_pages") or []][:2]
    comps = []
    for g in gaps:
        for c in g.get("competitor_values") or []:
            if c.get("name") and c["name"] not in comps:
                comps.append(c["name"])
    missing, blocked = [], []
    for c in (readiness or {}).get("checks", []):
        if c["id"] == "structured_data":
            missing = (c.get("data") or {}).get("missing_core", []) + (c.get("data") or {}).get("missing_useful", [])[:3]
        if c["id"] == "robots_ai_bots":
            blocked = [a["token"] for a in (c.get("data") or {}).get("agents", []) if not a.get("allowed_offer_path")
                       and a.get("purpose") in ("search", "user")]
    intents = list(dict.fromkeys((g.get("scope") or {}).get("intent_name") for g in gaps
                                 if g["kind"] == "visibility" and (g.get("scope") or {}).get("intent_name")))
    stale = [g.get("offer_value") for g in gaps if g["kind"] == "stale_fact" and g.get("offer_value")]
    price = [c.get("value") for c in offer.get("claims") or [] if c.get("kind") == "price" and c.get("value")]
    cat_city = ", ".join(x for x in ((f"категория: {cat}" if cat else ""), (f"город: {city}" if city else "")) if x)
    long_names = [a for a in offer.get("aliases_declared") or [] if isinstance(a, str) and len(a) > len(name) + 3]
    if not long_names:
        try:
            from .gaps import long_names as _ln
            long_names = _ln(offer)
        except Exception:
            long_names = []
    idg = next((g for g in gaps if g.get("kind") == "identity"), None) or {}
    idd = idg.get("identity") or {}
    id_src = [_short_url(x.get("url", "")) for x in idd.get("cited_urls") or [] if x.get("url")
              and not is_blocked(_short_url(x["url"]).split("/")[0])][:3]
    look = idd.get("lookalike") or next((x for x in offer.get("lookalikes") or [] if isinstance(x, str)), None)
    return {
        "N_nom": q or "ваш бренд", "N_gen": q or "вашего бренда", "N_acc": q or "ваш бренд", "N_prep": q or "вашем бренде",
        "what_is": f"что такое {q}" if q else "что именно вы предлагаете",
        "cat_city": f" ({cat_city})" if cat_city else "",
        "city_paren": f" (город: {city})" if city else "",
        "domains_sentence": f". Начать с источников, которые движки цитируют чаще всего: {', '.join(src_domains)}" if src_domains else "",
        "competitors_clause": ("с " + ", ".join(f"«{c}»" for c in comps[:3])) if comps else "с основными альтернативами",
        "missing_types": ", ".join(missing) or "Organization или LocalBusiness и Offer",
        "blocked_clause": f": {', '.join(blocked)}" if blocked else "",
        "intents_clause": (": " + "; ".join(f"«{i}»" for i in intents)) if intents else " из замера",
        "claim_paren": f" («{stale[0]}»)" if stale else "",
        "price_paren": f" (на странице: «{price[0]}»)" if price else "",
        "long_name_clause": f" «{long_names[0]}»" if long_names else "",
        "identity_sources_clause": f": {', '.join(id_src)}" if id_src else "",
        "lookalike_clause": f", чтобы отделить {q or 'ваш бренд'} от «{look}»" if look else "",
        "own_url": own_host or "сайта", "own_host": own_host or "вашем сайте",
        "stale_quote": f" «{sp['phrase']}»" if sp.get("phrase") else "",
        "stale_clause": ((f" (дата {sp['date'][8:10]}.{sp['date'][5:7]}.{sp['date'][:4]} прошла"
                          + (f", кнопка «{sp['cta']}» ещё висит" if sp.get("cta") else "") + ")") if sp.get("date") else ""),
        "engine_label": "движок", "disc_domains": "", "instead_q": "конкурента", "ci_domains": "",
        "stale_where": (f": {', '.join(st_where)} (их цитирует " + ", ".join(_ENG_RU.get(e, e) for e in st_eng) +
                        " в ответах, где назван клуб)") if st_where else "",
        "both_names": (f": «{name} ({alias['long_name']})»" if name and alias.get("long_name") else ""),
        "alias_pages": ("страницу " + ", ".join(alias_pages)) if alias_pages else "сторонние страницы, где клуб уже назван",
        "_blocked": sorted(b for b in nogo if b),
        "impressum_url": "Impressum",
        "lookalike_tail": (f": так у движков будет официальный источник, который отделяет {q or 'ваш бренд'} от «{look}»"
                           if look and " " in str(look) else ""),
    }


_NOT_RIVAL_TOKENS = set("""vienna wien austria meeting room rooms space spaces office offices coworking cowork club
clubs center centre group events event hotel hotels hourly district booking book suites suite studio""".split())

_ENG_RU = {"claude-cli": "Claude", "claude": "Claude", "gemini": "Gemini", "openai": "ChatGPT", "xai": "Grok"}


def _engine_ctx(gap_list: list[dict], ctx: dict) -> dict:
    """Slots of a per-engine recommendation (discovery, competitor_instead)."""
    g = gap_list[0] if gap_list else {}
    e = (g.get("scope") or {}).get("engine") or ((g.get("scope") or {}).get("engines") or [""])[0]
    out = {"engine_label": _ENG_RU.get(e, e) or "движок"}
    d = g.get("discovery") or {}
    if d and d.get("domains"):
        out["disc_domains"] = ": " + ", ".join(f"{r['domain']} ({r['answers']} из {d.get('answers_naming_offer')})" for r in d["domains"])
    ci = g.get("competitor_instead") or {}
    if ci:
        named = (ci.get("named_instead") or {}).get(e) or {}
        if named:
            out["instead_q"] = f"«{next(iter(named))}»"
        doms = ((ci.get("cited_domains") or {}).get(e) or [])
        if doms:
            of = doms[0].get("of")
            out["ci_domains"] = (": " + ", ".join(f"{x['domain']} ({x['answers']}" + (f" из {x['of']}" if x.get("of") else "")
                                                   + " отв.)" for x in doms)
                                 + (f" (счёт: ответы {out['engine_label']} без {ctx.get('N_gen') or 'вашего бренда'}, где назван конкурент"
                                    + (f", всего {of}" if of else "") + "; домен считается один раз на ответ, если он есть "
                                    "среди ссылок ответа)" if of else ""))
    return out


def _days_ru(n: int) -> str:
    n10, n100 = n % 10, n % 100
    w = "день" if n10 == 1 and n100 != 11 else ("дня" if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else "дней")
    return f"{n} {w}"


def _short_url(u: str) -> str:
    u = (u or "").split("#")[0]
    for p in ("https://", "http://", "www."):
        u = u[len(p):] if u.startswith(p) else u
    return u.rstrip("/")[:80]


def _source_name(it: dict) -> str:
    if it["id"].startswith("paper-"):
        return f"R4: {it.get('source_label') or it['tactic']}"
    return f"OtterlyAI №{it.get('number')}"


def _basis(it: dict) -> str:
    """'OtterlyAI №7 «tactic» — what was observed: result [уровень: …; условия: …]'. Studies get no verdict word."""
    study = it.get("source_type") == "descriptive_study" or "study" in (it.get("tactic") or "").lower()
    label = "исследование" if study else VERDICT_RU[it["verdict"]]
    lvl = LEVEL_RU.get(it.get("evidence_level") or "low", "низкий")
    setting = it.get("evidence_setting") or "условия не указаны"
    text = f"{_source_name(it)} «{it['tactic']}» — {label}: {(it.get('result') or '')[:180]} [уровень доказательности: {lvl}; условия: {setting}]"
    if it["id"].startswith("paper-aggarwal2024"):
        text += (" (оговорка: «+40%» в этой статье — доля слов в ответе для страницы, уже стоящей в фиксированном топ-5;"
                 " это не прогноз того, назовут ли бренд)")
    return text


def _fill(s: str, ctx: dict) -> str:
    for k, v in ctx.items():
        s = s.replace("{" + k + "}", str(v))
    return s


def _gap_engines(gaps: list[dict]) -> list[str]:
    """Our engine ids where the linked gaps were observed (scope.engine, else the answer ids a-<engine>-...)."""
    out = []
    for g in gaps:
        e = (g.get("scope") or {}).get("engine")
        if e:
            out.append(e)
            continue
        es = (g.get("scope") or {}).get("engines")
        if isinstance(es, list) and es:
            out += [x for x in es if isinstance(x, str)]
            continue
        for aid in g.get("answer_ids") or []:
            parts = aid.split("-")
            if len(parts) >= 3 and aid.startswith("a-"):
                out.append("-".join(parts[1:-2]))
    return list(dict.fromkeys(x for x in out if x))


def _engine_scope(spec: dict, gap_engines: list[str], measured: list[str]) -> tuple[list[str], list[dict], str]:
    scope = spec.get("engines") or {}
    only, not_ = scope.get("only"), scope.get("not") or {}
    base = gap_engines or measured
    applies, excluded = [], []
    for e in base:
        fam = ENGINE_FAMILY.get(e, e)
        if fam in not_:
            excluded.append({"engine": e, "reason": not_[fam]})
        elif only and fam not in only:
            excluded.append({"engine": e, "reason": "в источнике эффект наблюдался только у " + ", ".join(only)})
        else:
            applies.append(e)
    measured_fams = {ENGINE_FAMILY.get(e, e) for e in base}
    for fam, why in not_.items():
        if fam not in measured_fams:
            excluded.append({"engine": fam, "reason": why})
    extra = [f for f in (only or []) if f not in measured_fams]
    applies += extra
    if gap_engines:
        note = "разрыв наблюдался в этом замере на: " + ", ".join(gap_engines)
    elif measured:
        note = "относится к сайту целиком; в замере были движки: " + ", ".join(measured)
    else:
        note = "движки в замере не указаны"
    if extra:
        note += "; по источнику эффект ожидается на " + ", ".join(extra) + " (в этом замере не измерялись)"
    return applies, excluded, note


def recommend(gaps, readiness, metrics, evidence, max_items: int = 8, offer: dict | None = None,
              max_donts: int = 2) -> list:
    gaps = list(gaps or [])
    measured = list(((metrics or {}).get("by_engine") or {}).keys())
    # readiness findings that are not gaps still trigger the flat negatives
    pseudo = []
    for c in (readiness or {}).get("checks", []):
        d = c.get("data") or {}
        if c["id"] == "llms_txt":
            pseudo.append({"id": None, "kind": "readiness", "criterion": "llms_txt", "check_id": "llms_txt",
                           "severity": "low", "data_points": ["файл llms.txt на сайте " + ("есть" if d.get("present") else "отсутствует")],
                           "evidence_urls": [c.get("evidence_url", "")]})
        elif c["id"] == "content_in_html" and c.get("status") == "pass":
            pseudo.append({"id": None, "kind": "readiness", "criterion": c["id"], "check_id": c["id"], "severity": "low",
                           "data_points": [], "evidence_urls": [c.get("evidence_url", "")]})
        elif c["id"] == "meta_basics" and meta_subtype(c) == "og_only":
            pseudo.append({"id": None, "kind": "readiness", "criterion": c["id"], "check_id": c["id"], "severity": "low",
                           "meta_subtype": "og_only", "evidence_urls": [c.get("evidence_url", "")],
                           "data_points": ["факты стоят в Open Graph, а meta description нет"]})
    for pg in (offer or {}).get("pages") or []:  # FIX1: the legal page was fetched and holds no text
        u = str((pg or {}).get("url") or "")
        if re.search(r"/(impressum|imprint|legal-notice)/?$", u, re.I) and (pg.get("status") == 200) \
                and int(pg.get("chars") or 0) < 80:
            pseudo.append({"id": None, "kind": "own_page_empty", "criterion": "impressum", "severity": "medium",
                           "page_url": u, "evidence_urls": [u],
                           "data_points": [f"страница {_short_url(u)} загружена {str((offer or {}).get('fetched_at') or '')[:10]}: "
                                           f"{int(pg.get('chars') or 0)} знаков текста без JavaScript (официального имени "
                                           "владельца, адреса и контакта на ней нет)"]
                           + [f"на главной того же сайта прошедшее событие «{(g.get('own_page') or {}).get('phrase')}» стоит "
                              "как ближайшее (отдельная рекомендация про событие)"
                              for g in gaps if g.get("kind") == "stale_fact" and g.get("source_of_error") == "own_page"
                              and (g.get("own_page") or {}).get("phrase")][:1]})
    meta_check = next((c for c in (readiness or {}).get("checks", []) if c.get("id") == "meta_basics"), None)
    notes = []
    tagged = []
    for g in gaps:
        if g.get("kind") == "technical" and (g.get("check_id") or g.get("criterion")) == "meta_basics":
            g = dict(g, meta_subtype=meta_subtype(meta_check))
            if g["meta_subtype"] == "canonical_only":
                notes.append({"kind": "technical_note", "key": "canonical", "priority": "low", "gap_ids": [g.get("id")],
                              "text": "Добавить на главную тег canonical (<link rel=\"canonical\" href=\"…\">). Это гигиена "
                                      "сайта, а не тактика GEO: опубликованного эксперимента о влиянии canonical на ответы ИИ "
                                      "нет, поэтому здесь нет ни доказательства, ни ожидаемого эффекта.",
                              "data_points": list(g.get("data_points") or []), "evidence": []})
        tagged.append(g)
    gaps = tagged
    if any(g.get("kind") == "visibility" for g in gaps):
        notes.append({"kind": "demoted", "key": "own_listicle", "priority": "low",
                      "text": "Не предлагаем публиковать на своём сайте собственный рейтинг клубов-соперников: OtterlyAI №7 "
                              "говорит о сторонних подборках, а не о своих; в маленькой среде (клубы одного университета) "
                              "свой рейтинг соперников — риск для репутации. Вместо этого — сторонние подборки и каталоги ниже.",
                      "evidence_ids": [], "data_points": []})
    ctx = _ctx(offer, gaps, readiness)
    imp = next((g for g in pseudo if g["kind"] == "own_page_empty"), None)
    if imp:
        ctx["impressum_url"] = _short_url(imp["page_url"])
    merged: dict[str, dict] = {}
    for g in gaps + pseudo:
        if g.get("not_outreach_target"):
            continue  # a competitor's or look-alike's own site: never a reason or a target for outreach
        for rank, key in enumerate(_actions_for(g)):
            spec = ACTIONS[key]
            items = _resolve(spec, evidence)
            if not items:
                continue  # never recommend without resolvable evidence
            subs = [g]
            if spec.get("per_engine"):
                engs = [(g.get("scope") or {}).get("engine")] if (g.get("scope") or {}).get("engine") else \
                    list((g.get("scope") or {}).get("engines") or [])
                subs = [dict(g, scope={**(g.get("scope") or {}), "engine": e, "engines": [e]}) for e in engs] or [g]
            for sg in subs:
                mkey = key + (":" + (sg.get("scope") or {}).get("engine", "") if spec.get("per_engine") else "")
                m = merged.setdefault(mkey, {"key": key, "spec": spec, "items": items, "gaps": [], "rank": rank})
                m["gaps"].append(sg)
                m["rank"] = min(m["rank"], rank)
    recs = []
    for mkey, m in merged.items():
        key = m["key"]
        spec, items = m["spec"], m["items"]
        rctx = {**ctx, **_engine_ctx(m["gaps"], ctx)} if spec.get("per_engine") else ctx
        if key == "competitor_instead_sources" and not ((m["gaps"][0].get("competitor_instead") or {}).get("named_instead") or {}).get(
                (m["gaps"][0].get("scope") or {}).get("engine")):
            continue
        spec_action = spec["action"]
        if key == "competitor_instead_sources":
            ci0 = m["gaps"][0].get("competitor_instead") or {}
            eng0 = (m["gaps"][0].get("scope") or {}).get("engine")
            named0 = list(((ci0.get("named_instead") or {}).get(eng0) or {}))
            if ci0.get("confirmed_alternatives"):
                # FIX1: in a gated measurement "instead of you" means a confirmed alternative only, and this rule's
                # data lines list every name the parser found (Spaces, Spacebase, a tax): the gated headline
                # ("confirmed alternative named instead, k of n") carries the finding; no per-engine target list
                continue
            looks = [str(x).lower() for x in (offer or {}).get("lookalikes") or []]
            if rctx.get("instead_q", "").strip("«»").lower() in looks:
                # FIX1: never ask to put the look-alike's name on the own homepage (it would create the first page
                # with both names; no cited page has both)
                spec_action = spec_action.split("; на главной одной фразой")[0]
        kind = _kind(spec, items)
        effort = spec.get("effort") or EFFORT.get((next((it.get("difficulty") for it in items if it.get("difficulty")), "") or "").strip().lower(), "medium")
        lg = sorted(m["gaps"], key=lambda g: (1 if (g.get("scope") or {}).get("engine") else 0,
                                              {"high": 0, "medium": 1, "low": 2}.get(g.get("severity"), 3)))
        firsts = [g["data_points"][0] for g in lg if g.get("data_points")]
        rest = [dp for g in lg for dp in (g.get("data_points") or [])[1:]]
        dps = list(dict.fromkeys(firsts + rest))[:4]
        real_gaps = [g for g in m["gaps"] if g.get("id")]
        applies, not_for, scope_note = _engine_scope(spec, _gap_engines(real_gaps), measured)
        basis = "; ".join(_basis(it) for it in items[:3])
        reason = _fill(spec.get("kind_reason", ""), rctx)
        engines_txt = ""
        if not_for:
            engines_txt = " Не для: " + "; ".join(f"{x['engine']} ({x['reason']})" for x in not_for) + "."
        parts = spec.get("engines_parts") or {}
        for part, sc in parts.items():
            nf = "; ".join(f"{fam} ({why_})" for fam, why_ in (sc.get("not") or {}).items())
            engines_txt += (f" Часть «{part}» — только для: {', '.join(sc.get('only') or [])}" + (f"; не для: {nf}" if nf else "") + ".")
        why = (("Данные замера: " + "; ".join(dps) + ". ") if dps else "") + "Основание: " + basis + "." + \
              (f" Почему «{kind}»: {reason}." if reason else "") + engines_txt
        prim = items[0]
        days = spec["days"]
        if kind == "do" and spec["group"] == "access":
            effect = (f"Это условие, а не тактика: пока агент не может прочитать страницу, остальные шаги для него не работают. "
                      f"Размер эффекта для {ctx['N_gen']} неизвестен до повторного замера через {_days_ru(days)}.")
        elif kind == "do":  # FIX1: a wrong or missing fact on the own site (event, Impressum)
            effect = (f"Это исправление факта на вашем сайте, а не тактика GEO. "
                      f"Размер эффекта для {ctx['N_gen']} неизвестен до повторного замера через {_days_ru(days)}.")
        elif kind == "test":
            effect = (f"Направление для проверки: {_source_name(prim)} — {VERDICT_RU[prim['verdict']]} "
                      f"(уровень доказательности {LEVEL_RU.get(prim.get('evidence_level') or 'low')}; условия источника не совпадают с вашими). "
                      f"Размер эффекта для {ctx['N_gen']} неизвестен до повторного замера через {_days_ru(days)} "
                      "с контрольными промптами и контролем по конкурентам.")
        else:
            effect = f"Измеримого эффекта не ждём: {_source_name(prim)} не нашёл эффекта в своих условиях; время лучше потратить на пункты выше."
        sev = max((SEV_W.get(g.get("severity"), 1.0) for g in m["gaps"]), default=1.0)
        group = spec["group"]
        if kind == "dont":
            tier = 3
        elif group == "access":
            tier = 0 if sev >= 2.0 else 2
        elif group == "own_data":
            tier = 0 if kind == "do" else 1
        elif group == "identity":
            tier = 1.2  # a diagnosis from this measurement: above generic third-party tactics
        elif group == "third_party":
            tier = 1.5
        else:
            tier = 2
        score = sev * KIND_W[kind] * LEVEL_W.get(prim.get("evidence_level") or "low", 1.0) * \
            (1 + 0.1 * (len(m["gaps"]) - 1)) / EFFORT_W[effort] * (1 - 0.05 * m["rank"]) * (1.5 if group == "own_data" else 1.0)
        if key in ("listicles", "directories") and ctx.get("_blocked"):
            why += (" Адресаты взяты из ответов; сайты конкурентов и двойника не адресаты: "
                    + ", ".join(b for b in ctx["_blocked"] if b != ctx.get("own_host"))[:300] + ".")
        recs.append({
            "action": _fill(spec_action, rctx), "why": why,
            "evidence": [{"source": (f"OtterlyAI GEO experiment #{it.get('number')}: {it['tactic']}" if not it["id"].startswith("paper-")
                                     else f"R4 paper: {it.get('source_label') or it['tactic']}"),
                          "url": it["url"], "result": it.get("result") or VERDICT_RU[it["verdict"]],
                          "evidence_id": it["id"], "evidence_level": it.get("evidence_level") or "low",
                          "evidence_setting": it.get("evidence_setting") or "условия не указаны",
                          "source_type": it.get("source_type") or ""} for it in items],
            "effort": effort, "expected_effect": effect, "remeasure_after_days": days,
            "evidence_ids": [it["id"] for it in items], "gap_ids": [g["id"] for g in real_gaps],
            "data_points": dps, "priority": 0, "kind": kind, "kind_reason": reason, "tactic_key": key, "group": group,
            "tier": tier, "applies_to_engines": applies, "engines": list(applies), "not_for_engines": not_for,
            "engine_scope_note": scope_note,
            "data_source": "measurement" if group == "own_data" else "rule_over_gaps",
            "evidence_level": prim.get("evidence_level") or "low", "evidence_setting": prim.get("evidence_setting") or "",
            "planned_refs": [f"OtterlyAI #{n} (planned)" for n in spec["planned"]], "_score": score,
            **({"engines_parts": spec["engines_parts"]} if spec.get("engines_parts") else {})})
    doable = sorted([r for r in recs if r["kind"] != "dont"], key=lambda r: (r["tier"], -r["_score"]))
    donts = sorted([r for r in recs if r["kind"] == "dont"],
                   key=lambda r: DONT_ORDER.index(r["tactic_key"]) if r["tactic_key"] in DONT_ORDER else 99)
    keep_dont = donts[:max(0, min(max_donts, max_items // 4 or 1))]
    out = doable[:max_items - len(keep_dont)] + keep_dont
    for i, r in enumerate(out, start=1):
        r["id"] = f"rec-{i}"
        r["priority"] = i
        r.pop("_score", None)
    for i, r in enumerate(donts, start=1):
        r["dont_rank"] = i
        r.pop("_score", None)
    result = RecList({"id": r.pop("id"), **r} for r in out)
    result.dont_first = dont_first(donts, recs_with_ids=result)
    result.notes = notes
    return result


class RecList(list):
    """The recommendation list (JSON: a plain list, backward compatible) with two extra blocks:
    `dont_first` (every "do not do" item, ordered, with its experiment links: for the first screen) and
    `notes` (demoted items and technical hygiene without GEO evidence)."""
    dont_first: list = []
    notes: list = []


def dont_first(recs, recs_with_ids=None) -> list:
    """The "do not do" block: every `kind == "dont"` item in DONT_ORDER, with the experiments that show it
    does not work (OtterlyAI links) and the id of the same item in the main list when it is there."""
    ids = {r.get("tactic_key"): r.get("id") for r in recs_with_ids or [] if r.get("kind") == "dont"}
    out = []
    for i, r in enumerate([r for r in recs or [] if r.get("kind") == "dont"], start=1):
        out.append({"rank": i, "action": r.get("action"), "tactic_key": r.get("tactic_key"), "rec_id": ids.get(r.get("tactic_key")),
                    "why": r.get("kind_reason") or "", "expected_effect": r.get("expected_effect"),
                    "engines": r.get("engines") or r.get("applies_to_engines") or [],
                    "data_points": r.get("data_points") or [],
                    "experiments": [{"source": e.get("source"), "url": e.get("url"), "result": e.get("result"),
                                     "evidence_level": e.get("evidence_level")} for e in r.get("evidence") or []]})
    return out


def validate(recs, evidence) -> list:
    """One problem string per defect: evidence id that does not resolve, empty url, url not matching the item,
    missing evidence level or setting."""
    ids = by_id(evidence or [])
    problems = []
    for r in recs or []:
        rid = r.get("id", "?")
        if not r.get("evidence"):
            problems.append(f"{rid}: no evidence")
        if not r.get("evidence_ids"):
            problems.append(f"{rid}: no evidence_ids")
        for eid in r.get("evidence_ids") or []:
            if eid not in ids:
                problems.append(f"{rid}: evidence id {eid} not in the loaded base")
            elif not ids[eid].get("url"):
                problems.append(f"{rid}: evidence item {eid} has no url")
        base_urls = {ids[e]["url"] for e in r.get("evidence_ids") or [] if e in ids}
        for i, ev in enumerate(r.get("evidence") or []):
            if not ev.get("url"):
                problems.append(f"{rid}: evidence[{i}] has an empty url")
            elif base_urls and ev["url"] not in base_urls:
                problems.append(f"{rid}: evidence[{i}] url {ev['url']} does not belong to its evidence ids")
            if "evidence_level" in ev and ev["evidence_level"] not in ("high", "medium", "low"):
                problems.append(f"{rid}: evidence[{i}] has no valid evidence_level")
    return problems
