"""Self-contained HTML dashboard renderer for a single GEO Lab report.

Standard library only (Python 3.10+). Renders deterministic, XSS-safe Russian UI
with zero external resources and full metric-to-answer traceability.
"""

from __future__ import annotations

import html
import json
import math
import re
from pathlib import Path
from typing import Any

MISSING = "не измерено"
EMPTY = "нет данных"

OVERALL_METRIC_SPECS: tuple[tuple[str, str, str], ...] = (
    ("mention_rate", "Доля упоминаний", "rate"),
    ("first_place_rate", "Первое место", "rate"),  # C5: headline metric (DECISIONS R1)
    ("top3_rate", "Попадание в топ-3", "rate"),
    ("avg_position", "Средняя позиция (описательно)", "position"),
    ("share_of_voice", "Доля голоса (SoV)", "share"),  # B5: k/n of SoV are answers, not the ratio
    ("sentiment", "Тональность", "sentiment"),
    ("citation_rate", "Цитируемость домена", "rate"),
)

CI_METHOD_LABELS: dict[str, str] = {
    "prompt_bootstrap": "Двухступенчатый бутстрэп по промптам (prompt_bootstrap)",
    "run_bootstrap": "Бутстрэп по повторам (run_bootstrap)",
    "wilson": "Интервал Уилсона (wilson)",
    "wilson_prompts": "Интервал Уилсона по промптам (wilson_prompts)",
    "none": "Без интервала (none)",
    # B5: method names the real pipeline writes (geolab/stats.py, geolab/score.py)
    "wilson_t_prompts": "Уилсон с t-квантилем по разбросу между промптами (wilson_t_prompts)",
    "t_prompts": "t-интервал по средним промптов (t_prompts)",
    "normal_jeffreys_runs": "Нормальный интервал по повторам, сглаживание Джеффриса (normal_jeffreys_runs)",
    "wilson_runs": "Уилсон по повторам (wilson_runs)",
    "wilson_t_runs": "Уилсон с t-квантилем по повторам (wilson_t_runs)",
    "wilson_shrunk_runs": "Уилсон по повторам со сжатием (wilson_shrunk_runs)",
    "wilson_answers_degenerate": "Уилсон по ответам: все промпты дали один исход (wilson_answers_degenerate)",
    "t_prompts_degenerate": "t по промптам: разброса нет, интервал вырожден (t_prompts_degenerate)",
    "run_bootstrap_degenerate_prompts": "Бутстрэп по повторам: разброса между промптами нет (run_bootstrap_degenerate_prompts)",
    "bootstrap_prompts+parametric": "Бутстрэп по промптам + параметрическая часть (bootstrap_prompts+parametric)",
    "parametric": "Параметрический интервал (parametric)",
}

# B5: plain-language meaning of the two intervals (DESIGN.md section 6).
CI_PROMPTS_EXPLAIN = "для вопросов такого рода вообще (другие формулировки дали бы другие ответы)"
CI_RUNS_EXPLAIN = "если повторить те же вопросы в тех же движках (только случайность ответов)"
_EFFECT_NUMBER = re.compile(r"[+\u2212-]?\d+(?:[.,]\d+)?\s*(?:%|п\.\s?п\.|pp\b)")  # C5: effect sizes in text
SMALL_PROMPTS = 4  # B5: a slice with fewer non_branded prompts than this is descriptive only


def _method_label(code: Any) -> str:
    """Russian label for a ci_method code, including the *_single_prompt suffix."""
    key = str(code or "").strip()
    if not key:
        return MISSING
    if key in CI_METHOD_LABELS:
        return CI_METHOD_LABELS[key]
    if key.endswith("_single_prompt"):
        base = key[: -len("_single_prompt")]
        return f"Один промпт: только интервал по повторам, обобщать нельзя ({key}; база: {CI_METHOD_LABELS.get(base, base)})"
    return key

STAGE_LABELS: dict[str, str] = {
    "awareness": "Осведомлённость",
    "consideration": "Сравнение",
    "decision": "Решение",
}

FACT_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "matches": ("Совпадает", "badge-pass"),
    "contradicts": ("Противоречит", "badge-fail"),
    "stale": ("Устарело", "badge-warn"),
    "not_on_page": ("Нет на странице", "badge-muted"),
    "unknown": ("Неизвестно", "badge-info"),
}

READINESS_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "pass": ("Пройдено (pass)", "badge-pass"),
    "warn": ("Предупреждение (warn)", "badge-warn"),
    "fail": ("Ошибка (fail)", "badge-fail"),
    "info": ("Справка (info)", "badge-info"),
}

REC_KIND_LABELS: dict[str, tuple[str, str]] = {  # C5: the words DECISIONS R4 asks for
    "do": ("сделать", "badge-pass"),
    "dont": ("не тратить время", "badge-fail"),
    "test": ("направление для проверки", "badge-info"),
}

# C5: verdicts (metrics.add_verdict, metrics.engine_difference, experiments) in words
VERDICT_LABELS: dict[str, tuple[str, str]] = {
    "ok": ("вывод можно делать", "badge-pass"),
    "wide": ("интервал широкий: только ориентир", "badge-warn"),
    "not_enough_data": ("недостаточно данных, выводов не делать", "badge-fail"),
}
EFFECT_VERDICT_LABELS: dict[str, tuple[str, str]] = {
    "signal": ("сигнал", "badge-pass"),
    "noise": ("шум", "badge-muted"),
    "underpowered": ("недостаточно мощности", "badge-warn"),
    "not_distinguishable": ("не различимо", "badge-muted"),
    "distinguishable": ("различимо", "badge-pass"),
}
POWER_LABELS: dict[str, tuple[str, str]] = {
    "powered": ("мощности хватает", "badge-pass"),
    "underpowered": ("мощности не хватает", "badge-warn"),
}
LEVEL_LABELS: dict[str, str] = {"high": "высокий", "medium": "средний", "low": "низкий"}
SOURCE_TYPE_LABELS: dict[str, str] = {
    "vendor_experiment": "эксперимент вендора",
    "descriptive_study": "описательное исследование",
    "paper": "научная статья",
}
GAP_KIND_LABELS: dict[str, str] = {
    "visibility": "видимость", "positioning": "позиционирование", "source": "источники",
    "identity": "идентичность", "reason": "доводы из ответов", "criterion": "критерий",
    "stale_fact": "устаревший факт", "technical": "техника",
}
URL_STATE_LABELS: dict[str, str] = {
    "ok": "открывается", "dead": "не открывается", "redirected_away": "уводит в другое место",
    "not_checked": "не проверена",
}

EFFORT_LABELS: dict[str, str] = {
    "low": "Низкие",
    "medium": "Средние",
    "high": "Высокие",
}

SEVERITY_LABELS: dict[str, tuple[str, str]] = {
    "high": ("Высокий", "badge-fail"),
    "medium": ("Средний", "badge-warn"),
    "low": ("Низкий", "badge-info"),
}

EXP_STATUS_LABELS: dict[str, tuple[str, str]] = {
    "planned": ("Запланирован (planned)", "badge-info"),
    "running": ("Выполняется (running)", "badge-warn"),
    "measured": ("Замерен (measured)", "badge-pass"),
    "closed": ("Закрыт (closed)", "badge-muted"),
}

STOP_REASON_LABELS: dict[str, str] = {
    "target_reached": "Достигнута целевая точность (target_reached)",
    "budget": "Исчерпан бюджет вызовов (budget)",
    "max_reps": "Достигнут лимит повторов (max_reps)",
}

COMPETITOR_TYPE_LABELS: dict[str, tuple[str, str]] = {
    "offer": ("Наше предложение", "badge-offer"),
    "direct": ("Прямой", "badge-direct"),
    "indirect": ("Непрямой", "badge-indirect"),
    "lookalike": ("Двойник: похожая организация, не предложение", "badge-lookalike"),
}

GEOHEALTH_PART_LABELS: dict[str, str] = {
    "visibility": "Видимость",
    "prominence": "Заметность в топ-3",
    "comparison": "Прямое сравнение",
    "accuracy": "Точность фактов",
    "sentiment": "Тональность",
    "technical": "Техническая готовность",
}


def _esc(value: Any) -> str:
    return html.escape(str(value), quote=True)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None  # B5: NaN/inf render as "не измерено"


def _safe_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    lower = cleaned.lower()
    if lower.startswith("http://") or lower.startswith("https://"):
        return cleaned
    return None


def _render_link(url: Any, label: str | None = None, css_class: str = "") -> str:
    safe = _safe_url(url)
    if safe is None:
        if url is None or str(url).strip() == "":
            return f'<span class="muted">{MISSING}</span>'
        return _esc(label if label is not None else url)
    cls_attr = f' class="{_esc(css_class)}"' if css_class else ""
    text = label if (label is not None and label.strip() != "") else safe
    return (
        f'<a href="{_esc(safe)}" target="_blank" '
        f'rel="noopener noreferrer"{cls_attr}>{_esc(text)}</a>'
    )


def _metric_kind(metric_name: str) -> str:
    if metric_name == "avg_position":
        return "position"
    if metric_name == "sentiment":
        return "sentiment"
    if metric_name.endswith("_rate") or metric_name == "share_of_voice":
        return "rate"
    return "number"


def _fmt_val(value: Any, kind: str) -> str:
    num = _to_float(value)
    if num is None:
        return MISSING
    if kind in ("rate", "share"):
        return f"{num * 100:.1f}%"
    if kind == "sentiment":
        return f"{num:.2f}"
    if kind == "score100":
        return f"{num:.1f}"
    return f"{num:.1f}"


def _fmt_ci(ci: Any, kind: str) -> str:
    if not isinstance(ci, list) or len(ci) != 2:
        return MISSING
    lo = _to_float(ci[0])
    hi = _to_float(ci[1])
    if lo is None or hi is None:
        return MISSING
    return f"[{_fmt_val(lo, kind)}; {_fmt_val(hi, kind)}]"


def _fmt_text(value: Any) -> str:
    if value is None:
        return MISSING
    text = str(value).strip()
    return text if text else MISSING


def _fmt_int(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return MISSING
    try:
        return str(int(value))
    except (TypeError, ValueError, OverflowError):
        return MISSING


def _finite(obj: Any) -> Any:
    """B5: replace NaN/inf by None so the embedded JSON stays valid for JSON.parse."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return None
    if isinstance(obj, dict):
        return {k: _finite(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_finite(v) for v in obj]
    return obj


_EMBED_PARSED_KEYS = ("offer_mentioned", "offer_position", "cited_urls", "identity", "lookalike_mentioned")
_EMBED_BRAND_KEYS = ("name_raw", "position", "is_offer", "is_lookalike", "offer_id", "entity_id", "source")
_NOT_A_BRAND = re.compile(
    r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|januar|februar|märz|mai|juni|juli|oktober|dezember|"
    r"january|february|march|april|june|july|august|september|october|november|december|christmas|weihnachten|easter|"
    r"ostern|new year|silvester|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|^\d[\d .:/-]*$|^.{0,2}$", re.I)
EMBED_NOTE = ("dashboard slice of report.json: answer texts once; id lists of metrics only on the buttons "
              "(data-num-ids / data-den-ids); answers through an allow-list (no engine_meta, no command lines, no local "
              "paths, no raw engine errors); parsed reduced to what the page shows")

# E4 (S-B2, EXPERT_SECURITY finding 3): what of an answer may reach the page. Everything else the report carries
# (engine_meta.isolation, cmd, plugin and tool lists, account data, raw engine errors) stays in report.json only.
ANSWER_ALLOW = ("answer_id", "measurement_id", "prompt_id", "prompt_text", "engine", "model", "rep", "ts", "seconds", "ok",
                "status", "set", "surface", "collector", "family", "intent_id", "language", "question_type", "branded",
                "raw_text", "citations", "parsed", "usage", "labels", "error_category", "error_text")
_LABEL_ALLOW = ("web_search", "locale", "surface", "resolved_model")
_USAGE_ALLOW = ("input_tokens", "output_tokens", "cost_usd", "seconds")
_CITATION_ALLOW = ("url", "title")
FACT_ALLOW = ("fact_id", "answer_id", "engine", "prompt_id", "kind", "offer_id", "offer_name", "phrase", "phrase_raw",
              "phrase_markdown_only", "phrase_raw_markdown_only", "markdown_only", "phrase_differs",
              "phrase_differs_markdown_only", "validation_status", "span", "cited_urls",
              "role", "place", "claim", "source", "validation", "via_shared_item", "shared_with", "shared_item_names",
              "shared_item", "item_text")
# keys that never reach the page, wherever they sit in the report
DENY_KEYS = frozenset((
    "engine_meta", "isolation", "cmd", "command", "argv", "plugins", "plugin", "tools", "mcp_servers", "slash_commands",
    "skills", "account", "account_email", "operator", "env", "cwd", "stderr", "stdout", "traceback", "raw_error",
    "home", "config_dir", "settings_path", "tool_uses",
))
LOCAL_PATH = re.compile(r"(?:/Users|/home|/private/var/folders|/var/folders)/[^\s\"'<>()\[\],;]+|[A-Za-z]:\\Users\\[^\s\"'<>]+")
OPERATOR_MSG = re.compile(
    r"hit your [^\n]{0,40}limit|usage limit|out of (?:usage )?credits|resets? (?:at )?\d{1,2}(?::\d{2})?\s*(?:am|pm)|"
    r"logged in as|signed in as|AGY_SIGNAL|agy-doctor|PERMISSION_DENIED|rate.?limit(?:ed)?\b|quota exceeded",
    re.I)
PATH_MASK = "[локальный путь скрыт]"
OPERATOR_MASK = "[служебное сообщение движка скрыто]"
ERROR_SENTENCES: dict[str, str] = {
    "usage_limit": "Движок не ответил: у исполнителя закончился лимит запросов. Ответ исключён из долей и посчитан в воронке.",
    "permission": "Движок отказался выполнить запрос в фоновом режиме (нет разрешения на инструмент). Ответ исключён из долей.",
    "timeout": "Движок не успел ответить за отведённое время. Ответ исключён из долей.",
    "network": "Сбой связи с движком. Ответ исключён из долей.",
    "no_ai_block": "Поверхность не показала AI-блок на этот запрос. Это отдельная доля, не ошибка.",
    "not_finished": "Прогон прерван до ответа. Ответ исключён из долей.",
    "other": "Сбор ответа не удался. Ответ исключён из долей и посчитан в воронке.",
    "not_received": "Ответ не получен. Ответ исключён из долей и посчитан в воронке.",
}
ERROR_WORDS: dict[str, str] = {
    "usage_limit": "лимит исполнителя", "permission": "нет разрешения", "timeout": "время вышло", "network": "сбой связи",
    "no_ai_block": "нет AI-блока", "not_finished": "не завершено", "other": "ошибка сбора",
    "not_received": "не получен",
}


def error_category(answer: Any) -> str | None:
    """Reader's category of a failed answer; None for an answer that came back."""
    a = _as_dict(answer)
    if a.get("error_category") in ERROR_SENTENCES:  # already public (public_report is idempotent)
        return str(a["error_category"])
    status = str(a.get("status") or "")
    err = str(a.get("error") or "")
    if status in ("answered", "links_not_extracted") or (not status and a.get("ok") is not False and not err):
        return None
    if status == "no_ai_block":
        return "no_ai_block"
    if status == "not_finished":
        return "not_finished"
    low = err.lower() + " " + (str(a.get("raw_text") or "").lower() if a.get("ok") is False else "")
    if re.search(r"limit|credits|quota|rate.?limit|usage", low):
        return "usage_limit"
    if re.search(r"permission|denied|not allowed", low):
        return "permission"
    if re.search(r"timed? ?out|timeout|deadline", low):
        return "timeout"
    if re.search(r"connection|network|dns|resolve|unreachable|ssl|socket", low):
        return "network"
    return "other"


def scrub_text(value: str) -> str:
    """Local paths and operator/engine service messages out of any string the page shows."""
    if not isinstance(value, str) or not value:
        return value
    if OPERATOR_MSG.search(value):
        return OPERATOR_MASK
    return LOCAL_PATH.sub(PATH_MASK, value) if ("/" in value or "\\" in value) else value


def _mask_paths(value: str) -> str:
    """Model text keeps its wording (a buyer answer may say "resets at 9am"); only local paths are masked."""
    return LOCAL_PATH.sub(PATH_MASK, value) if ("/" in value or "\\" in value) else value


def _scrub(obj: Any) -> Any:
    if isinstance(obj, str):
        return scrub_text(obj)
    if isinstance(obj, dict):
        return {str(k): (_mask_paths(v) if k in ("raw_text", "prompt_text", "phrase") and isinstance(v, str) else _scrub(v))
                for k, v in obj.items() if str(k) not in DENY_KEYS}
    if isinstance(obj, (list, tuple)):
        return [_scrub(v) for v in obj]
    return obj


def public_answer(a: Any) -> Any:
    """One answer through the allow-list; a failed answer carries a category and a reader's sentence, not the engine text."""
    if not isinstance(a, dict):
        return a
    cat = error_category(a)
    em = _as_dict(a.get("engine_meta"))
    out: dict[str, Any] = {k: a[k] for k in ANSWER_ALLOW if k in a and k not in ("labels", "usage", "citations", "parsed")}
    labels = {k: v for k, v in {**{k: em.get(k) for k in _LABEL_ALLOW}, **_as_dict(a.get("labels"))}.items()
              if k in _LABEL_ALLOW and v is not None and not isinstance(v, (dict, list))}
    if labels:
        out["labels"] = labels
    us = _as_dict(a.get("usage"))
    if us:
        out["usage"] = {k: us[k] for k in _USAGE_ALLOW if isinstance(us.get(k), (int, float)) and not isinstance(us.get(k), bool)}
    if isinstance(a.get("citations"), list):
        out["citations"] = [({k: c[k] for k in _CITATION_ALLOW if k in c} if isinstance(c, dict) else c)
                            for c in a["citations"]]
    pa = a.get("parsed")
    if isinstance(pa, dict):
        np = {k: pa[k] for k in _EMBED_PARSED_KEYS if k in pa}
        if isinstance(pa.get("brands"), list):
            np["brands"] = [({k: br[k] for k in _EMBED_BRAND_KEYS if k in br} if isinstance(br, dict) else br)
                            for br in pa["brands"]]
        out["parsed"] = np
    if cat is not None:
        out["error_category"] = cat
        out["error_text"] = ERROR_SENTENCES.get(cat, ERROR_SENTENCES["other"])
        if cat != "no_ai_block":
            out["raw_text"] = ""
    return _scrub(out)


def public_report(report: dict[str, Any]) -> dict[str, Any]:
    """S-B2: the report as the page may show it. Answers and facts through allow-lists, failed answers as categories,
    denied keys dropped and local paths / service messages masked everywhere else. Idempotent."""
    rep = dict(_as_dict(report))
    full = dict(_as_dict(rep.get("full")))
    if full:
        if isinstance(full.get("answers"), list):
            full["answers"] = [public_answer(a) for a in full["answers"]]
        if isinstance(full.get("failed_answers"), list):
            fa = []
            for a in full["failed_answers"]:
                if isinstance(a, dict):
                    cat = _as_dict(a).get("error_category") or error_category({**a, "ok": False}) or "other"
                    fa.append({"answer_id": a.get("answer_id"), "engine": a.get("engine"), "error_category": cat,
                               "error_text": ERROR_SENTENCES.get(cat, ERROR_SENTENCES["other"])})
            full["failed_answers"] = fa
        for fkey in ("facts", "fact_rows"):
            if isinstance(full.get(fkey), list):
                full[fkey] = [({k: f[k] for k in FACT_ALLOW if k in f} if isinstance(f, dict) else f) for f in full[fkey]]
        rep["full"] = full
    return _scrub(rep)


def _strip_metric_ids(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_metric_ids(v) for k, v in obj.items() if k not in ("num_ids", "den_ids", "excluded_ids")}
    if isinstance(obj, list):
        return [_strip_metric_ids(v) for v in obj]
    return obj


def embedded_view(report: dict[str, Any]) -> dict[str, Any]:
    """What the page embeds: public_report (allow-lists, S-B2), each answer text once and referenced by id; metric id
    lists already sit on the trace buttons, so the embedded copy leaves them out. report.json on disk stays the full
    record."""
    rep = public_report(report)
    full = dict(_as_dict(rep.get("full")))
    if not full:
        return rep
    if isinstance(full.get("metrics"), dict):
        full["metrics"] = _strip_metric_ids(full["metrics"])
    full["embedded_view_note"] = EMBED_NOTE
    rep["full"] = full
    return rep


def _embed_json(report: dict[str, Any]) -> str:
    """Serialize report deterministically and escape sequences unsafe in <script>."""
    raw = json.dumps(_finite(embedded_view(report)), ensure_ascii=False, sort_keys=True, default=str)
    raw = raw.replace("</", "<\\/")
    raw = raw.replace("<", "\\u003c")
    raw = raw.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return raw


def _clamp_pct(value: float, lo: float, hi: float) -> float:
    if hi <= lo:
        return 0.0
    pct = (value - lo) / (hi - lo) * 100.0
    return max(0.0, min(100.0, pct))


def _render_interval_bar(value: Any, ci: Any, kind: str) -> str:
    val = _to_float(value)
    lo_val: float | None = None
    hi_val: float | None = None
    if isinstance(ci, list) and len(ci) == 2:
        lo_val = _to_float(ci[0])
        hi_val = _to_float(ci[1])

    if val is None and (lo_val is None or hi_val is None):
        return ""

    if kind in ("rate", "share"):
        scale_lo, scale_hi = 0.0, 1.0
        left_lbl, right_lbl = "0%", "100%"
    elif kind == "sentiment":
        scale_lo, scale_hi = -1.0, 1.0
        left_lbl, right_lbl = "-1.0", "+1.0"
    elif kind == "position":
        top_bound = max(10.0, (hi_val or 0.0) + 1.0, (val or 0.0) + 1.0)
        scale_lo, scale_hi = 1.0, top_bound
        left_lbl, right_lbl = "#1", f"#{top_bound:.0f}"
    elif kind == "score100":
        scale_lo, scale_hi = 0.0, 100.0
        left_lbl, right_lbl = "0", "100"
    else:
        scale_lo, scale_hi = 0.0, max(1.0, hi_val or val or 1.0)
        left_lbl, right_lbl = "0", f"{scale_hi:.1f}"

    parts: list[str] = ['<div class="ci-bar" aria-hidden="true">']
    parts.append('<div class="ci-track">')
    if kind == "sentiment":
        parts.append('<span class="ci-zero" style="left:50%"></span>')
    if lo_val is not None and hi_val is not None:
        left_pct = _clamp_pct(min(lo_val, hi_val), scale_lo, scale_hi)
        right_pct = _clamp_pct(max(lo_val, hi_val), scale_lo, scale_hi)
        width_pct = max(1.5, right_pct - left_pct)
        parts.append(
            f'<span class="ci-range" style="left:{left_pct:.2f}%;width:{width_pct:.2f}%"></span>'
        )
    if val is not None:
        dot_pct = _clamp_pct(val, scale_lo, scale_hi)
        parts.append(f'<span class="ci-point" style="left:{dot_pct:.2f}%"></span>')
    parts.append("</div>")
    parts.append(
        f'<div class="ci-scale"><span>{_esc(left_lbl)}</span><span>{_esc(right_lbl)}</span></div>'
    )
    parts.append("</div>")
    return "".join(parts)


def _extract_id_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if x is not None and str(x) != ""]


def _render_trace_button(
    inner_html: str,
    den_ids: list[str],
    num_ids: list[str] | None = None,
    *,
    label: str = "",
    metric_key: str = "",
    css_class: str = "",
) -> str:
    if not den_ids:
        cls = f' class="{_esc(css_class)}"' if css_class else ""
        return f"<span{cls}>{inner_html}</span>"
    nums = num_ids if num_ids is not None else []
    den_attr = ",".join(den_ids)
    num_attr = ",".join(nums)
    cls = f"trace-trigger {css_class}".strip()
    title = f"Показать ответы ({len(nums)}/{len(den_ids)})"
    return (
        f'<button type="button" class="{_esc(cls)}" '
        f'data-metric="{_esc(metric_key)}" '
        f'data-label="{_esc(label)}" '
        f'data-num-ids="{_esc(num_attr)}" '
        f'data-den-ids="{_esc(den_attr)}" '
        f'title="{_esc(title)}">{inner_html}</button>'
    )


def _render_metric_cell(
    metric: Any,
    kind: str,
    *,
    label: str,
    metric_key: str,
) -> str:
    if not isinstance(metric, dict):
        val_txt = _fmt_val(metric, kind)
        cls = "muted" if val_txt == MISSING else ""
        return f'<span class="{cls}">{_esc(val_txt)}</span>'

    val_txt = _fmt_val(metric.get("value"), kind)
    ci_txt = _fmt_ci(metric.get("ci95"), kind)
    den_ids = _extract_id_list(metric.get("den_ids"))
    num_ids = _extract_id_list(metric.get("num_ids"))

    val_cls = "cell-val muted" if val_txt == MISSING else "cell-val"
    primary = _render_trace_button(
        _esc(val_txt),
        den_ids,
        num_ids,
        label=label,
        metric_key=metric_key,
        css_class=val_cls,
    )
    ci_line = (
        f'<div class="cell-ci">{_esc(ci_txt)}</div>'
        if ci_txt != MISSING
        else '<div class="cell-ci muted">ДИ: не измерено</div>'
    )
    n_line = f'<div class="cell-ci cell-n">{_esc(_count_text(metric, kind))}</div>'  # B5: n next to every rate
    unrel = _unreliable_badge(metric_key.rsplit(".", 1)[-1]) if metric_key else ""  # D5: metrics.reliability
    if not unrel and metric.get("reliability") == "unreliable":
        unrel = '<div class="verdict-line"><span class="badge badge-fail unreliable-badge">измерение ненадёжно</span></div>'
    return f"{primary}{ci_line}{n_line}{_verdict_badge(metric)}{unrel}"


def _verdict_badge(metric: Any, *, show_reason: bool = False) -> str:
    """C5: the slice verdict (ok | wide | not_enough_data) as a visible badge linking to the rule."""
    if not isinstance(metric, dict) or not metric.get("verdict"):
        return ""
    code = str(metric.get("verdict"))
    label, cls = VERDICT_LABELS.get(code, EFFECT_VERDICT_LABELS.get(code, (code, "badge-muted")))
    reason = str(metric.get("verdict_reason") or "").strip()
    reason_html = f'<div class="cell-sub verdict-reason">{_esc(reason)}</div>' if (show_reason and reason) else ""
    return (
        f'<div class="verdict-line"><a class="badge {cls} verdict verdict-{_esc(code)}" href="#verdict-rule" '
        f'title="{_esc(reason or label)}">{_esc(label)}</a></div>{reason_html}'
    )


def _count_text(metric: dict[str, Any], kind: str) -> str:
    """B5: 'k из n' for rates, 'n=…' for means; a rate is never shown without its n."""
    n_txt = _fmt_int(metric.get("n"))
    k_txt = _fmt_int(metric.get("k"))
    if kind == "rate" and k_txt != MISSING and n_txt != MISSING:
        return f"{k_txt} из {n_txt}"
    return f"n={n_txt}"


def _prompts_behind(metric: Any, answer_prompt: dict[str, str]) -> int | None:
    """B5: number of distinct prompts among a metric's den_ids (None if unknown)."""
    if not isinstance(metric, dict):
        return None
    pids = {answer_prompt.get(a) for a in _extract_id_list(metric.get("den_ids"))}
    pids.discard(None)
    return len(pids) if pids else None


def _small_badge(n_prompts: int | None) -> str:
    if n_prompts is None or n_prompts >= SMALL_PROMPTS:
        return ""
    return (
        f'<span class="badge badge-warn small-sample">мало данных: {n_prompts} промпт.'
        f" (&lt; {SMALL_PROMPTS}) — только описательно, выводов не делать</span>"
    )


def _format_market(offer_full: dict[str, Any], offer_top: dict[str, Any]) -> str:
    label = offer_full.get("market_label")
    if isinstance(label, str) and label.strip():
        return label.strip()
    market_top = offer_top.get("market")
    if isinstance(market_top, str) and market_top.strip():
        return market_top.strip()
    market_obj = offer_full.get("market")
    if isinstance(market_obj, dict):
        parts = [
            str(market_obj[k]).strip()
            for k in ("city", "country", "segment")
            if market_obj.get(k)
        ]
        if parts:
            return ", ".join(parts)
    if isinstance(market_obj, str) and market_obj.strip():
        return market_obj.strip()
    return MISSING


def _format_languages(offer_full: dict[str, Any], offer_top: dict[str, Any]) -> str:
    langs = offer_full.get("languages")
    if isinstance(langs, list) and langs:
        cleaned = [str(x).strip() for x in langs if x]
        if cleaned:
            return ", ".join(cleaned)
    lang_top = offer_top.get("language") or offer_top.get("languages")
    if isinstance(lang_top, list) and lang_top:
        cleaned = [str(x).strip() for x in lang_top if x]
        if cleaned:
            return ", ".join(cleaned)
    if isinstance(lang_top, str) and lang_top.strip():
        return lang_top.strip()
    return MISSING


def _render_header(report: dict[str, Any], full: dict[str, Any]) -> str:
    offer_top = _as_dict(report.get("offer"))
    offer_full = _as_dict(full.get("offer"))

    name = _fmt_text(offer_full.get("name") or offer_top.get("name"))
    url_raw = offer_full.get("url") or offer_full.get("final_url") or offer_top.get("url")
    market = _format_market(offer_full, offer_top)
    languages = _format_languages(offer_full, offer_top)
    measured_at = _fmt_text(report.get("measured_at") or offer_full.get("fetched_at"))
    measurement_id = _fmt_text(full.get("measurement_id") or report.get("job_id"))
    category = _fmt_text(offer_full.get("category") or offer_top.get("category"))
    positioning = offer_full.get("positioning")

    engines_raw = _as_list(report.get("engines")) or _as_list(_as_dict(full.get("plan")).get("engines"))
    engines_str = ", ".join(str(e) for e in engines_raw) if engines_raw else MISSING

    sample = _as_dict(report.get("sample"))
    prompts_list = _as_list(full.get("prompts"))
    answers_list = _as_list(full.get("answers"))
    plan = _as_dict(full.get("plan"))
    cost = _as_dict(full.get("cost"))

    n_prompts = sample.get("prompts") if sample.get("prompts") is not None else (len(prompts_list) if prompts_list else None)
    n_answers = next(  # B5: contract key is sample.runs
        (v for v in (sample.get("runs"), sample.get("answers"), sample.get("total_calls"),
                     len(answers_list) if answers_list else None, plan.get("calls_made")) if v is not None),
        None,
    )
    reps_info = sample.get("repetitions")
    if reps_info is None and plan.get("pilot_reps") is not None:
        max_r = plan.get("max_reps")
        reps_info = f"{plan.get('pilot_reps')}–{max_r}" if max_r is not None else str(plan.get("pilot_reps"))

    sample_parts: list[str] = []
    if sample.get("intents") is not None:
        sample_parts.append(f"интентов: {_fmt_int(sample.get('intents'))}")
    if n_prompts is not None:
        sample_parts.append(f"промптов: {_fmt_int(n_prompts)}")
    if n_answers is not None:
        sample_parts.append(f"ответов/вызовов: {_fmt_int(n_answers)}")
    if reps_info is not None and str(reps_info).strip() != "":
        sample_parts.append(f"повторов: {reps_info}")
    if cost.get("cost_usd") is not None:
        c_val = _to_float(cost.get("cost_usd"))
        if c_val is not None:
            sample_parts.append(f"стоимость: ${c_val:.2f}")
    sample_summary = "; ".join(sample_parts) if sample_parts else MISSING

    caveats = [str(c) for c in _as_list(report.get("caveats")) if c is not None and str(c).strip() != ""]
    # D5 (EXPERT_GEO finding 9): results first; the caveats get their own section after the method
    caveats_html = (
        f'<p class="item-meta"><a href="#sec-caveats">Оговорки замера: {len(caveats)}</a> (после результатов и метода)</p>'
        if caveats else ""
    )

    focus = offer_full.get("focus")
    focus_html = (f'<p class="offer-focus"><strong>Измерено предложение:</strong> {_esc(focus)} '
                  f'(страница: {_render_link(url_raw)})</p>' if isinstance(focus, str) and focus.strip() else "")
    pos_html = focus_html + (
        f'<p class="offer-positioning">{_esc(positioning)}</p>'
        if isinstance(positioning, str) and positioning.strip()
        else ""
    )

    return (
        '<section id="sec-header" class="card header-card">'
        '<div class="header-top">'
        "<div>"
        '<div class="eyebrow">Отчёт GEO Lab</div>'
        f'<h1 class="offer-title">{_esc(name)}</h1>'
        f'<div class="offer-url">{_render_link(url_raw)}</div>'
        f"{pos_html}"
        "</div>"
        f'<div class="meta-id"><span class="meta-label">ID замера</span><code>{_esc(measurement_id)}</code></div>'
        "</div>"
        + _render_lead(report, full)
        + '<dl class="meta-grid">'
        f'<div><dt>Рынок</dt><dd>{_esc(market)}</dd></div>'
        f'<div><dt>Язык</dt><dd>{_esc(languages)}</dd></div>'
        f'<div><dt>Категория</dt><dd>{_esc(category)}</dd></div>'
        f'<div><dt>Дата замера</dt><dd><code>{_esc(measured_at)}</code></dd></div>'
        + "".join(f'<div><dt>Волна {_esc(_eng(e))}</dt><dd><code>{_esc(str(_as_dict(w).get("added_at") or MISSING))}</code></dd></div>'
                  for e, w in sorted(_added_waves(full).items())) +
        f'<div><dt>Движки</dt><dd>{_esc(engines_str)}</dd></div>'
        f'<div><dt>Выборка</dt><dd>{_esc(sample_summary)}</dd></div>'
        "</dl>"
        f"{caveats_html}"
        "</section>"
    )


def _resolve_ref(full: dict[str, Any], ref: Any) -> Any:
    """B5: follow a GeoHealth metric_ref such as 'overall.mention_rate' into full.metrics."""
    if not isinstance(ref, str) or not ref:
        return None
    node: Any = _as_dict(full.get("metrics"))
    for key in ref.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _render_geohealth(full: dict[str, Any]) -> str:
    gh = _as_dict(full.get("geohealth"))
    score = gh.get("score")
    ci95 = gh.get("ci95")
    version = _fmt_text(gh.get("version"))
    parts = _as_list(gh.get("parts"))

    score_txt = _fmt_val(score, "score100")
    ci_txt = _fmt_ci(ci95, "score100")

    gh_by_engine = _as_dict(gh.get("by_engine"))
    convention = (
        '<p class="callout-caveats gh-convention" role="note"><strong>Индекс — условность.</strong> '
        "Веса частей выбраны нами, а не выведены из данных; сводный балл по всем движкам без разбивки "
        "по движкам не валиден (R4), поэтому он показан только рядом с ней. Главные числа — доля упоминаний "
        'и доля первых мест в разделе <a href="#sec-headline">«Главное»</a>.</p>'
    )
    if not gh:
        body = f'<p class="empty-msg">{MISSING}</p>'
    elif not gh_by_engine:  # C5: never a cross-engine index without its per-engine breakdown
        body = convention + (
            '<p class="empty-msg">GeoHealth не показан: в отчёте нет разбивки индекса по движкам '
            "(geohealth.by_engine), а без неё сводный балл не показываем. не измерено</p>"
        )
    else:
        score_bar = _render_interval_bar(score, ci95, "score100")
        score_block = (
            '<div class="gh-hero">'
            '<div class="gh-score-box">'
            f'<div class="gh-score-val{" muted" if score_txt == MISSING else ""}">{_esc(score_txt)}'
            + ('<span class="gh-score-max"> / 100</span>' if score_txt != MISSING else "")
            + "</div>"
            f'<div class="gh-score-ci">95% ДИ: <strong>{_esc(ci_txt)}</strong> · версия {_esc(version)}'
            + (f" · метод: {_esc(_method_label(gh.get('ci_method')))}" if gh.get("ci_method") else "")
            + "</div>"
            + (f'<div class="kpi-note">{_esc(gh.get("note"))}</div>' if gh.get("note") else "")
            + ""
            f"{score_bar}"
            "</div>"
            "</div>"
        )
        if parts:
            rows: list[str] = ['<div class="gh-parts">']
            for part in parts:
                if not isinstance(part, dict):
                    continue
                pid = str(part.get("id") or "")
                plabel = _fmt_text(part.get("label") or GEOHEALTH_PART_LABELS.get(pid) or pid)
                pval = _to_float(part.get("value"))
                pweight = _to_float(part.get("weight"))
                pnote = str(part.get("note") or "").strip()

                if pval is None:
                    val_disp = MISSING
                    bar_pct = 0.0
                elif pval <= 1.0:
                    val_disp = f"{pval * 100:.1f}%"
                    bar_pct = max(0.0, min(100.0, pval * 100.0))
                else:
                    val_disp = f"{pval:.1f}"
                    bar_pct = max(0.0, min(100.0, pval))

                weight_disp = f"{pweight * 100:.0f}%" if pweight is not None else MISSING
                pnom = _to_float(part.get("weight_nominal"))  # B5: real parts carry weight_nominal
                if pnom is not None and (pweight is None or abs(pnom - pweight) > 1e-9):
                    weight_disp += f" (номинал {pnom * 100:.0f}%)"
                ref = _resolve_ref(full, part.get("metric_ref"))  # B5: n of the source metric
                if isinstance(ref, dict) and pval is not None:
                    ref_kind = "rate" if "rate" in str(part.get("metric_ref") or "") else "sentiment"
                    pnote = f"{_count_text(ref, ref_kind)} ({part.get('metric_ref')}). {pnote}".strip()
                note_html = f'<div class="gh-part-note">{_esc(pnote)}</div>' if pnote else ""
                rows.append(
                    '<div class="gh-part">'
                    '<div class="gh-part-head">'
                    f'<span class="gh-part-name">{_esc(plabel)}</span>'
                    f'<span class="gh-part-meta">вес {_esc(weight_disp)} · <strong>{_esc(val_disp)}</strong></span>'
                    "</div>"
                    '<div class="hbar-track">'
                    f'<div class="hbar-fill" style="width:{bar_pct:.1f}%"></div>'
                    "</div>"
                    f"{note_html}"
                    "</div>"
                )
            rows.append("</div>")
            parts_html = "".join(rows)
        else:
            parts_html = f'<p class="empty-msg">{EMPTY}</p>'
        body = convention + score_block + parts_html + _geohealth_by_engine_table(gh_by_engine)

    return (
        '<section id="sec-geohealth" class="card">'
        '<div class="sec-head">'
        "<h2>Панель диагноза: индекс GeoHealth</h2>"
        '<span class="sec-sub">Не заголовок отчёта: соглашение по доступным частям, части с недостатком данных исключены</span>'
        "</div>"
        f"{body}"
        + _render_geohealth_excluded(full)
        + "</section>"
    )


def _geohealth_by_engine_table(by_engine: dict[str, Any]) -> str:
    """C5: GeoHealth per engine (score.geohealth_by_engine), shown next to the cross-engine index."""
    rows: list[str] = []
    for eng, g in sorted(by_engine.items()):
        g = _as_dict(g)
        parts = ", ".join(
            f"{GEOHEALTH_PART_LABELS.get(str(p.get('id')), str(p.get('id')))} {_fmt_val(p.get('value'), 'rate')}"
            for p in _as_list(g.get("parts")) if isinstance(p, dict)
        )
        rows.append(
            f'<tr><th scope="row"><code>{_esc(eng)}</code></th>'
            f'<td class="num">{_esc(_fmt_val(g.get("score"), "score100"))}</td>'
            f'<td class="num">{_esc(_fmt_ci(g.get("ci95"), "score100"))}</td>'
            f"<td>{_esc(parts or MISSING)}</td></tr>"
        )
    return (
        '<div class="sub-block"><div class="sub-label">GeoHealth по движкам</div>'
        '<div class="table-wrap"><table class="data-table gh-by-engine"><thead><tr><th>Движок</th>'
        '<th class="num">Балл</th><th class="num">95% ДИ</th><th>Части</th></tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div></div>'
    )


def _render_scores(report: dict[str, Any], full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    overall = _as_dict(metrics.get("overall"))
    top_scores = _as_dict(report.get("scores"))
    top_ci95 = _as_dict(top_scores.get("ci95"))

    cards: list[str] = ['<div class="kpi-grid">']
    for key, label_ru, kind in OVERALL_METRIC_SPECS:
        if key == "avg_position":  # C5: descriptive line below, not a headline card (DECISIONS R1)
            continue
        metric_obj = overall.get(key)
        if isinstance(metric_obj, dict):
            val = metric_obj.get("value")
            ci95 = metric_obj.get("ci95")
            ci95_runs = metric_obj.get("ci95_runs")
            ci_method = metric_obj.get("ci_method")
            n_val = metric_obj.get("n")
            k_val = metric_obj.get("k")
            note = str(metric_obj.get("note") or "").strip()
            den_ids = _extract_id_list(metric_obj.get("den_ids"))
            num_ids = _extract_id_list(metric_obj.get("num_ids"))
        else:
            val = top_scores.get(key)
            ci95 = top_ci95.get(key)
            ci95_runs = None
            ci_method = None
            n_val = None
            k_val = None
            note = ""
            den_ids = []
            num_ids = []

        val_txt = _fmt_val(val, kind)
        ci_txt = _fmt_ci(ci95, kind)
        runs_txt = _fmt_ci(ci95_runs, kind) if ci95_runs is not None else None
        method_txt = _method_label(ci_method)

        val_cls = "kpi-val muted" if val_txt == MISSING else "kpi-val"
        primary = _render_trace_button(
            _esc(val_txt),
            den_ids,
            num_ids,
            label=f"{label_ru} · Всего",
            metric_key=f"overall.{key}",
            css_class=val_cls,
        )

        bar_html = _render_interval_bar(val, ci95, kind) + _unreliable_badge(key)  # D5: metrics.reliability
        counts_html = ""
        if n_val is not None:
            if k_val is not None and kind == "rate":
                counts_html = f'<span class="kpi-count">k={_esc(_fmt_int(k_val))}, n={_esc(_fmt_int(n_val))}</span>'
            else:
                counts_html = f'<span class="kpi-count">n={_esc(_fmt_int(n_val))}</span>'

        runs_html = (
            f'<div class="kpi-sub">95% ДИ {_esc(CI_RUNS_EXPLAIN)}: <strong>{_esc(runs_txt)}</strong></div>'
            if runs_txt and runs_txt != MISSING
            else ""
        )
        note_html = f'<div class="kpi-note">{_esc(note)}</div>' if note else ""
        if not counts_html and val_txt != MISSING:  # B5: contract-only report has no n
            counts_html = '<span class="kpi-count muted">n не передано</span>'

        cards.append(
            '<div class="kpi-card">'
            '<div class="kpi-head">'
            f'<span class="kpi-label">{_esc(label_ru)}</span>'
            f"{counts_html}"
            "</div>"
            f'<div class="kpi-value-row">{primary}</div>'
            f'<div class="kpi-ci">95% ДИ {_esc(CI_PROMPTS_EXPLAIN)}: <strong>{_esc(ci_txt)}</strong></div>'
            f"{bar_html}"
            f'<div class="kpi-method">Метод: {_esc(method_txt)}</div>'
            f"{runs_html}"
            f"{note_html}"
            f"{_verdict_badge(metric_obj, show_reason=True)}"
            "</div>"
        )
    cards.append("</div>")
    cards.append(_avg_position_line(overall.get("avg_position"), top_scores.get("avg_position")))

    scope = _fmt_text(metrics.get("scope") or "non_branded")
    # B5: what the sample supports (report.full.sample_statement) and the meaning of the two intervals
    statement = [str(s) for s in _as_list(full.get("sample_statement")) if s is not None and str(s).strip()]
    statement_html = (
        '<div class="callout-caveats sample-statement" role="note">'
        '<div class="callout-title">Что поддерживает эта выборка</div>'
        f'<ul>{"".join(f"<li>{_esc(s)}</li>" for s in statement)}</ul></div>'
        if statement
        else ""
    )
    n_prompts_total = _prompts_behind(overall.get("mention_rate"), _answer_prompt_map(full))
    explain_html = (
        '<p class="ci-explain">У доли два 95% интервала. Первый, шире, отвечает на вопрос '
        f"«какова доля {CI_PROMPTS_EXPLAIN}»: он учитывает, что другие вопросы того же рода дали бы другой результат, "
        "и именно его стоит цитировать. Второй, уже, отвечает на вопрос "
        f"«что будет, {CI_RUNS_EXPLAIN}»: он показывает только шум повторов. "
        "Рядом с каждой долей указано, из скольких ответов она посчитана (k из n).</p>"
        + (f"<p>{_small_badge(n_prompts_total)}</p>" if _small_badge(n_prompts_total) else "")
    )
    return (
        '<section id="sec-scores" class="card">'
        '<div class="sec-head">'
        "<h2>Ключевые метрики видимости</h2>"
        f'<span class="sec-sub">Срез: <code>{_esc(scope)}</code> · нажмите на число, чтобы открыть ответы</span>'
        "</div>"
        + statement_html
        + explain_html
        + "".join(cards)
        + "</section>"
    )


def _avg_position_line(metric: Any, fallback: Any) -> str:
    """C5: average position is descriptive only (lists barely repeat between runs, R4 section 5)."""
    m = metric if isinstance(metric, dict) else {"value": fallback}
    val_txt = _fmt_val(m.get("value"), "position")
    btn = _render_trace_button(
        _esc(val_txt), _extract_id_list(m.get("den_ids")), _extract_id_list(m.get("num_ids")),
        label="Средняя позиция · Всего", metric_key="overall.avg_position", css_class="cell-val",
    )
    ci_txt = _fmt_ci(m.get("ci95"), "position")
    note = str(m.get("note") or "").strip() or (
        "описательная величина: списки почти не повторяются между прогонами, поэтому средний ранг не заголовочное число"
    )
    return (
        '<p class="descriptive-line"><strong>Средняя позиция (описательно):</strong> '
        f"{btn} · 95% ДИ {_esc(ci_txt)} · {_esc(_count_text(m, 'position'))}"
        f'<span class="cell-sub"> — {_esc(note)}</span></p>'
    )


def _answer_prompt_map(full: dict[str, Any]) -> dict[str, str]:
    """B5: answer_id -> prompt_id, to count prompts behind a slice."""
    out: dict[str, str] = {}
    for a in _as_list(full.get("answers")):
        if isinstance(a, dict) and a.get("answer_id") and a.get("prompt_id"):
            out[str(a["answer_id"])] = str(a["prompt_id"])
    return out


def _render_slice_table(
    full: dict[str, Any],
    group: str,
    first_col: str,
    describe: Any,
) -> str:
    """B5: one table for by_engine / by_intent / by_language.

    Every rate cell shows value, 95% interval and k из n; every row shows how many
    prompts and answers it rests on and is marked when it has fewer than 4 prompts.
    describe(key) -> (name_html, extra_td_html) adds per-group columns (intent stage).
    """
    metrics = _as_dict(full.get("metrics"))
    slices = _as_dict(metrics.get(group))
    if not slices:
        return f'<p class="empty-msg">{EMPTY}</p>'
    answer_prompt = _answer_prompt_map(full)
    headers = "".join(f'<th class="num">{_esc(label_ru)}</th>' for _, label_ru, _ in OVERALL_METRIC_SPECS)
    rows: list[str] = []
    for key, slice_metrics in sorted(slices.items()):
        sm = _as_dict(slice_metrics)
        name_html, extra_td = describe(str(key))
        mr = sm.get("mention_rate")
        n_prompts = _prompts_behind(mr, answer_prompt)
        n_answers = _fmt_int(mr.get("n")) if isinstance(mr, dict) else MISSING
        size_html = (
            f'<div class="cell-sub">промптов: {_esc(n_prompts if n_prompts is not None else MISSING)}'
            f" · ответов: {_esc(n_answers)}</div>{_small_badge(n_prompts)}"
        )
        cells = "".join(
            '<td class="num">'
            + _render_metric_cell(sm.get(mkey), kind, label=f"{label_ru} · {key}", metric_key=f"{group}.{key}.{mkey}")
            + "</td>"
            for mkey, label_ru, kind in OVERALL_METRIC_SPECS
        )
        row_cls = ' class="row-small"' if n_prompts is not None and n_prompts < SMALL_PROMPTS else ""
        rows.append(f'<tr{row_cls}><th scope="row">{name_html}{size_html}</th>{extra_td}{cells}</tr>')
    extra_th = "<th>Этап пути</th>" if group == "by_intent" else ""
    return (
        '<div class="table-wrap"><table class="data-table">'
        f"<thead><tr><th>{_esc(first_col)}</th>{extra_th}{headers}</tr></thead>"
        f'<tbody>{"".join(rows)}</tbody>'
        "</table></div>"
    )


def _slice_section(sec_id: str, title: str, sub: str, body: str) -> str:
    return (
        f'<section id="{sec_id}" class="card">'
        '<div class="sec-head">'
        f"<h2>{_esc(title)}</h2>"
        f'<span class="sec-sub">{_esc(sub)}</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_engines(full: dict[str, Any]) -> str:
    body = _render_slice_table(full, "by_engine", "Движок", lambda k: (f"<code>{_esc(k)}</code>", ""))
    return _slice_section(
        "sec-engines", "Метрики по движкам",
        "Оценки, 95% интервалы и число ответов по каждому ИИ-движку", body,
    )


def _render_intents(full: dict[str, Any]) -> str:
    intent_meta = {
        str(i["id"]): i for i in _as_list(full.get("intents")) if isinstance(i, dict) and i.get("id")
    }

    def describe(intent_id: str) -> tuple[str, str]:
        meta = intent_meta.get(intent_id, {})
        name = _fmt_text(meta.get("name") or intent_id)
        stage_raw = str(meta.get("journey_stage") or "").strip()
        stage_ru = STAGE_LABELS.get(stage_raw, stage_raw)
        stage = (
            f'<span class="badge badge-info">{_esc(stage_ru)}'
            + (f" ({_esc(stage_raw)})" if stage_ru != stage_raw else "")
            + "</span>"
            if stage_raw
            else f'<span class="muted">{MISSING}</span>'
        )
        name_html = f'<div class="intent-name">{_esc(name)}</div><div class="cell-sub"><code>{_esc(intent_id)}</code></div>'
        return name_html, f"<td>{stage}</td>"

    body = _render_slice_table(full, "by_intent", "Интент", describe)
    return _slice_section(
        "sec-intents", "Метрики по интентам",
        "Видимость по пользовательским сценариям (JTBD); строки меньше чем из 4 промптов только описательные", body,
    )


def _render_languages(full: dict[str, Any]) -> str:
    body = _render_slice_table(full, "by_language", "Язык", lambda k: (f"<code>{_esc(k)}</code>", ""))
    return _slice_section(
        "sec-languages", "Метрики по языкам промптов",
        "Те же метрики отдельно для каждого языка вопросов (metrics.by_language)", body,
    )


def _pp(value: Any) -> str:
    """B5: a half-width of a share in percentage points (п.п.), not percent."""
    num = _to_float(value)
    return f"±{num * 100:.1f} п.п." if num is not None else MISSING


def _render_precision(full: dict[str, Any]) -> str:
    """Precision table read as a budget trade-off, plus the sampling plan and its stop rule (B5 rewrite)."""
    metrics = _as_dict(full.get("metrics"))
    precision_table = [r for r in _as_list(metrics.get("precision_table")) if isinstance(r, dict)]
    variance = _as_dict(metrics.get("variance"))
    plan = _as_dict(full.get("plan"))
    target = _to_float(plan.get("target_halfwidth"))

    parts: list[str] = []
    if precision_table:
        # current design: measured prompts x engines x mean reps
        cur = (
            _to_float(variance.get("n_prompts")),
            _to_float(variance.get("mean_reps")),
            _to_float(variance.get("n_engines")),
        )
        cur_key = tuple(round(x) if x is not None else None for x in cur)
        rows_sorted = sorted(
            precision_table,
            key=lambda r: (_to_float(r.get("calls")) or 0.0, -(_to_float(r.get("expected_halfwidth")) or 0.0)),
        )
        meets = [
            r for r in rows_sorted
            if target is not None and (_to_float(r.get("expected_halfwidth")) or 9.0) <= target + 1e-12
        ]
        cheapest = meets[0] if meets else None
        has_runs = any(r.get("expected_halfwidth_runs") is not None for r in rows_sorted)
        rows: list[str] = []
        for row in rows_sorted:
            key = tuple(round(_to_float(row.get(k)) or -1) for k in ("prompts", "reps", "engines"))
            marks: list[str] = []
            cls: list[str] = []
            if key == cur_key:
                marks.append('<span class="badge badge-offer">как в этом замере</span>')
                cls.append("row-offer")
            if row is cheapest:
                marks.append('<span class="badge badge-pass">самый дешёвый с целевой точностью</span>')
            elif row in meets:
                marks.append('<span class="badge badge-muted">достигает цели</span>')
            runs_td = f'<td class="num">{_esc(_pp(row.get("expected_halfwidth_runs")))}</td>' if has_runs else ""
            cls_attr = f' class="{" ".join(cls)}"' if cls else ""
            rows.append(
                f"<tr{cls_attr}>"
                f'<td class="num"><strong>{_esc(_fmt_int(row.get("calls")))}</strong></td>'
                f'<td class="num">{_esc(_fmt_int(row.get("prompts")))}</td>'
                f'<td class="num">{_esc(_fmt_int(row.get("reps")))}</td>'
                f'<td class="num">{_esc(_fmt_int(row.get("engines")))}</td>'
                f'<td class="num"><strong>{_esc(_pp(row.get("expected_halfwidth")))}</strong></td>'
                f"{runs_td}"
                f'<td>{"".join(marks)}</td>'
                "</tr>"
            )
        if cheapest is not None:
            verdict = (
                f"Цель ±{target * 100:.1f} п.п. достигается впервые при {_fmt_int(cheapest.get('calls'))} вызовах "
                f"({_fmt_int(cheapest.get('prompts'))} промптов × {_fmt_int(cheapest.get('reps'))} повт. × "
                f"{_fmt_int(cheapest.get('engines'))} движк.)."
            )
        elif target is not None:
            verdict = f"Ни один вариант в таблице не даёт целевой точности ±{target * 100:.1f} п.п.; нужны новые промпты, а не только повторы."
        else:
            verdict = ""
        runs_th = f'<th class="num">± если повторить те же вопросы</th>' if has_runs else ""
        parts.append(
            "<h3>Сколько стоит точность: вызовы против ширины интервала</h3>"
            '<p class="ci-explain">Каждая строка — вариант запуска. Слева его цена в вызовах движков, справа '
            "ожидаемая полуширина 95% интервала доли упоминаний в процентных пунктах (п.п.), "
            "посчитанная по измеренному разбросу между промптами и внутри промпта. "
            "Строки отсортированы по цене. "
            f"{_esc(verdict)}</p>"
            '<div class="table-wrap"><table class="data-table precision-table">'
            "<thead><tr>"
            '<th class="num">Вызовов</th>'
            '<th class="num">Промптов</th>'
            '<th class="num">Повторов</th>'
            '<th class="num">Движков</th>'
            '<th class="num">± для вопросов такого рода</th>'
            f"{runs_th}"
            "<th></th>"
            "</tr></thead>"
            f'<tbody>{"".join(rows)}</tbody>'
            "</table></div>"
        )
    else:
        parts.append(f'<h3>Таблица точности</h3><p class="empty-msg">{EMPTY}</p>')

    if variance:
        def _f3(key: str) -> str:
            v = _to_float(variance.get(key))
            return f"{v:.3f}" if v is not None else MISSING

        parts.append(
            '<dl class="inline-stats">'
            f'<div><dt>Дисперсия между промптами</dt><dd>{_esc(_f3("between_prompt_var"))}</dd></div>'
            f'<div><dt>Дисперсия внутри промпта</dt><dd>{_esc(_f3("within_prompt_var"))}</dd></div>'
            f'<div><dt>ICC</dt><dd>{_esc(_f3("icc"))}</dd></div>'
            f'<div><dt>Ячеек (промпт × движок)</dt><dd>{_esc(_fmt_int(variance.get("n_cells")))}</dd></div>'
            "</dl>"
        )

    if plan:
        stop_raw = plan.get("stop_reason")
        stop_txt = (
            STOP_REASON_LABELS.get(str(stop_raw), str(stop_raw))
            if stop_raw is not None and str(stop_raw).strip() != ""
            else MISSING
        )
        last_hw = plan.get("last_halfwidth")
        rule = str(plan.get("rule") or "").strip()
        notes = [str(n) for n in _as_list(plan.get("notes")) if n is not None and str(n).strip()]
        parts.append(
            "<h3>План сэмплирования и правило остановки</h3>"
            + (f'<p class="plan-rule"><strong>Правило остановки:</strong> {_esc(rule)}</p>' if rule else "")
            + '<dl class="meta-grid">'
            f'<div><dt>Причина остановки</dt><dd><span class="badge badge-info">{_esc(stop_txt)}</span></dd></div>'
            f'<div><dt>Вызовов выполнено / бюджет</dt><dd>{_esc(_fmt_int(plan.get("calls_made")))} / {_esc(_fmt_int(plan.get("budget_calls")))}</dd></div>'
            f'<div><dt>Пилотных / макс. повторов</dt><dd>{_esc(_fmt_int(plan.get("pilot_reps")))} / {_esc(_fmt_int(plan.get("max_reps")))}</dd></div>'
            f'<div><dt>Цель / достигнуто (полуширина по повторам)</dt><dd>{_esc(_pp(plan.get("target_halfwidth")))} / {_esc(_pp(last_hw))}</dd></div>'
            f'<div><dt>Метод интервала в правиле</dt><dd>{_esc(_method_label(plan.get("run_method")))}</dd></div>'
            f'<div><dt>Всего ячеек в плане</dt><dd>{_esc(str(len(_as_list(plan.get("cells")))))}</dd></div>'
            "</dl>"
            + (f'<ul class="compact-list">{"".join(f"<li>{_esc(n)}</li>" for n in notes)}</ul>' if notes else "")
        )
    else:
        parts.append(f'<h3>План сэмплирования</h3><p class="empty-msg">{EMPTY}</p>')

    return (
        '<section id="sec-precision" class="card">'
        '<div class="sec-head">'
        "<h2>Точность замера и план выборки</h2>"
        '<span class="sec-sub">Компромисс между числом вызовов и шириной доверительного интервала</span>'
        "</div>"
        + "".join(parts)
        + "</section>"
    )


def _render_competitors(report: dict[str, Any], full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    overall = _as_dict(metrics.get("overall"))
    comp_list = _as_list(metrics.get("competitors"))
    if not comp_list:
        comp_list = _as_list(report.get("competitors"))

    offer_full = _as_dict(full.get("offer"))
    offer_top = _as_dict(report.get("offer"))
    offer_name = str(offer_full.get("name") or offer_top.get("name") or "").strip()

    rows_data: list[dict[str, Any]] = []
    has_offer_row = False
    for item in comp_list:
        if not isinstance(item, dict):
            continue
        if item.get("kind") == "institution":  # D5: universities are not ranked among club competitors
            continue
        ctype = str(item.get("type") or "direct")
        # C5: a look-alike of the offer is marked and never shown as the offer
        is_look = ctype == "lookalike" or bool(item.get("lookalike_of_offer")) or bool(item.get("declared_lookalike"))
        if is_look:
            ctype = "lookalike"
        is_offer = not is_look and (ctype == "offer" or (offer_name != "" and str(item.get("name") or "") == offer_name))
        if is_offer:
            has_offer_row = True
        rows_data.append(
            {
                "name": str(item.get("name") or MISSING),
                "type": "offer" if is_offer else ctype,
                "is_offer": is_offer,
                "mention_rate": item.get("mention_rate"),
                "top3_rate": item.get("top3_rate"),
                "avg_position": item.get("avg_position"),
            }
        )

    top_scores = _as_dict(report.get("scores"))
    if not has_offer_row and (overall or top_scores) and offer_name:
        offer_mr = overall.get("mention_rate") if "mention_rate" in overall else top_scores.get("mention_rate")
        offer_t3 = overall.get("top3_rate") if "top3_rate" in overall else top_scores.get("top3_rate")
        offer_pos_obj = overall.get("avg_position")
        offer_pos = (
            offer_pos_obj.get("value")
            if isinstance(offer_pos_obj, dict)
            else top_scores.get("avg_position")
        )
        rows_data.append(
            {
                "name": offer_name,
                "type": "offer",
                "is_offer": True,
                "mention_rate": offer_mr,
                "top3_rate": offer_t3,
                "avg_position": offer_pos,
            }
        )

    def _sort_key(item: dict[str, Any]) -> tuple[float, str]:
        mr = item["mention_rate"]
        val = _to_float(mr.get("value") if isinstance(mr, dict) else mr)
        return (-(val if val is not None else -1.0), item["name"])

    rows_data.sort(key=_sort_key)

    if not rows_data:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        tr_list: list[str] = []
        for idx, item in enumerate(rows_data):
            is_offer = item["is_offer"]
            row_cls = ' class="row-offer"' if is_offer else ""
            if item["type"] == "lookalike":
                row_cls = ' class="row-lookalike"'
            type_lbl, type_badge = COMPETITOR_TYPE_LABELS.get(
                item["type"], (item["type"], "badge-muted")
            )
            mr_obj = item["mention_rate"]
            t3_obj = item["top3_rate"]
            mr_val = _to_float(mr_obj.get("value") if isinstance(mr_obj, dict) else mr_obj)
            t3_val = _to_float(t3_obj.get("value") if isinstance(t3_obj, dict) else t3_obj)
            mr_pct = max(0.0, min(100.0, (mr_val or 0.0) * 100.0))
            t3_pct = max(0.0, min(100.0, (t3_val or 0.0) * 100.0))

            mr_cell = _render_metric_cell(
                mr_obj,
                "rate",
                label=f"Доля упоминаний · {item['name']}",
                metric_key=f"competitors.{idx}.mention_rate",
            )
            t3_cell = _render_metric_cell(
                t3_obj,
                "rate",
                label=f"Попадание в топ-3 · {item['name']}",
                metric_key=f"competitors.{idx}.top3_rate",
            )
            pos_txt = _fmt_val(item["avg_position"], "position")
            pos_cls = "num muted" if pos_txt == MISSING else "num"

            tr_list.append(
                f"<tr{row_cls}>"
                f'<th scope="row"><strong>{_esc(item["name"])}</strong></th>'
                f'<td><span class="badge {_esc(type_badge)}">{_esc(type_lbl)}</span></td>'
                "<td>"
                '<div class="comp-bars">'
                '<div class="comp-bar-row">'
                '<span class="comp-bar-lbl">Упом.</span>'
                f'<div class="hbar-track"><div class="hbar-fill{" hbar-offer" if is_offer else ""}" style="width:{mr_pct:.1f}%"></div></div>'
                "</div>"
                '<div class="comp-bar-row">'
                '<span class="comp-bar-lbl">Топ-3</span>'
                f'<div class="hbar-track"><div class="hbar-fill hbar-secondary{" hbar-offer-sec" if is_offer else ""}" style="width:{t3_pct:.1f}%"></div></div>'
                "</div>"
                "</div>"
                "</td>"
                f'<td class="num">{mr_cell}</td>'
                f'<td class="num">{t3_cell}</td>'
                f'<td class="{pos_cls}">{_esc(pos_txt)}</td>'
                "</tr>"
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr>"
            "<th>Игрок</th>"
            "<th>Тип</th>"
            "<th>Упоминания / Топ-3</th>"
            '<th class="num">Доля упоминаний</th>'
            '<th class="num">Топ-3</th>'
            '<th class="num">Ср. позиция</th>'
            "</tr></thead>"
            f'<tbody>{"".join(tr_list)}</tbody>'
            "</table></div>"
        )

    return (
        '<section id="sec-competitors" class="card">'
        '<div class="sec-head">'
        "<h2>Конкурентное окружение</h2>"
        '<span class="sec-sub">Прямые и непрямые альтернативы в non_branded ответах; строка предложения выделена</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_comparison(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    comp = _as_dict(metrics.get("comparison"))
    win_rate = _as_dict(comp.get("win_rate"))
    rows = _as_list(comp.get("rows"))

    prompt_map = {
        str(p["id"]): str(p.get("text") or "")
        for p in _as_list(full.get("prompts"))
        if isinstance(p, dict) and p.get("id")
    }

    if not comp or (not win_rate and not rows):
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        parts: list[str] = []
        if win_rate:
            wr_val = _fmt_val(win_rate.get("value"), "rate")
            wr_ci = _fmt_ci(win_rate.get("ci95"), "rate")
            wr_method = _method_label(win_rate.get("ci_method")) + " · " + _count_text(win_rate, "rate")
            den_ids = _extract_id_list(win_rate.get("den_ids"))
            num_ids = _extract_id_list(win_rate.get("num_ids"))
            wr_btn = _render_trace_button(
                _esc(wr_val),
                den_ids,
                num_ids,
                label="Доля побед в прямом сравнении (win_rate)",
                metric_key="comparison.win_rate",
                css_class="kpi-val" + (" muted" if wr_val == MISSING else ""),
            )
            note = str(win_rate.get("note") or "").strip()
            parts.append(
                '<div class="summary-strip">'
                '<div class="summary-main">'
                '<span class="kpi-label">Доля побед (win_rate)</span>'
                f"<div>{wr_btn}</div>"
                f'<div class="kpi-ci">95% ДИ: <strong>{_esc(wr_ci)}</strong> · {_esc(wr_method)}</div>'
                + (f'<div class="kpi-note">{_esc(note)}</div>' if note else "")
                + "</div>"
                f'<div class="summary-bar">{_render_interval_bar(win_rate.get("value"), win_rate.get("ci95"), "rate")}</div>'
                "</div>"
            )
        if rows:
            tr_list: list[str] = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                pid = str(row.get("prompt_id") or "")
                ptext = prompt_map.get(pid, "")
                comp_name = _fmt_text(row.get("competitor"))
                aids = _extract_id_list(row.get("answer_ids"))
                ans_btn = _render_trace_button(
                    f"Ответы ({len(aids)})",
                    aids,
                    aids,
                    label=f"Сравнение: {comp_name} ({pid})",
                    metric_key=f"comparison.rows.{pid}",
                    css_class="btn-chip",
                )
                tr_list.append(
                    "<tr>"
                    f'<td><code>{_esc(pid or MISSING)}</code>'
                    + (f'<div class="cell-sub">{_esc(ptext)}</div>' if ptext else "")
                    + "</td>"
                    f'<td><strong>{_esc(comp_name)}</strong></td>'
                    f'<td class="num">{_esc(_fmt_int(row.get("wins")))}</td>'
                    f'<td class="num">{_esc(_fmt_int(row.get("ties")))}</td>'
                    f'<td class="num">{_esc(_fmt_int(row.get("losses")))}</td>'
                    f'<td class="num">{_esc(_fmt_int(row.get("no_winner", 0)))}</td>'
                    f'<td class="num">{ans_btn}</td>'
                    "</tr>"
                )
            parts.append(
                '<div class="table-wrap"><table class="data-table">'
                "<thead><tr>"
                "<th>Промпт</th>"
                "<th>Конкурент</th>"
                '<th class="num">Победы</th>'
                '<th class="num">Ничьи</th>'
                '<th class="num">Поражения</th>'
                '<th class="num">Без победителя</th>'
                '<th class="num">Доказательства</th>'
                "</tr></thead>"
                f'<tbody>{"".join(tr_list)}</tbody>'
                "</table></div>"
            )
        else:
            parts.append(f'<p class="empty-msg">{EMPTY}</p>')
        body = "".join(parts)

    return (
        '<section id="sec-comparison" class="card">'
        '<div class="sec-head">'
        "<h2>Прямые сравнения</h2>"
        '<span class="sec-sub">Ответы движков на запросы «наше предложение против конкурента»</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_accuracy(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    acc = _as_dict(metrics.get("accuracy"))
    facts = _as_list(acc.get("facts"))
    error_rate = _as_dict(acc.get("error_rate"))

    claims_map = {
        str(c["id"]): str(c.get("text") or "")
        for c in _as_list(_as_dict(full.get("offer")).get("claims"))
        if isinstance(c, dict) and c.get("id")
    }

    if not acc:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        er_val = _fmt_val(error_rate.get("value"), "rate")
        er_ci = _fmt_ci(error_rate.get("ci95"), "rate")
        er_btn = _render_trace_button(
            _esc(er_val),
            _extract_id_list(error_rate.get("den_ids")),
            _extract_id_list(error_rate.get("num_ids")),
            label="Доля фактических ошибок (error_rate)",
            metric_key="accuracy.error_rate",
            css_class="cell-val" + (" muted" if er_val == MISSING else ""),
        )
        summary = (
            '<dl class="inline-stats">'
            f'<div><dt>Проверено фактов</dt><dd>{_esc(_fmt_int(acc.get("facts_checked")))}</dd></div>'
            f'<div><dt>Противоречий</dt><dd>{_esc(_fmt_int(acc.get("contradicted")))}</dd></div>'
            f'<div><dt>Устаревших</dt><dd>{_esc(_fmt_int(acc.get("stale")))}</dd></div>'
            f'<div><dt>Нет на странице</dt><dd>{_esc(_fmt_int(acc.get("not_on_page")))}</dd></div>'
            f'<div><dt>Доля ошибок (error_rate)</dt><dd>{er_btn} <span class="muted">ДИ {_esc(er_ci)} · '
            f'{_esc(_count_text(error_rate, "rate"))} фактов</span></dd></div>'
            "</dl>"
            + (f'<p class="kpi-note">{_esc(error_rate.get("note"))}</p>' if error_rate.get("note") else "")
        )

        if facts:
            tr_list: list[str] = []
            for f in facts:
                if not isinstance(f, dict):
                    continue
                status_raw = str(f.get("status") or "unknown")
                st_lbl, st_cls = FACT_STATUS_LABELS.get(status_raw, (status_raw, "badge-muted"))
                cid = f.get("claim_id")
                claim_cell = (
                    f'<code>{_esc(cid)}</code>'
                    + (f'<div class="cell-sub">{_esc(claims_map[str(cid)])}</div>' if str(cid) in claims_map else "")
                    if cid
                    else f'<span class="muted">{MISSING}</span>'
                )
                aid = str(f.get("answer_id") or "")
                ans_btn = (
                    _render_trace_button(
                        _esc(aid),
                        [aid],
                        [aid],
                        label=f"Факт: {str(f.get('text') or '')[:60]}",
                        metric_key=f"accuracy.fact.{aid}",
                        css_class="btn-chip",
                    )
                    if aid
                    else f'<span class="muted">{MISSING}</span>'
                )
                tr_list.append(
                    "<tr>"
                    f'<td>{_esc(_fmt_text(f.get("text")))}</td>'
                    f'<td><span class="badge {_esc(st_cls)}">{_esc(st_lbl)}</span></td>'
                    f'<td><code>{_esc(_fmt_text(f.get("engine")))}</code></td>'
                    f"<td>{claim_cell}</td>"
                    f'<td class="num">{ans_btn}</td>'
                    "</tr>"
                )
            table_html = (
                '<div class="table-wrap"><table class="data-table">'
                "<thead><tr>"
                "<th>Утверждение движка</th>"
                "<th>Статус</th>"
                "<th>Движок</th>"
                "<th>Факт на сайте</th>"
                '<th class="num">Ответ</th>'
                "</tr></thead>"
                f'<tbody>{"".join(tr_list)}</tbody>'
                "</table></div>"
            )
        else:
            table_html = f'<p class="empty-msg">{EMPTY}</p>'
        body = summary + table_html

    return (
        '<section id="sec-accuracy" class="card">'
        '<div class="sec-head">'
        "<h2>Точность фактов о предложении</h2>"
        '<span class="sec-sub">Сверка утверждений движков в brand_probe с фактами на страницах сайта</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_sources(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    sources = _as_list(metrics.get("sources"))
    n_answers_txt = _fmt_int(metrics.get("n_answers"))  # B5: denominator of source shares (real reports)

    if not sources:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        tr_list: list[str] = []
        for src in sources:
            if not isinstance(src, dict):
                continue
            domain = _fmt_text(src.get("domain"))
            count_txt = _fmt_int(src.get("count"))
            share_txt = _fmt_val(src.get("share"), "rate")
            src_aids = _extract_id_list(src.get("answer_ids"))
            if n_answers_txt != MISSING and count_txt != MISSING:  # B5: share with its n
                share_txt = f"{share_txt} ({count_txt} из {n_answers_txt} ответов)"
            if src_aids:  # B5: real sources carry answer_ids; make the count traceable
                count_html = _render_trace_button(
                    _esc(count_txt), src_aids, src_aids,
                    label=f"Ответы, где процитирован {domain}", metric_key=f"sources.{domain}", css_class="btn-chip",
                )
            else:
                count_html = _esc(count_txt)
            mo = src.get("mentions_offer")
            if mo is True:
                mo_html = '<span class="badge badge-pass">Да</span>'
            elif mo is False:
                mo_html = '<span class="badge badge-fail">Нет</span>'
            else:
                mo_html = f'<span class="muted">{MISSING}</span>'
            urls = _as_list(src.get("urls"))
            if urls:
                url_links = "<br>".join(_render_link(u, css_class="url-link") for u in urls)
            else:
                url_links = f'<span class="muted">{EMPTY}</span>'
            tr_list.append(
                "<tr>"
                f'<td><strong><code>{_esc(domain)}</code></strong></td>'
                f'<td class="num">{count_html}</td>'
                f'<td class="num">{_esc(share_txt)}</td>'
                f"<td>{mo_html}</td>"
                f'<td class="url-cell">{url_links}</td>'
                "</tr>"
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr>"
            "<th>Домен</th>"
            '<th class="num">Цитирований</th>'
            '<th class="num">Доля</th>'
            "<th>Упоминает предложение</th>"
            "<th>Примеры URL</th>"
            "</tr></thead>"
            f'<tbody>{"".join(tr_list)}</tbody>'
            "</table></div>"
        )

    return (
        '<section id="sec-sources" class="card">'
        '<div class="sec-head">'
        "<h2>Цитируемые источники</h2>"
        '<span class="sec-sub">Домены, на которые опираются ответы ИИ, и присутствие предложения на них</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_readiness(full: dict[str, Any]) -> str:
    readiness = _as_dict(full.get("readiness"))
    checks = _as_list(readiness.get("checks"))

    if not readiness:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        score_txt = _fmt_val(readiness.get("score"), "rate")
        checked_at = _fmt_text(readiness.get("checked_at"))
        r_url = readiness.get("url")
        summary = (
            '<dl class="inline-stats">'
            f'<div><dt>Оценка готовности</dt><dd><strong>{_esc(score_txt)}</strong></dd></div>'
            f'<div><dt>Проверенный URL</dt><dd>{_render_link(r_url)}</dd></div>'
            f'<div><dt>Время проверки</dt><dd><code>{_esc(checked_at)}</code></dd></div>'
            "</dl>"
            + (f'<p class="kpi-note">Правило оценки: {_esc(readiness.get("score_rule"))}</p>' if readiness.get("score_rule") else "")
        )
        if checks:
            tr_list: list[str] = []
            for chk in checks:
                if not isinstance(chk, dict):
                    continue
                cid = str(chk.get("id") or "")
                label = _fmt_text(chk.get("label") or cid)
                st_raw = str(chk.get("status") or "info")
                st_lbl, st_cls = READINESS_STATUS_LABELS.get(st_raw, (st_raw, "badge-muted"))
                detail = _fmt_text(chk.get("detail"))
                ev_url = chk.get("evidence_url")
                ev_html = (
                    _render_link(ev_url, css_class="url-link")
                    if ev_url
                    else f'<span class="muted">{MISSING}</span>'
                )
                tr_list.append(
                    "<tr>"
                    f'<td><strong>{_esc(label)}</strong>'
                    + (f'<div class="cell-sub"><code>{_esc(cid)}</code></div>' if cid else "")
                    + "</td>"
                    f'<td><span class="badge {_esc(st_cls)}">{_esc(st_lbl)}</span></td>'
                    f"<td>{_esc(detail)}</td>"
                    f'<td class="url-cell">{ev_html}</td>'
                    "</tr>"
                )
            table_html = (
                '<div class="table-wrap"><table class="data-table">'
                "<thead><tr>"
                "<th>Проверка</th>"
                "<th>Статус</th>"
                "<th>Результат</th>"
                "<th>Источник / URL</th>"
                "</tr></thead>"
                f'<tbody>{"".join(tr_list)}</tbody>'
                "</table></div>"
            )
        else:
            table_html = f'<p class="empty-msg">{EMPTY}</p>'
        body = summary + table_html

    return (
        '<section id="sec-readiness" class="card">'
        '<div class="sec-head">'
        "<h2>Техническая готовность сайта</h2>"
        '<span class="sec-sub">Проверки доступности и извлекаемости контента для ИИ-систем</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_gaps(report: dict[str, Any], full: dict[str, Any]) -> str:
    gaps = _as_list(full.get("gaps"))
    if not gaps:
        gaps = _as_list(report.get("top_gaps"))

    if not gaps:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        cards: list[str] = ['<div class="stack-list">']
        for g in gaps:
            if isinstance(g, str):
                cards.append(f'<article class="item-card"><p class="item-body">{_esc(g)}</p></article>')
                continue
            if not isinstance(g, dict):
                continue
            gid = str(g.get("id") or "")
            sev_raw = str(g.get("severity") or "")
            sev_lbl, sev_cls = SEVERITY_LABELS.get(sev_raw, (sev_raw or MISSING, "badge-muted"))
            kind_raw = str(g.get("kind") or "")
            criterion = _fmt_text(g.get("criterion"))
            what_comp = _fmt_text(g.get("what_compared"))
            finding = _fmt_text(g.get("finding"))
            offer_val = g.get("offer_value")
            comp_vals = _as_list(g.get("competitor_values"))
            data_points = [str(dp) for dp in _as_list(g.get("data_points")) if dp is not None and str(dp).strip()]
            ev_urls = [str(u) for u in _as_list(g.get("evidence_urls")) if u is not None and str(u).strip()]
            aids = _extract_id_list(g.get("answer_ids"))

            comp_html = ""
            if offer_val or comp_vals:
                cv_parts: list[str] = []
                if offer_val:
                    cv_parts.append(f"<li><strong>Наше предложение:</strong> {_esc(offer_val)}</li>")
                for cv in comp_vals:
                    if isinstance(cv, dict):
                        cv_parts.append(
                            f'<li><strong>{_esc(_fmt_text(cv.get("name")))}:</strong> {_esc(_fmt_text(cv.get("value")))}</li>'
                        )
                if cv_parts:
                    comp_html = f'<ul class="compact-list">{"".join(cv_parts)}</ul>'

            dp_html = ""
            if data_points:
                dp_items = "".join(f"<li>{_esc(dp)}</li>" for dp in data_points)
                dp_html = (
                    '<div class="sub-block">'
                    '<div class="sub-label">Точки данных</div>'
                    f'<ul class="compact-list">{dp_items}</ul>'
                    "</div>"
                )

            ev_html = ""
            if ev_urls:
                ev_items = "".join(f"<li>{_render_link(u, css_class='url-link')}</li>" for u in ev_urls)
                ev_html = (
                    '<div class="sub-block">'
                    '<div class="sub-label">Ссылки на доказательства</div>'
                    f'<ul class="compact-list">{ev_items}</ul>'
                    "</div>"
                )

            ans_html = (
                '<div class="item-actions">'
                + _render_trace_button(
                    f"Показать ответы ({len(aids)})",
                    aids,
                    aids,
                    label=f"Разрыв: {criterion}",
                    metric_key=f"gaps.{gid}",
                    css_class="btn-chip",
                )
                + "</div>"
                if aids
                else ""
            )

            cards.append(
                (f'<article class="item-card" id="gap-{_esc(gid)}">' if gid else '<article class="item-card">')
                + '<div class="item-head">'
                '<div class="badges">'
                f'<span class="badge {_esc(sev_cls)}">Важность: {_esc(sev_lbl)}</span>'
                + (f'<span class="badge badge-muted">{_esc(GAP_KIND_LABELS.get(kind_raw, kind_raw))} ({_esc(kind_raw)})</span>' if kind_raw else "")
                + (f'<code>{_esc(gid)}</code>' if gid else "")
                + "</div>"
                f"{ans_html}"
                "</div>"
                f'<h3 class="item-title">{_esc(criterion)}</h3>'
                f'<div class="item-meta"><strong>Что сравнивается:</strong> {_esc(what_comp)}</div>'
                f'<p class="item-body">{_esc(finding)}</p>'
                f"{comp_html}"
                f"{dp_html}"
                f"{_gap_reason_quotes(g)}"
                f"{_gap_url_check(g)}"
                f"{ev_html}"
                "</article>"
            )
        cards.append("</div>")
        body = "".join(cards)

    return (
        '<section id="sec-gaps" class="card">'
        '<div class="sec-head">'
        "<h2>Найденные разрывы</h2>"
        '<span class="sec-sub">Подтверждённые расхождения с конкурентами и источниками</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _single_answer_button(aid: str, label: str) -> str:
    """C5: a one-answer trace button (the raw answer one click away)."""
    return _render_trace_button(_esc(aid), [aid], [aid], label=label, metric_key=f"answer.{aid}", css_class="btn-chip")


def _gap_reason_quotes(g: dict[str, Any]) -> str:
    """C5: gap kind `reason`: short quotes from the answers, with engine and answer id."""
    reasons = _as_dict(g.get("reasons"))
    if not reasons:
        return ""
    items: list[str] = []
    leader = str(g.get("leader") or "")
    for brand in sorted(reasons, key=lambda b: (b != leader, str(b))):
        for q in _as_list(reasons.get(brand))[:5]:
            if not isinstance(q, dict):
                continue
            aid = str(q.get("answer_id") or "")
            btn = _single_answer_button(aid, f"Довод: {brand}") if aid else ""
            items.append(
                f"<li><strong>{_esc(brand)}</strong>: «{_esc(_fmt_text(q.get('quote')))}» "
                f'<span class="cell-sub">{_esc(_fmt_text(q.get("engine")))}</span> {btn}</li>'
            )
    if not items:
        return ""
    return (
        '<div class="sub-block reason-quotes"><div class="sub-label">Цитаты из ответов (почему рекомендован лидер, '
        f'что сказано о предложении)</div><ul class="compact-list">{"".join(items)}</ul></div>'
    )


def _url_check_rows(check: dict[str, Any]) -> str:
    rows: list[str] = []
    for x in _as_list(check.get("bad")):
        if not isinstance(x, dict):
            continue
        state = str(x.get("state") or "")
        rows.append(
            f"<tr><td>{_render_link(x.get('url'), css_class='url-link')}</td>"
            f"<td>{_esc(URL_STATE_LABELS.get(state, state or MISSING))}</td>"
            f'<td class="num">{_esc(_fmt_int(x.get("status")))}</td>'
            f"<td>{_render_link(x.get('final_url'), css_class='url-link') if x.get('final_url') and x.get('final_url') != x.get('url') else ''}</td>"
            f'<td class="num">{_esc(_fmt_int(x.get("count")))}</td>'
            f"<td>{'да' if x.get('near_offer') else 'нет'}</td>"
            f"<td>{_esc(_fmt_text(x.get('reason_ru')) if x.get('reason_ru') else '')}</td></tr>"
        )
    sm = _as_dict(check.get("summary"))
    summary = ", ".join(
        f"{lbl}: {_fmt_int(sm.get(k))}" for k, lbl in (("checked", "проверено"), ("ok", "открываются"),
                                                    ("dead", "не открываются"), ("redirected_away", "уводят"),
                                                    ("not_checked", "не проверены")) if k in sm
    )
    table = (
        '<div class="table-wrap"><table class="data-table url-check"><thead><tr><th>Ссылка</th><th>Состояние</th>'
        '<th class="num">HTTP</th><th>Куда ведёт</th><th class="num">Ответов</th><th>Рядом с предложением</th>'
        f'<th>Причина</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        if rows else ""
    )
    return (f'<p class="item-meta">{_esc(summary)}</p>' if summary else "") + table


def _gap_url_check(g: dict[str, Any]) -> str:
    check = _as_dict(g.get("cited_url_check"))
    if not check:
        return ""
    return '<div class="sub-block"><div class="sub-label">Проверка цитируемых ссылок</div>' + _url_check_rows(check) + "</div>"


def _render_recommendations(full: dict[str, Any]) -> str:
    recs = [r for r in _as_list(full.get("recommendations")) if isinstance(r, dict)]
    known_gaps = {str(g.get("id")) for g in _as_list(full.get("gaps")) if isinstance(g, dict) and g.get("id")}
    recs.sort(key=lambda r: (r.get("priority") if isinstance(r.get("priority"), (int, float)) else 999, str(r.get("id") or "")))

    if not recs:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        cards: list[str] = ['<div class="stack-list">']
        for rec in recs:
            rid = str(rec.get("id") or "")
            prio = rec.get("priority")
            prio_txt = f"P{int(prio)}" if isinstance(prio, (int, float)) and not isinstance(prio, bool) else MISSING
            kind_raw = str(rec.get("kind") or "do")
            kind_lbl, kind_cls = REC_KIND_LABELS.get(kind_raw, (kind_raw, "badge-muted"))
            action = _fmt_text(rec.get("action"))
            why = _fmt_text(rec.get("why"))
            effort_raw = str(rec.get("effort") or "")
            effort_txt = EFFORT_LABELS.get(effort_raw, effort_raw) if effort_raw else MISSING
            effect = _fmt_text(rec.get("expected_effect"))
            # C5: a recommendation never promises an effect size (DECISIONS R4); flag one if the text carries it
            effect_flag = (
                '<div class="badge badge-warn effect-size-flag">в тексте есть число эффекта: это не обещание, '
                "размер эффекта неизвестен до повторного замера</div>"
                if _EFFECT_NUMBER.search(effect) else ""
            )
            days = rec.get("remeasure_after_days")
            days_txt = f"через {_fmt_int(days)} дн." if days is not None else MISSING

            evidence_list = [e for e in _as_list(rec.get("evidence")) if isinstance(e, dict)]
            if evidence_list:
                ev_items: list[str] = []
                for ev in evidence_list:
                    src_name = _fmt_text(ev.get("source"))
                    ev_url = ev.get("url")
                    ev_res = _fmt_text(ev.get("result"))
                    link_html = _render_link(ev_url, label=src_name, css_class="url-link") if ev_url else _esc(src_name)
                    lvl = str(ev.get("evidence_level") or "")
                    st = str(ev.get("source_type") or "")
                    meta = (  # C5: level, setting and source type of every evidence item
                        f'<div class="cell-sub ev-meta">уровень доказательности: {_esc(LEVEL_LABELS.get(lvl, lvl or MISSING))}'
                        f" · тип источника: {_esc(SOURCE_TYPE_LABELS.get(st, st or MISSING))}"
                        f" · условия: {_esc(_fmt_text(ev.get('evidence_setting')))}"
                        + (f" · <code>{_esc(ev.get('evidence_id'))}</code>" if ev.get("evidence_id") else "")
                        + "</div>"
                    )
                    ev_items.append(
                        f"<li><strong>{link_html}</strong> — {_esc(ev_res)}{meta}</li>"
                    )
                ev_block = (
                    '<div class="sub-block">'
                    '<div class="sub-label">Доказательная база</div>'
                    f'<ul class="compact-list">{"".join(ev_items)}</ul>'
                    "</div>"
                )
            else:
                ev_block = (
                    '<div class="sub-block">'
                    '<div class="sub-label">Доказательная база</div>'
                    f'<p class="muted">{EMPTY}</p>'
                    "</div>"
                )

            # B5: link a recommendation to the gaps that triggered it and to its evidence-base ids
            gap_ids = _extract_id_list(rec.get("gap_ids"))
            ev_ids = _extract_id_list(rec.get("evidence_ids"))
            refs_block = ""
            if gap_ids or ev_ids:
                gap_links = ", ".join(
                    f'<a href="#gap-{_esc(g)}">{_esc(g)}</a>' if g in known_gaps else f"<code>{_esc(g)}</code>"
                    for g in gap_ids
                )
                refs_block = (
                    '<div class="sub-block"><div class="sub-label">Основание</div><p class="item-meta">'
                    + (f"Разрывы: {gap_links}" if gap_ids else "")
                    + (" · " if gap_ids and ev_ids else "")
                    + (f'Записи базы экспериментов: {", ".join(f"<code>{_esc(e)}</code>" for e in ev_ids)}' if ev_ids else "")
                    + "</p></div>"
                )
            dps = [str(dp) for dp in _as_list(rec.get("data_points")) if dp is not None and str(dp).strip()]
            dp_block = ""
            if dps:
                dp_block = (
                    '<div class="sub-block">'
                    '<div class="sub-label">Данные замера</div>'
                    f'<ul class="compact-list">{"".join(f"<li>{_esc(x)}</li>" for x in dps)}</ul>'
                    "</div>"
                )

            cards.append(
                f'<article class="item-card rec-{_esc(kind_raw)}">'
                '<div class="item-head">'
                '<div class="badges">'
                f'<span class="badge badge-prio">{_esc(prio_txt)}</span>'
                f'<span class="badge {_esc(kind_cls)}">{_esc(kind_lbl)}</span>'
                + (f'<code>{_esc(rid)}</code>' if rid else "")
                + "</div>"
                "</div>"
                f'<h3 class="item-title">{_esc(action)}</h3>'
                f'<p class="item-body"><strong>Почему:</strong> {_esc(why)}</p>'
                '<dl class="inline-stats">'
                f'<div><dt>Усилия</dt><dd>{_esc(effort_txt)}</dd></div>'
                f'<div><dt>Чего ждать (размер эффекта не обещаем)</dt><dd>{_esc(effect)}{effect_flag}</dd></div>'
                f'<div><dt>Повторный замер</dt><dd>{_esc(days_txt)}</dd></div>'
                "</dl>"
                f"{_rec_engine_block(rec)}"
                f"{refs_block}"
                f"{dp_block}"
                f"{ev_block}"
                "</article>"
            )
        cards.append("</div>")
        body = "".join(cards)

    return (
        '<section id="sec-recommendations" class="card">'
        '<div class="sec-head">'
        "<h2>Рекомендации</h2>"
        '<span class="sec-sub">Только действия со ссылками на эксперименты и данные замера</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _rec_engine_block(rec: dict[str, Any]) -> str:
    """C5: for which engines a recommendation applies and for which not (with the reason)."""
    applies = [str(e) for e in _as_list(rec.get("applies_to_engines")) if e is not None]
    not_for = _as_list(rec.get("not_for_engines"))
    note = str(rec.get("engine_scope_note") or "").strip()
    if "applies_to_engines" not in rec and "not_for_engines" not in rec:
        return ""
    nf_items = []
    for x in not_for:
        if isinstance(x, dict):
            nf_items.append(f"<li><code>{_esc(_fmt_text(x.get('engine')))}</code>: {_esc(_fmt_text(x.get('reason')))}</li>")
        elif x is not None:
            nf_items.append(f"<li><code>{_esc(x)}</code></li>")
    return (
        '<div class="sub-block rec-engines"><div class="sub-label">Движки</div>'
        f'<p class="item-meta"><strong>Для:</strong> {_esc(", ".join(applies) if applies else "не указано")}</p>'
        + (f'<div class="item-meta"><strong>Не для:</strong><ul class="compact-list">{"".join(nf_items)}</ul></div>'
           if nf_items else '<p class="item-meta"><strong>Не для:</strong> исключений нет</p>')
        + (f'<p class="cell-sub">{_esc(note)}</p>' if note else "")
        + "</div>"
    )


def _format_exp_measurement(obj: Any, kind: str) -> str:
    if not isinstance(obj, dict) or obj.get("value") is None:
        return f'<span class="muted">{MISSING}</span>'
    val_txt = _fmt_val(obj.get("value"), kind)
    ci_txt = _fmt_ci(obj.get("ci95"), kind)
    n_txt = _fmt_int(obj.get("n"))
    sub_parts: list[str] = []
    if ci_txt != MISSING:
        sub_parts.append(ci_txt)
    if n_txt != MISSING:
        sub_parts.append(f"n={n_txt}")
    sub = f'<div class="cell-ci">{_esc(" · ".join(sub_parts))}</div>' if sub_parts else ""
    return f"<strong>{_esc(val_txt)}</strong>{sub}"


def _render_experiments(full: dict[str, Any]) -> str:
    experiments = [e for e in _as_list(full.get("experiments")) if isinstance(e, dict)]

    if not experiments:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        tr_list: list[str] = []
        for exp in experiments:
            eid = str(exp.get("id") or "")
            title = str(exp.get("title") or "").strip()
            hypothesis = _fmt_text(exp.get("hypothesis"))
            change = _fmt_text(exp.get("change"))
            metric_name = str(exp.get("metric") or "")
            kind = _metric_kind(metric_name)

            baseline_html = _format_exp_measurement(exp.get("baseline"), kind)
            mde_txt = _fmt_val(exp.get("mde"), kind)
            followup_html = _format_exp_measurement(exp.get("followup"), kind)

            st_raw = str(exp.get("status") or "")
            st_lbl, st_cls = EXP_STATUS_LABELS.get(st_raw, (st_raw or MISSING, "badge-muted"))
            verdict_txt = _fmt_text(exp.get("verdict"))
            verdict_cls = "muted" if verdict_txt == MISSING else ""
            # C5: effect verdict in words, its reason and the control's movement next to it
            v_raw = str(exp.get("verdict") or "")
            if v_raw:
                v_lbl, v_cls = EFFECT_VERDICT_LABELS.get(v_raw, (v_raw, "badge-muted"))
                cm = _as_dict(exp.get("control_movement"))
                verdict_html = (
                    f'<span class="badge {v_cls}">{_esc(v_lbl)} ({_esc(v_raw)})</span>'
                    + (f'<div class="cell-sub">{_esc(exp.get("verdict_reason"))}</div>' if exp.get("verdict_reason") else "")
                    + (f'<div class="cell-sub">{_esc(cm.get("text"))}</div>' if cm.get("text") else "")
                )
            else:
                verdict_html = (f'<span class="muted">{MISSING}</span>'
                                '<div class="cell-sub">вердикт появится после повторного замера: signal / noise / underpowered</div>')
            treated = _extract_id_list(exp.get("treated_prompt_ids"))
            control = _extract_id_list(exp.get("control_prompt_ids"))
            prompts_html = (
                f'<div><strong>опыт:</strong> {_esc(", ".join(treated) or MISSING)}</div>'
                f'<div><strong>контроль:</strong> {_esc(", ".join(control) or "нет контрольных промптов")}</div>'
                + (f'<div class="cell-sub">{_esc(exp.get("control_note"))}</div>' if exp.get("control_note") else "")
                + (f'<div class="cell-sub">контроль по конкурентам: {_esc(_fmt_val(_as_dict(exp.get("control")).get("baseline"), "rate"))} '
                   f'→ {_esc(_fmt_val(_as_dict(exp.get("control")).get("followup"), "rate"))}</div>' if _as_dict(exp.get("control")) else "")
            )
            pw = _as_dict(exp.get("power"))
            if pw:
                pw_v = str(pw.get("verdict") or "")
                pw_lbl, pw_cls = POWER_LABELS.get(pw_v, (pw_v or MISSING, "badge-muted"))
                power_html = (
                    f'<span class="badge {pw_cls}">{_esc(pw_lbl)}</span>'
                    f'<div class="cell-sub">нужно прогонов на сторону: {_esc(_fmt_int(pw.get("runs_needed_per_side")))}'
                    f' · есть: {_esc(_fmt_int(pw.get("runs_available")))}'
                    f' · MDE: {_esc(_fmt_val(pw.get("mde"), "rate"))}'
                    f' · планируемый эффект: {_esc(_fmt_val(pw.get("effect"), "rate"))}</div>'
                )
            else:
                power_html = f'<span class="muted">{MISSING}</span>'
            base_id = str(exp.get("baseline_measurement_id") or _as_dict(exp.get("before")).get("measurement_id") or "")
            baseline_html = (f'<div class="cell-sub"><code>{_esc(base_id or MISSING)}</code></div>' + baseline_html)

            hyp_head = (
                f'<strong>{_esc(title)}</strong><div class="cell-sub">{_esc(hypothesis)}</div>'
                if title
                else _esc(hypothesis)
            )
            id_line = f'<div class="cell-sub"><code>{_esc(eid)}</code></div>' if eid else ""

            tr_list.append(
                "<tr>"
                f"<td>{hyp_head}{id_line}</td>"
                f"<td>{_esc(change)}</td>"
                f"<td>{prompts_html}</td>"
                f'<td><code>{_esc(metric_name or MISSING)}</code></td>'
                f'<td class="num">{baseline_html}</td>'
                f'<td class="num">{_esc(mde_txt)}</td>'
                f"<td>{power_html}</td>"
                f'<td class="num">{followup_html}</td>'
                f'<td><span class="badge {_esc(st_cls)}">{_esc(st_lbl)}</span></td>'
                f'<td class="{verdict_cls}">{verdict_html}</td>'
                "</tr>"
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr>"
            "<th>Гипотеза</th>"
            "<th>Изменение</th>"
            "<th>Промпты</th>"
            "<th>Метрика</th>"
            '<th class="num">Базовый замер</th>'
            '<th class="num">MDE</th>'
            "<th>Мощность</th>"
            '<th class="num">Повторный замер</th>'
            "<th>Статус</th>"
            "<th>Вердикт</th>"
            "</tr></thead>"
            f'<tbody>{"".join(tr_list)}</tbody>'
            "</table></div>"
        )

    return (
        '<section id="sec-experiments" class="card">'
        '<div class="sec-head">'
        "<h2>Журнал экспериментов</h2>"
        '<span class="sec-sub">Гипотезы для проверки повторным замером с контролем дрейфа</span>'
        "</div>"
        + _render_feasible(full)
        + f"{body}"
        "</section>"
    )


def _collect_cited_urls(answer: dict[str, Any], parsed: dict[str, Any]) -> list[str]:
    seen: set[str] = set()
    urls: list[str] = []
    for u in _as_list(parsed.get("cited_urls")):
        if isinstance(u, str) and u.strip() and u.strip() not in seen:
            seen.add(u.strip())
            urls.append(u.strip())
    for c in _as_list(answer.get("citations")):
        if isinstance(c, dict):
            u = c.get("url")
            if isinstance(u, str) and u.strip() and u.strip() not in seen:
                seen.add(u.strip())
                urls.append(u.strip())
    return urls


def _render_answers(full: dict[str, Any]) -> str:
    answers = [a for a in _as_list(full.get("answers")) if isinstance(a, dict)]

    if not answers:
        return (
            '<section id="sec-answers" class="card">'
            '<div class="sec-head">'
            "<h2>Сырые ответы движков</h2>"
            '<span class="sec-sub">Исходные тексты ответов, цитируемые ссылки и разобранные бренды</span>'
            "</div>"
            f'<p class="empty-msg">{EMPTY}</p>'
            "</section>"
        )

    engines = sorted({str(a.get("engine") or "") for a in answers if a.get("engine")})
    prompt_seen: dict[str, str] = {}
    for a in answers:
        pid = str(a.get("prompt_id") or "")
        if pid and pid not in prompt_seen:
            prompt_seen[pid] = str(a.get("prompt_text") or "")

    engine_opts = ['<option value="">Все движки</option>'] + [
        f'<option value="{_esc(e)}">{_esc(e)}</option>' for e in engines
    ]
    prompt_opts = ['<option value="">Все промпты</option>']
    for pid, ptext in prompt_seen.items():
        short_text = ptext[:70] + ("…" if len(ptext) > 70 else "")
        opt_lbl = f"{pid}: {short_text}" if short_text else pid
        prompt_opts.append(f'<option value="{_esc(pid)}">{_esc(opt_lbl)}</option>')

    filters_html = (
        '<div class="filters-bar">'
        '<label class="filter-field">'
        "<span>Движок</span>"
        f'<select id="filter-engine">{"".join(engine_opts)}</select>'
        "</label>"
        '<label class="filter-field filter-wide">'
        "<span>Промпт</span>"
        f'<select id="filter-prompt">{"".join(prompt_opts)}</select>'
        "</label>"
        '<label class="filter-field">'
        "<span>Упоминание предложения</span>"
        '<select id="filter-mentioned">'
        '<option value="">Все ответы</option>'
        '<option value="true">Предложение упомянуто</option>'
        '<option value="false">Не упомянуто</option>'
        "</select>"
        "</label>"
        f'<div class="filter-count" id="answers-count">Показано {len(answers)} из {len(answers)}</div>'
        "</div>"
    )

    cards: list[str] = ['<div id="answers-list" class="stack-list">']
    for ans in answers:
        aid = str(ans.get("answer_id") or "")
        eng = str(ans.get("engine") or "")
        model = _fmt_text(ans.get("model"))
        pid = str(ans.get("prompt_id") or "")
        rep = _fmt_int(ans.get("rep"))
        ptext = _fmt_text(ans.get("prompt_text"))
        raw_text = str(ans.get("raw_text") or "")
        parsed = _as_dict(ans.get("parsed"))
        mentioned = bool(parsed.get("offer_mentioned"))
        mentioned_attr = "true" if mentioned else "false"
        mention_badge = (
            '<span class="badge badge-pass">Упомянуто'
            + (f' (#{_esc(_fmt_int(parsed.get("offer_position")))})' if parsed.get("offer_position") is not None else "")
            + "</span>"
            if mentioned
            else '<span class="badge badge-muted">Не упомянуто</span>'
        )
        raw_len = len(raw_text)

        cited_urls = _collect_cited_urls(ans, parsed)
        if cited_urls:
            urls_html = "".join(f"<li>{_render_link(u, css_class='url-link')}</li>" for u in cited_urls)
            cited_block = f'<ul class="compact-list">{urls_html}</ul>'
        else:
            cited_block = f'<span class="muted">{EMPTY}</span>'

        brands = [b for b in _as_list(parsed.get("brands")) if isinstance(b, dict)]
        brands.sort(key=lambda b: b.get("position") if isinstance(b.get("position"), (int, float)) else 9999)
        if brands:
            b_items: list[str] = []
            for b in brands:
                bpos = _fmt_int(b.get("position"))
                bname = _fmt_text(b.get("name_raw"))
                is_off = bool(b.get("is_offer"))
                cls = "brand-pill brand-pill-offer" if is_off else "brand-pill"
                b_items.append(f'<li class="{cls}">#{_esc(bpos)} {_esc(bname)}</li>')
            brands_block = f'<ol class="brand-list">{"".join(b_items)}</ol>'
        else:
            brands_block = f'<span class="muted">{EMPTY}</span>'

        cards.append(
            f'<article class="answer-card" data-answer-id="{_esc(aid)}" '
            f'data-engine="{_esc(eng)}" data-prompt-id="{_esc(pid)}" '
            f'data-mentioned="{mentioned_attr}">'
            '<div class="answer-head">'
            '<div class="badges">'
            f'<code>{_esc(aid or MISSING)}</code>'
            f'<span class="badge badge-info">{_esc(eng or MISSING)}</span>'
            f'<span class="badge badge-muted">{_esc(model)}</span>'
            f'<span class="badge badge-muted">{_esc(pid or MISSING)} · повтор #{_esc(rep)}</span>'
            f"{mention_badge}"
            "</div>"
            "</div>"
            f'<div class="answer-prompt"><strong>Промпт:</strong> {_esc(ptext)}</div>'
            # D5: the text is embedded once (report-data JSON) and filled in by id when the page opens
            + (f'<p class="error-row"><span class="badge badge-warn">{_esc(ERROR_WORDS.get(str(ans.get("error_category")), "ошибка сбора"))}</span> '
               f'{_esc(_fmt_text(ans.get("error_text")))}</p>' if ans.get("error_category") else
               f'<pre class="raw-text" data-fill="raw" data-answer-id="{_esc(aid)}">[текст ответа, {raw_len} символов, '
               "загружается из встроенных данных страницы]</pre>")
            + 
            '<div class="answer-meta-grid">'
            f'<div><div class="sub-label">Разобранные бренды (по порядку)</div>{brands_block}</div>'
            f'<div><div class="sub-label">Цитируемые URL</div>{cited_block}</div>'
            "</div>"
            "</article>"
        )
    cards.append("</div>")
    cards.append('<p id="answers-empty-filter" class="empty-msg" hidden>Нет ответов по выбранным фильтрам</p>')

    return (
        '<section id="sec-answers" class="card">'
        '<div class="sec-head">'
        "<h2>Сырые ответы движков</h2>"
        '<span class="sec-sub">Полная трассируемость: фильтр по движку, промпту и упоминанию предложения</span>'
        "</div>"
        f"{filters_html}"
        + "".join(cards)
        + "</section>"
    )


CSS = """
:root {
  --bg: #f6f7f9;
  --surface: #ffffff;
  --surface-alt: #f0f2f6;
  --border: #d8dee6;
  --text: #161b22;
  --text-muted: #57606a;
  --accent: #0969da;
  --accent-soft: #ddf4ff;
  --offer-bg: #eef6ff;
  --offer-border: #0969da;
  --pass-bg: #dafbe1;
  --pass-fg: #116329;
  --warn-bg: #fff8c5;
  --warn-fg: #7d4e00;
  --fail-bg: #ffebe9;
  --fail-fg: #a40e26;
  --info-bg: #ddf4ff;
  --info-fg: #0550ae;
  --muted-bg: #eaeef2;
  --muted-fg: #57606a;
  --bar-track: #e6ebf1;
  --bar-fill: #2f81f7;
  --bar-sec: #6e7781;
  --shadow: 0 1px 2px rgba(16, 24, 40, 0.06);
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --surface: #161b22;
    --surface-alt: #1f2630;
    --border: #30363d;
    --text: #e6edf3;
    --text-muted: #8b949e;
    --accent: #58a6ff;
    --accent-soft: rgba(56, 139, 253, 0.16);
    --offer-bg: rgba(56, 139, 253, 0.14);
    --offer-border: #58a6ff;
    --pass-bg: rgba(46, 160, 67, 0.2);
    --pass-fg: #56d364;
    --warn-bg: rgba(187, 128, 9, 0.22);
    --warn-fg: #e3b341;
    --fail-bg: rgba(248, 81, 73, 0.2);
    --fail-fg: #ff7b72;
    --info-bg: rgba(56, 139, 253, 0.2);
    --info-fg: #79c0ff;
    --muted-bg: #262c36;
    --muted-fg: #9aa4b2;
    --bar-track: #262c36;
    --bar-fill: #58a6ff;
    --bar-sec: #8b949e;
    --shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
  }
}
* { box-sizing: border-box; }
html { font-size: 15px; scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  line-height: 1.5;
}
code, pre, .num, .cell-ci, .kpi-val, .gh-score-val {
  font-variant-numeric: tabular-nums;
}
code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.88em;
  background: var(--surface-alt);
  padding: 0.12em 0.36em;
  border-radius: 4px;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.top-nav {
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  padding: 0.55rem 1rem;
}
.top-nav-inner {
  max-width: 1180px;
  margin: 0 auto;
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem 0.9rem;
  align-items: center;
  font-size: 0.85rem;
}
.top-nav-brand { font-weight: 700; margin-right: 0.4rem; color: var(--text); }
.top-nav a { color: var(--text-muted); white-space: nowrap; }
.top-nav a:hover { color: var(--accent); }
.container {
  max-width: 1180px;
  margin: 0 auto;
  padding: 1.25rem 1rem 3rem;
  display: flex;
  flex-direction: column;
  gap: 1.25rem;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.2rem 1.35rem;
  box-shadow: var(--shadow);
  scroll-margin-top: 3.6rem;
}
.sec-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: baseline;
  gap: 0.4rem 1rem;
  margin-bottom: 1rem;
  padding-bottom: 0.6rem;
  border-bottom: 1px solid var(--border);
}
.sec-head h2 { margin: 0; font-size: 1.18rem; }
.sec-sub { color: var(--text-muted); font-size: 0.86rem; }
h3 { font-size: 0.98rem; margin: 1.1rem 0 0.55rem; }
.eyebrow {
  font-size: 0.78rem;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--text-muted);
  font-weight: 600;
}
.header-top {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: flex-start;
  gap: 1rem;
}
.offer-title { margin: 0.15rem 0 0.25rem; font-size: 1.65rem; line-height: 1.2; }
.offer-url { font-size: 0.95rem; word-break: break-all; }
.offer-positioning { margin: 0.5rem 0 0; color: var(--text-muted); max-width: 72ch; }
.meta-id { display: flex; flex-direction: column; align-items: flex-end; gap: 0.2rem; }
.meta-label { font-size: 0.76rem; color: var(--text-muted); }
.meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(175px, 1fr));
  gap: 0.75rem 1rem;
  margin: 1rem 0;
  padding: 0.85rem;
  background: var(--surface-alt);
  border-radius: 8px;
}
.meta-grid dt, .inline-stats dt {
  font-size: 0.78rem;
  color: var(--text-muted);
  margin-bottom: 0.15rem;
}
.meta-grid dd, .inline-stats dd { margin: 0; font-weight: 500; }
.inline-stats {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1.5rem;
  margin: 0.75rem 0 1rem;
  padding: 0.75rem 0.9rem;
  background: var(--surface-alt);
  border-radius: 8px;
}
.callout-caveats {
  margin-top: 0.9rem;
  padding: 0.85rem 1rem;
  border-radius: 8px;
  background: var(--warn-bg);
  color: var(--warn-fg);
  border: 1px solid rgba(187, 128, 9, 0.35);
}
.callout-title { font-weight: 700; margin-bottom: 0.35rem; font-size: 0.92rem; }
.callout-caveats ul { margin: 0; padding-left: 1.2rem; }
.callout-caveats li { margin: 0.2rem 0; }
.muted { color: var(--text-muted); }
.empty-msg { color: var(--text-muted); font-style: italic; margin: 0.5rem 0; }
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 0.9rem;
}
@media (max-width: 900px) {
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 600px) {
  .kpi-grid { grid-template-columns: 1fr; }
  .meta-id { align-items: flex-start; }
}
.kpi-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.9rem 1rem;
  background: var(--surface-alt);
  display: flex;
  flex-direction: column;
  gap: 0.3rem;
}
.kpi-head { display: flex; justify-content: space-between; align-items: baseline; gap: 0.5rem; }
.kpi-label { font-size: 0.86rem; font-weight: 600; color: var(--text-muted); }
.kpi-count { font-size: 0.78rem; color: var(--text-muted); }
.kpi-val {
  font-size: 1.6rem;
  font-weight: 700;
  line-height: 1.15;
}
.kpi-ci { font-size: 0.85rem; }
.kpi-method, .kpi-sub, .kpi-note { font-size: 0.78rem; color: var(--text-muted); }
.trace-trigger {
  appearance: none;
  background: transparent;
  border: 0;
  padding: 0.08rem 0.28rem;
  margin: -0.08rem -0.28rem;
  color: var(--accent);
  font: inherit;
  cursor: pointer;
  border-radius: 5px;
  text-decoration: underline dotted;
  text-underline-offset: 3px;
}
.trace-trigger:hover, .trace-trigger:focus-visible {
  background: var(--accent-soft);
  text-decoration: underline solid;
  outline: none;
}
.btn-chip {
  font-size: 0.82rem;
  padding: 0.22rem 0.55rem;
  margin: 0;
  border: 1px solid var(--border);
  background: var(--surface-alt);
  text-decoration: none;
}
.btn-chip:hover { border-color: var(--accent); text-decoration: none; }
.ci-bar { margin: 0.35rem 0 0.15rem; }
.ci-track {
  position: relative;
  height: 10px;
  border-radius: 999px;
  background: var(--bar-track);
  overflow: visible;
}
.ci-zero {
  position: absolute;
  top: -2px;
  bottom: -2px;
  width: 1px;
  background: var(--text-muted);
  opacity: 0.5;
}
.ci-range {
  position: absolute;
  top: 1px;
  height: 8px;
  border-radius: 999px;
  background: var(--bar-fill);
  opacity: 0.35;
}
.ci-point {
  position: absolute;
  top: 50%;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: var(--bar-fill);
  border: 2px solid var(--surface);
  transform: translate(-50%, -50%);
}
.ci-scale {
  display: flex;
  justify-content: space-between;
  font-size: 0.72rem;
  color: var(--text-muted);
  margin-top: 0.15rem;
}
.gh-hero { margin-bottom: 1rem; }
.gh-score-box { max-width: 440px; }
.gh-score-val { font-size: 2.1rem; font-weight: 700; line-height: 1.1; }
.gh-score-max { font-size: 1rem; color: var(--text-muted); font-weight: 500; }
.gh-score-ci { font-size: 0.88rem; color: var(--text-muted); margin-top: 0.25rem; }
.gh-parts { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 0.85rem 1.25rem; }
.gh-part-head { display: flex; justify-content: space-between; gap: 0.5rem; font-size: 0.88rem; margin-bottom: 0.28rem; }
.gh-part-name { font-weight: 600; }
.gh-part-meta { color: var(--text-muted); white-space: nowrap; }
.gh-part-note { font-size: 0.78rem; color: var(--text-muted); margin-top: 0.22rem; }
.hbar-track {
  height: 9px;
  border-radius: 999px;
  background: var(--bar-track);
  overflow: hidden;
  flex: 1;
}
.hbar-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--bar-fill);
}
.hbar-secondary { background: var(--bar-sec); opacity: 0.65; }
.hbar-offer { background: var(--offer-border); }
.hbar-offer-sec { background: var(--offer-border); opacity: 0.55; }
.table-wrap { overflow-x: auto; -webkit-overflow-scrolling: touch; }
.data-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 0.88rem;
}
.data-table th, .data-table td {
  padding: 0.55rem 0.65rem;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}
.data-table thead th {
  font-size: 0.8rem;
  color: var(--text-muted);
  font-weight: 600;
  white-space: nowrap;
  background: var(--surface-alt);
}
.data-table th.num, .data-table td.num { text-align: right; white-space: nowrap; }
.cell-val { font-weight: 600; }
.cell-ci { font-size: 0.76rem; color: var(--text-muted); margin-top: 0.1rem; }
.cell-sub { font-size: 0.78rem; color: var(--text-muted); margin-top: 0.15rem; font-weight: 400; }
.intent-name { font-weight: 600; }
.row-offer { background: var(--offer-bg); }
.row-offer th:first-child { border-left: 3px solid var(--offer-border); }
.comp-bars { min-width: 160px; display: flex; flex-direction: column; gap: 0.3rem; }
.comp-bar-row { display: flex; align-items: center; gap: 0.45rem; }
.comp-bar-lbl { width: 3.1rem; font-size: 0.74rem; color: var(--text-muted); flex-shrink: 0; }
.summary-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.85rem 1rem;
  background: var(--surface-alt);
  border-radius: 8px;
  margin-bottom: 1rem;
}
.summary-bar { min-width: 220px; flex: 1; max-width: 360px; }
.badge {
  display: inline-block;
  font-size: 0.76rem;
  font-weight: 600;
  padding: 0.14rem 0.5rem;
  border-radius: 999px;
  white-space: nowrap;
}
.badge-pass { background: var(--pass-bg); color: var(--pass-fg); }
.badge-warn { background: var(--warn-bg); color: var(--warn-fg); }
.badge-fail { background: var(--fail-bg); color: var(--fail-fg); }
.badge-info { background: var(--info-bg); color: var(--info-fg); }
.badge-muted { background: var(--muted-bg); color: var(--muted-fg); }
.badge-offer { background: var(--accent); color: #ffffff; }
.badge-direct { background: var(--muted-bg); color: var(--text); }
.badge-indirect { background: var(--warn-bg); color: var(--warn-fg); }
.badge-prio { background: var(--text); color: var(--surface); }
.badges { display: flex; flex-wrap: wrap; gap: 0.4rem; align-items: center; }
.stack-list { display: flex; flex-direction: column; gap: 0.85rem; }
.item-card, .answer-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 0.9rem 1rem;
  background: var(--surface);
}
.rec-dont { border-left: 3px solid var(--fail-fg); }
.rec-test { border-left: 3px solid var(--info-fg); }
.rec-do { border-left: 3px solid var(--pass-fg); }
.item-head, .answer-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 0.5rem;
  margin-bottom: 0.45rem;
}
.item-title { margin: 0.25rem 0 0.35rem; font-size: 1rem; }
.item-meta { font-size: 0.85rem; color: var(--text-muted); margin-bottom: 0.35rem; }
.item-body { margin: 0.35rem 0 0.55rem; }
.sub-block { margin-top: 0.55rem; }
.sub-label {
  font-size: 0.78rem;
  font-weight: 600;
  color: var(--text-muted);
  margin-bottom: 0.25rem;
}
.compact-list { margin: 0; padding-left: 1.2rem; font-size: 0.86rem; }
.compact-list li { margin: 0.15rem 0; }
.url-cell, .url-link { word-break: break-all; font-size: 0.84rem; }
.filters-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1rem;
  align-items: flex-end;
  padding: 0.8rem;
  background: var(--surface-alt);
  border-radius: 8px;
  margin-bottom: 1rem;
}
.filter-field { display: flex; flex-direction: column; gap: 0.25rem; font-size: 0.8rem; color: var(--text-muted); }
.filter-field select {
  font: inherit;
  font-size: 0.88rem;
  color: var(--text);
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 0.35rem 0.55rem;
  max-width: 100%;
}
.filter-wide { flex: 1; min-width: 220px; }
.filter-count { font-size: 0.84rem; color: var(--text-muted); margin-left: auto; }
.answer-prompt { font-size: 0.88rem; margin-bottom: 0.45rem; }
.raw-text {
  margin: 0.4rem 0 0.65rem;
  padding: 0.75rem;
  background: var(--surface-alt);
  border: 1px solid var(--border);
  border-radius: 6px;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 0.82rem;
  line-height: 1.45;
  max-height: 320px;
  overflow: auto;
}
.answer-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 0.75rem 1rem;
}
.brand-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 0.35rem;
}
.brand-pill {
  font-size: 0.8rem;
  padding: 0.14rem 0.5rem;
  border-radius: 6px;
  background: var(--surface-alt);
  border: 1px solid var(--border);
}
.brand-pill-offer {
  background: var(--offer-bg);
  border-color: var(--offer-border);
  font-weight: 600;
}
.drawer-backdrop {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.45);
  z-index: 40;
}
.drawer {
  position: fixed;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(680px, 100vw);
  background: var(--surface);
  border-left: 1px solid var(--border);
  z-index: 50;
  display: flex;
  flex-direction: column;
  box-shadow: -4px 0 24px rgba(0, 0, 0, 0.25);
}
.drawer[hidden], .drawer-backdrop[hidden] { display: none; }
.drawer-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 0.75rem;
  padding: 1rem 1.2rem;
  border-bottom: 1px solid var(--border);
  background: var(--surface-alt);
}
.drawer-title { margin: 0; font-size: 1.05rem; }
.drawer-sub { font-size: 0.84rem; color: var(--text-muted); margin-top: 0.2rem; }
.drawer-close {
  appearance: none;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  border-radius: 6px;
  padding: 0.3rem 0.65rem;
  cursor: pointer;
  font: inherit;
  font-size: 0.86rem;
}
.drawer-close:hover { border-color: var(--accent); color: var(--accent); }
.drawer-body {
  padding: 1rem 1.2rem 2rem;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 0.85rem;
}
/* B5 additions */
.row-small { background: var(--warn-bg); }
.row-lookalike { background: var(--warn-bg); }
.badge-lookalike { background: var(--warn-bg); color: var(--warn-fg); border: 1px dashed var(--warn-fg); }
.verdict-line { margin-top: 0.2rem; }
a.verdict { text-decoration: none; }
.descriptive-line { font-size: 0.9rem; color: var(--text-muted); margin-top: 0.75rem; }
.prompt-text { min-width: 18rem; }
.different-list li { margin-bottom: 0.25rem; }
.small-sample { display: block; margin-top: 0.3rem; white-space: normal; border-radius: 6px; font-weight: 500; }
.ci-explain, .plan-rule { color: var(--text-muted); font-size: 0.88rem; max-width: 95ch; }
.cell-n { color: var(--text-muted); }
.meta-grid .badge { white-space: normal; }
.sample-statement { margin-bottom: 0.9rem; }
"""

CSS += """
.lead-pitch { margin: 14px 0 6px; padding: 14px 16px; border-left: 4px solid var(--accent, #2a5bd7); background: var(--offer-bg); color: var(--text); border-radius: 6px; }
.lead-sentence { font-size: 1.25rem; line-height: 1.45; margin: 0 0 10px; font-weight: 600; }
.lead-number { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; margin: 6px 0; }
.lead-big { font-size: 2.6rem; font-weight: 800; line-height: 1; }
.lead-big-sub { font-size: 0.95rem; }
.lead-second { margin: 8px 0 4px; }
.lead-warn { margin: 6px 0; }
.review-gate { border: 1px solid var(--warn-fg); border-radius: 6px; padding: 10px 12px; }
.queue-item { margin-bottom: 12px; }
.also-unconfirmed { border-left: 3px dashed var(--border); padding-left: 10px; color: var(--text-muted); }
.also-list { columns: 2; }
.answer-excerpt { max-height: 14em; overflow: auto; white-space: pre-wrap; font-size: 0.85rem; }
.phrase-differs, .phrase-not_found { color: var(--fail-fg, #a00); }

.hv2-sentence { font-size: 1.05rem; margin: 0.2rem 0; }
.hv2-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 0.75rem; margin: 0.6rem 0; }
.hv2-engine { border: 1px solid var(--border, #ddd); border-radius: 8px; padding: 0.5rem 0.7rem; }
.hv2-name { margin-bottom: 0.3rem; }
.hv2-cell { margin: 0.3rem 0; }
.ebi-cell { min-width: 150px; }
.ebi-line { margin: 0.15rem 0; }
.ebi-tag { font-size: 0.75rem; color: var(--muted-fg, #666); }
.slot-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 0.5rem; margin: 0.5rem 0; }
.slot-col { border: 1px solid var(--border, #ddd); border-radius: 8px; padding: 0.4rem; }
.slot-head { display: flex; gap: 0.3rem; align-items: center; flex-wrap: wrap; margin-bottom: 0.3rem; }
.own-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0.75rem; }
.page-quote { border-left: 3px solid var(--warn-fg, #a60); margin: 0.3rem 0; padding: 0.2rem 0.6rem; }
mark.fact-mark { background: var(--warn-bg, #fff3c4); color: inherit; }
mark.fact-disputed { outline: 1px dashed var(--fail-fg, #a00); }
.role-block { margin: 0.3rem 0; }
.role-line { margin: 0.15rem 0; }
.hl-details > summary { cursor: pointer; }
@media (max-width: 700px) { .own-grid { grid-template-columns: 1fr; } }
"""

JS = """
(function () {
  "use strict";

  var dataEl = document.getElementById("report-data");
  if (!dataEl) {
    return;
  }
  var report = {};
  try {
    report = JSON.parse(dataEl.textContent || "{}");
  } catch (err) {
    return;
  }

  var full = (report && typeof report.full === "object" && report.full) ? report.full : {};
  var answers = Array.isArray(full.answers) ? full.answers : [];
  var answerMap = new Map();
  for (var i = 0; i < answers.length; i += 1) {
    var item = answers[i];
    if (item && item.answer_id) {
      answerMap.set(String(item.answer_id), item);
    }
  }

  // D5: facts table (DESIGN 12.5) for roles and phrase highlighting; read defensively
  var ERROR_WORDS = {
    usage_limit: "лимит исполнителя", permission: "нет разрешения", timeout: "время вышло", network: "сбой связи",
    no_ai_block: "нет AI-блока", not_finished: "не завершено", other: "ошибка сбора", not_received: "не получен"
  };
  var ROLE_WORDS = {
    recommended: "рекомендован",
    listed: "назван",
    past_or_not_applicable: "прошедшее или не подходит",
    negative: "отговаривает"
  };
  function collectFacts(f) {
    var cands = [f.facts, (f.facts && f.facts.facts), f.fact_rows, (f.facts_summary && f.facts_summary.facts), f.facts_table];
    for (var ci = 0; ci < cands.length; ci += 1) {
      if (Array.isArray(cands[ci])) {
        return cands[ci].map(function (x) {
          if (x && typeof x === "object" && !x.validation && x.validation_status) {
            var y = {};
            for (var key in x) { if (Object.prototype.hasOwnProperty.call(x, key)) { y[key] = x[key]; } }
            y.validation = {status: x.validation_status};
            return y;
          }
          return x;
        });
      }
    }
    // P3: without a facts table, the click path of the verifiable block still carries answer, phrase and span
    var cp = (f.metrics && f.metrics.verifiable && Array.isArray(f.metrics.verifiable.click_path)) ? f.metrics.verifiable.click_path : [];
    return cp.filter(function (c) { return c && c.answer_id; }).map(function (c) {
      var named = String(c.number || "").indexOf("named") >= 0;
      return {answer_id: c.answer_id, kind: named ? "mention" : "recommendation", phrase: c.phrase, phrase_raw: c.phrase_raw,
        span: c.span, offer_id: "offer", role: named ? null : "recommended", validation: {status: "valid"}, from_click_path: true};
    });
  }
  var factsByAnswer = new Map();
  var allFacts = collectFacts(full);
  for (var fi = 0; fi < allFacts.length; fi += 1) {
    var fct = allFacts[fi];
    if (fct && typeof fct === "object" && fct.answer_id) {
      var fk = String(fct.answer_id);
      if (!factsByAnswer.has(fk)) {
        factsByAnswer.set(fk, []);
      }
      factsByAnswer.get(fk).push(fct);
    }
  }
  function isDisputed(f) {
    return !!(f && f.validation && f.validation.status === "disputed");
  }
  function renderRaw(aid, text) {
    var pre = makeEl("pre", "raw-text");
    text = String(text || "");
    var fs = (factsByAnswer.get(aid) || []).filter(function (f) {
      return Array.isArray(f.span) && f.span.length === 2 && typeof f.span[0] === "number" &&
        typeof f.span[1] === "number" && f.span[0] >= 0 && f.span[1] > f.span[0] && f.span[1] <= text.length &&
        (f.kind === "mention" || f.kind === "recommendation" || f.kind === "place");
    }).sort(function (a, b) { return a.span[0] - b.span[0]; });
    var pos = 0;
    for (var q = 0; q < fs.length; q += 1) {
      var s0 = fs[q].span[0];
      var s1 = fs[q].span[1];
      if (s0 < pos) {
        continue;
      }
      pre.appendChild(document.createTextNode(text.slice(pos, s0)));
      var mk = makeEl("mark", isDisputed(fs[q]) ? "fact-mark fact-disputed" : "fact-mark", text.slice(s0, s1));
      mk.setAttribute("title", (fs[q].kind || "") + (fs[q].role ? ": " + (ROLE_WORDS[fs[q].role] || fs[q].role) : ""));
      pre.appendChild(mk);
      pos = s1;
    }
    pre.appendChild(document.createTextNode(text.slice(pos)));
    return pre;
  }
  // E4: offer names (the client's offer and its alternatives) for the role lines and "one item together with X"
  var OFFER_NAMES = {};
  if (full.offer && typeof full.offer === "object" && full.offer.name) {
    OFFER_NAMES.offer = String(full.offer.name);
  }
  var altDoc = full.alternatives;
  var altList = Array.isArray(altDoc) ? altDoc : ((altDoc && Array.isArray(altDoc.alternatives)) ? altDoc.alternatives : []);
  for (var al = 0; al < altList.length; al += 1) {
    if (altList[al] && altList[al].offer_id) {
      OFFER_NAMES[String(altList[al].offer_id)] = String(altList[al].name || altList[al].offer_id);
    }
  }
  function sharedWith(f, aid) {
    var w = f.shared_with !== undefined ? f.shared_with : (f.shared_item_names !== undefined ? f.shared_item_names : null);
    var names = [];
    if (Array.isArray(w)) {
      for (var wi = 0; wi < w.length; wi += 1) {
        if (w[wi] && typeof w[wi] === "object") {
          names.push(String(w[wi].name || OFFER_NAMES[w[wi].offer_id] || w[wi].offer_id || ""));
        } else if (w[wi]) {
          names.push(OFFER_NAMES[String(w[wi])] || String(w[wi]));
        }
      }
    } else if (typeof w === "string" && w) {
      names.push(OFFER_NAMES[w] || w);
    }
    if (names.length === 0) {
      var own = OFFER_NAMES[String(f.offer_id || "offer")] || "";
      var ph = String(f.phrase || "").toLowerCase();
      var ans = answerMap.get(aid) || {};
      var bs = (ans.parsed && Array.isArray(ans.parsed.brands)) ? ans.parsed.brands : [];
      var cands = Object.keys(OFFER_NAMES).map(function (k) { return OFFER_NAMES[k]; });
      for (var bi = 0; bi < bs.length; bi += 1) {
        if (bs[bi] && bs[bi].name_raw) {
          cands.push(String(bs[bi].name_raw));
        }
      }
      for (var ci2 = 0; ci2 < cands.length; ci2 += 1) {
        var nm = cands[ci2];
        if (nm && nm !== own && ph.indexOf(nm.toLowerCase()) >= 0 && names.indexOf(nm) < 0) {
          names.push(nm);
        }
      }
    }
    return names.length ? names.join(", ") : "другим названием";
  }
  // P3: reasons of disputed facts from the review queue, in plain words
  var REASON_WORDS = {
    phrase_does_not_name_offer: "фраза не называет оффер по имени",
    phrase_not_in_answer: "фразы нет в ответе дословно",
    offer_id_not_confirmed: "оффер не подтверждён человеком",
    url_not_in_citations: "ссылка не из ссылок ответа"
  };
  var QUEUE_REASONS = {};
  var rqDoc = full.review_queue;
  var rqItems = Array.isArray(rqDoc) ? rqDoc : ((rqDoc && Array.isArray(rqDoc.items)) ? rqDoc.items : []);
  for (var rq = 0; rq < rqItems.length; rq += 1) {
    var it = rqItems[rq];
    if (it && it.fact_id && Array.isArray(it.reasons)) {
      QUEUE_REASONS[String(it.fact_id)] = it.reasons.map(function (r) {
        var code = String(r).split(":")[0].trim();
        return REASON_WORDS[code] || String(r);
      }).join("; ");
    }
  }
  function roleBlock(aid) {
    var fs = factsByAnswer.get(aid) || [];
    if (fs.length === 0) {
      return null;
    }
    var box = makeEl("div", "role-block");
    for (var r = 0; r < fs.length; r += 1) {
      var f = fs[r];
      if (f.kind !== "mention" && f.kind !== "recommendation" && f.kind !== "place") {
        continue;
      }
      var line = makeEl("div", "role-line");
      var oname = OFFER_NAMES[String(f.offer_id || "offer")] || String(f.offer_id || "");
      if (oname) {
        line.appendChild(makeEl("strong", "role-offer", oname + ": "));
      }
      if (isDisputed(f)) {
        line.appendChild(makeEl("span", "badge badge-warn", "нужен человек"));
        var rs = (f.validation && Array.isArray(f.validation.reasons)) ? f.validation.reasons.join("; ") : "";
        if (!rs && f.fact_id && QUEUE_REASONS[String(f.fact_id)]) {
          rs = QUEUE_REASONS[String(f.fact_id)];
        }
        line.appendChild(makeEl("span", "cell-sub", " " + rs + " (в доли не входит)"));
      } else if (f.kind === "mention" && f.via_shared_item) {
        line.appendChild(makeEl("span", "badge badge-info shared-item",
          (ROLE_WORDS[f.role] || f.role || "назван") + " одним пунктом вместе с " + sharedWith(f, aid)));
      } else if (f.kind === "mention") {
        line.appendChild(makeEl("span", "badge badge-info", "роль: " + (ROLE_WORDS[f.role] || f.role || "не измерено")));
      } else if (f.kind === "place") {
        line.appendChild(makeEl("span", "badge badge-muted", "место: " + (f.place !== undefined && f.place !== null ? f.place : "не измерено")));
      } else {
        line.appendChild(makeEl("span", "badge badge-pass", "рекомендация"));
      }
      var ansTxt = String((answerMap.get(aid) || {}).raw_text || "");
      var asIs = (typeof f.phrase_raw === "string" && f.phrase_raw) ? f.phrase_raw :
        ((Array.isArray(f.span) && f.span.length === 2 && f.span[0] >= 0 && f.span[1] <= ansTxt.length && f.span[1] > f.span[0]) ?
          ansTxt.slice(f.span[0], f.span[1]) : String(f.phrase || ""));
      line.appendChild(makeEl("span", "role-phrase", " «" + asIs + "»"));
      if (f.from_click_path) {
        line.appendChild(makeEl("span", "cell-sub", " (по пути клика заголовка)"));
      }
      var cu = Array.isArray(f.cited_urls) ? f.cited_urls : [];
      for (var c2 = 0; c2 < cu.length; c2 += 1) {
        line.appendChild(document.createTextNode(" "));
        line.appendChild(makeSafeLink(cu[c2]));
      }
      box.appendChild(line);
    }
    return box;
  }

  function isSafeUrl(u) {
    return typeof u === "string" && /^https?:\\/\\//i.test(u.trim());
  }

  function makeEl(tag, className, text) {
    var el = document.createElement(tag);
    if (className) {
      el.className = className;
    }
    if (text !== undefined && text !== null) {
      el.textContent = String(text);
    }
    return el;
  }

  function makeSafeLink(url) {
    var trimmed = String(url || "").trim();
    if (isSafeUrl(trimmed)) {
      var a = document.createElement("a");
      a.setAttribute("href", trimmed);
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
      a.className = "url-link";
      a.textContent = trimmed;
      return a;
    }
    return makeEl("span", "muted", trimmed || "нет данных");
  }

  function collectUrls(ans) {
    var seen = new Set();
    var out = [];
    var parsed = (ans && typeof ans.parsed === "object" && ans.parsed) ? ans.parsed : {};
    var pUrls = Array.isArray(parsed.cited_urls) ? parsed.cited_urls : [];
    for (var j = 0; j < pUrls.length; j += 1) {
      var u = String(pUrls[j] || "").trim();
      if (u && !seen.has(u)) {
        seen.add(u);
        out.push(u);
      }
    }
    var cits = Array.isArray(ans.citations) ? ans.citations : [];
    for (var k = 0; k < cits.length; k += 1) {
      var c = cits[k];
      if (c && typeof c === "object" && c.url) {
        var cu = String(c.url).trim();
        if (cu && !seen.has(cu)) {
          seen.add(cu);
          out.push(cu);
        }
      }
    }
    return out;
  }

  var drawer = document.getElementById("trace-drawer");
  var backdrop = document.getElementById("trace-backdrop");
  var drawerTitle = document.getElementById("trace-title");
  var drawerSub = document.getElementById("trace-sub");
  var drawerBody = document.getElementById("trace-body");
  var drawerClose = document.getElementById("trace-close");

  function closeDrawer() {
    if (!drawer || !backdrop) {
      return;
    }
    drawer.hidden = true;
    drawer.setAttribute("aria-hidden", "true");
    backdrop.hidden = true;
  }

  function openDrawer(label, denIds, numIds) {
    if (!drawer || !backdrop || !drawerBody || !drawerTitle || !drawerSub) {
      return;
    }
    var numSet = new Set(numIds);
    drawerTitle.textContent = label || "Ответы за метрикой";
    drawerSub.textContent = "В числителе: " + numIds.length + " из " + denIds.length + " ответов";

    while (drawerBody.firstChild) {
      drawerBody.removeChild(drawerBody.firstChild);
    }

    if (denIds.length === 0) {
      drawerBody.appendChild(makeEl("p", "empty-msg", "нет данных"));
    } else {
      for (var idx = 0; idx < denIds.length; idx += 1) {
        var aid = denIds[idx];
        var ans = answerMap.get(aid);
        var inNum = numSet.has(aid);
        var card = makeEl("article", "answer-card");

        var head = makeEl("div", "answer-head");
        var badges = makeEl("div", "badges");
        badges.appendChild(makeEl("code", "", aid));

        if (!ans) {
          badges.appendChild(makeEl("span", "badge badge-warn", "Ответ не найден в данных"));
          head.appendChild(badges);
          card.appendChild(head);
          drawerBody.appendChild(card);
          continue;
        }

        badges.appendChild(makeEl("span", "badge badge-info", ans.engine || "не измерено"));
        badges.appendChild(makeEl("span", "badge badge-muted", ans.model || "не измерено"));
        var repLabel = (ans.prompt_id || "—") + " · повтор #" + (ans.rep !== undefined && ans.rep !== null ? ans.rep : "—");
        badges.appendChild(makeEl("span", "badge badge-muted", repLabel));
        badges.appendChild(
          makeEl(
            "span",
            inNum ? "badge badge-pass" : "badge badge-muted",
            inNum ? "В числителе" : "Не в числителе"
          )
        );
        head.appendChild(badges);
        card.appendChild(head);

        var promptLine = makeEl("div", "answer-prompt");
        promptLine.appendChild(makeEl("strong", "", "Промпт: "));
        promptLine.appendChild(document.createTextNode(ans.prompt_text || "не измерено"));
        card.appendChild(promptLine);

        var rb = roleBlock(aid);
        if (rb) {
          card.appendChild(rb);
        }
        if (ans.error_category) {
          var er = makeEl("p", "error-row");
          er.appendChild(makeEl("span", "badge badge-warn", ERROR_WORDS[ans.error_category] || "ошибка сбора"));
          er.appendChild(document.createTextNode(" " + String(ans.error_text || "")));
          card.appendChild(er);
        } else {
          card.appendChild(renderRaw(aid, ans.raw_text || ""));
        }

        var metaGrid = makeEl("div", "answer-meta-grid");

        var brandsCol = document.createElement("div");
        brandsCol.appendChild(makeEl("div", "sub-label", "Разобранные бренды (по порядку)"));
        var parsed = (ans.parsed && typeof ans.parsed === "object") ? ans.parsed : {};
        var brands = Array.isArray(parsed.brands) ? parsed.brands.slice() : [];
        brands.sort(function (a, b) {
          var pa = (a && typeof a.position === "number") ? a.position : 9999;
          var pb = (b && typeof b.position === "number") ? b.position : 9999;
          return pa - pb;
        });
        if (brands.length > 0) {
          var ol = makeEl("ol", "brand-list");
          for (var b = 0; b < brands.length; b += 1) {
            var br = brands[b];
            if (!br || typeof br !== "object") {
              continue;
            }
            var bCls = br.is_offer ? "brand-pill brand-pill-offer" : "brand-pill";
            var bTxt = "#" + (br.position !== undefined && br.position !== null ? br.position : "?") + " " + (br.name_raw || "");
            ol.appendChild(makeEl("li", bCls, bTxt));
          }
          brandsCol.appendChild(ol);
        } else {
          brandsCol.appendChild(makeEl("span", "muted", "нет данных"));
        }
        metaGrid.appendChild(brandsCol);

        var urlsCol = document.createElement("div");
        urlsCol.appendChild(makeEl("div", "sub-label", "Цитируемые URL"));
        var urls = collectUrls(ans);
        if (urls.length > 0) {
          var ul = makeEl("ul", "compact-list");
          for (var u = 0; u < urls.length; u += 1) {
            var li = document.createElement("li");
            li.appendChild(makeSafeLink(urls[u]));
            ul.appendChild(li);
          }
          urlsCol.appendChild(ul);
        } else {
          urlsCol.appendChild(makeEl("span", "muted", "нет данных"));
        }
        metaGrid.appendChild(urlsCol);

        card.appendChild(metaGrid);
        drawerBody.appendChild(card);
      }
    }

    drawer.hidden = false;
    drawer.setAttribute("aria-hidden", "false");
    backdrop.hidden = false;
    if (drawerClose) {
      drawerClose.focus();
    }
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || typeof target.closest !== "function") {
      return;
    }
    var trigger = target.closest(".trace-trigger");
    if (!trigger) {
      return;
    }
    var denRaw = trigger.getAttribute("data-den-ids") || "";
    var numRaw = trigger.getAttribute("data-num-ids") || "";
    var label = trigger.getAttribute("data-label") || trigger.getAttribute("data-metric") || "";
    var denIds = denRaw.split(",").filter(Boolean);
    var numIds = numRaw.split(",").filter(Boolean);
    openDrawer(label, denIds, numIds);
  });

  if (drawerClose) {
    drawerClose.addEventListener("click", closeDrawer);
  }
  if (backdrop) {
    backdrop.addEventListener("click", closeDrawer);
  }
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape") {
      closeDrawer();
    }
  });

  var fEngine = document.getElementById("filter-engine");
  var fPrompt = document.getElementById("filter-prompt");
  var fMentioned = document.getElementById("filter-mentioned");
  var listEl = document.getElementById("answers-list");
  var countEl = document.getElementById("answers-count");
  var emptyFilterEl = document.getElementById("answers-empty-filter");

  function applyAnswerFilters() {
    if (!listEl) {
      return;
    }
    var engVal = fEngine ? fEngine.value : "";
    var promptVal = fPrompt ? fPrompt.value : "";
    var mentVal = fMentioned ? fMentioned.value : "";
    var cards = listEl.querySelectorAll(".answer-card");
    var shown = 0;
    for (var c = 0; c < cards.length; c += 1) {
      var card = cards[c];
      var ok = true;
      if (engVal && card.getAttribute("data-engine") !== engVal) {
        ok = false;
      }
      if (promptVal && card.getAttribute("data-prompt-id") !== promptVal) {
        ok = false;
      }
      if (mentVal && card.getAttribute("data-mentioned") !== mentVal) {
        ok = false;
      }
      card.hidden = !ok;
      if (ok) {
        shown += 1;
      }
    }
    if (countEl) {
      countEl.textContent = "Показано " + shown + " из " + cards.length;
    }
    if (emptyFilterEl) {
      emptyFilterEl.hidden = shown > 0;
    }
  }

  // D5: answer texts live once in report-data; fill the answer cards by id
  if (listEl) {
    var fills = listEl.querySelectorAll("pre[data-fill]");
    for (var fl = 0; fl < fills.length; fl += 1) {
      var fid = fills[fl].getAttribute("data-answer-id") || "";
      var fa = answerMap.get(fid);
      if (fa && fills[fl].parentNode) {
        fills[fl].parentNode.replaceChild(renderRaw(fid, fa.raw_text || ""), fills[fl]);
      }
    }
  }

  if (fEngine) {
    fEngine.addEventListener("change", applyAnswerFilters);
  }
  if (fPrompt) {
    fPrompt.addEventListener("change", applyAnswerFilters);
  }
  if (fMentioned) {
    fMentioned.addEventListener("change", applyAnswerFilters);
  }
})();
"""


# --------------------------------------------------------------------------- C5: research blocks
# DECISIONS.md section B (R1, R3, R5, R6, R9): headline, verdicts, identity, measurement hygiene,
# "how this differs from trackers". Every key is read defensively: absent -> "не измерено", never an error.

HEADLINE_SPECS: tuple[tuple[str, str], ...] = (
    ("mention_rate", "Доля упоминаний"),
    ("first_place_rate", "Первое место"),
)


def _headline_cell(metric: Any, label: str, key: str) -> str:
    if not isinstance(metric, dict):
        return f'<span class="muted">{MISSING}</span>'
    return _render_metric_cell(metric, "rate", label=label, metric_key=key).replace(
        _verdict_badge(metric), _verdict_badge(metric, show_reason=True), 1
    )


def _headline_table(group: dict[str, Any], group_key: str, first_col: str, names: dict[str, str]) -> str:
    if not group:
        return f'<p class="empty-msg">{MISSING}</p>'
    rows: list[str] = []
    for key, ms in sorted(group.items(), key=lambda kv: str(kv[0])):
        ms = _as_dict(ms)
        name = names.get(str(key))
        name_html = f"<code>{_esc(key)}</code>" + (f'<div class="cell-sub">{_esc(name)}</div>' if name else "")
        cells = "".join(
            '<td class="num">' + _headline_cell(ms.get(mkey), f"{lbl} · {key}", f"{group_key}.{key}.{mkey}") + "</td>"
            for mkey, lbl in HEADLINE_SPECS
        )
        rows.append(f'<tr><th scope="row">{name_html}</th>{cells}</tr>')
    heads = "".join(f'<th class="num">{_esc(lbl)}</th>' for _, lbl in HEADLINE_SPECS)
    return (
        '<div class="table-wrap"><table class="data-table headline-table">'
        f"<thead><tr><th>{_esc(first_col)}</th>{heads}</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def _diff_words(v: str, lbl: str, d: dict[str, Any]) -> str:
    """E4: 'noise' never reaches the page; it reads 'не различимо' with the smallest difference the data could show."""
    if v in ("noise", "not_distinguishable"):
        mde = _to_float(d.get("mde"))
        return ("не различимо, наименьшая различимая разница " + (f"{mde * 100:.0f} п.п." if mde is not None else MISSING))
    return f"{lbl} ({v})" if v else lbl


def _engine_difference_table(diffs: list[Any]) -> str:
    rows: list[str] = []
    for d in diffs:
        if not isinstance(d, dict):
            continue
        v = str(d.get("verdict") or "")
        lbl, cls = EFFECT_VERDICT_LABELS.get(v, (v or MISSING, "badge-muted"))
        diff = _to_float(d.get("diff"))
        ci = d.get("ci95") if isinstance(d.get("ci95"), list) else [None, None]
        lo, hi = (_to_float(ci[0]) if len(ci) > 0 else None), (_to_float(ci[1]) if len(ci) > 1 else None)
        rows.append(
            f'<tr><th scope="row"><code>{_esc(d.get("engine_b"))}</code> − <code>{_esc(d.get("engine_a"))}</code></th>'
            f'<td class="num">{_esc(f"{diff * 100:+.1f} п.п." if diff is not None else MISSING)}</td>'
            f'<td class="num">{_esc(f"[{lo * 100:+.1f}; {hi * 100:+.1f}] п.п." if lo is not None and hi is not None else MISSING)}</td>'
            f'<td class="num">{_esc(_fmt_int(d.get("n_prompts")))}</td>'
            f'<td><span class="badge {cls}">{_esc(_diff_words(v, lbl, d))}</span>'
            f'<div class="cell-sub">{_esc(_fmt_text(d.get("verdict_reason")))}</div></td></tr>'
        )
    if not rows:
        return f'<p class="empty-msg">Разница между движками: {MISSING} (меньше двух движков или нет общих промптов)</p>'
    return (
        '<div class="table-wrap"><table class="data-table engine-diff"><thead><tr><th>Пара движков</th>'
        '<th class="num">Разница доли упоминаний</th><th class="num">95% ДИ</th><th class="num">Общих промптов</th>'
        f'<th>Вердикт</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
    )


def _verdict_rule_block(metrics: dict[str, Any]) -> str:
    rule = _as_dict(metrics.get("verdict_rule"))
    if not rule:
        body = f"<p>Правило вердикта: {MISSING} (в отчёте нет metrics.verdict_rule).</p>"
    else:
        body = (
            f'<p>{_esc(_fmt_text(rule.get("text")))}</p>'
            f'<p class="cell-sub">min_prompts = {_esc(_fmt_int(rule.get("min_prompts")))}, '
            f'min_answers = {_esc(_fmt_int(rule.get("min_answers")))}, '
            f'max_halfwidth = {_esc(rule.get("max_halfwidth"))}; '
            f'по метрикам: {_esc(json.dumps(rule.get("max_halfwidth_by_metric") or {}, ensure_ascii=False, sort_keys=True))}</p>'
        )
    return (
        '<div id="verdict-rule" class="callout-caveats verdict-rule" role="note">'
        '<div class="callout-title">Правило вердикта (ok / wide / not_enough_data)</div>'
        "<p>«Недостаточно данных, выводов не делать» — это результат замера, а не пропуск: "
        "на таком срезе число нельзя сравнивать и пересказывать как вывод.</p>"
        f"{body}</div>"
    )


def _render_headline(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    headline = _as_dict(metrics.get("headline"))
    pick = lambda grp: {  # noqa: E731 - fallback when metrics.headline is absent
        k: {m: _as_dict(v).get(m) for m, _ in HEADLINE_SPECS} for k, v in _as_dict(metrics.get(grp)).items()
    }
    by_engine = _as_dict(headline.get("by_engine")) or pick("by_engine")
    by_intent = _as_dict(headline.get("by_intent")) or pick("by_intent")
    intent_names = {str(i.get("id")): str(i.get("name") or "") for i in _as_list(full.get("intents")) if isinstance(i, dict)}
    overall = _as_dict(metrics.get("overall"))
    overall_row = _headline_table({"все движки": {m: overall.get(m) for m, _ in HEADLINE_SPECS}}, "overall_hl", "Срез", {}) \
        if overall else ""
    # overall cells already carry trace buttons in sec-scores; here they are shown only under the breakdown
    overall_row = overall_row.replace('data-metric="overall_hl.все движки.', 'data-metric="overall.')
    note = str(headline.get("note") or "").strip()
    body = (
        (f'<p class="item-meta">{_esc(note)}</p>' if note else "")
        + '<div class="sub-block"><div class="sub-label">По движкам</div>'
        + _headline_table(by_engine, "by_engine", "Движок", {}) + "</div>"
        + '<div class="sub-block"><div class="sub-label">По намерениям (интентам)</div>'
        + _headline_table(by_intent, "by_intent", "Интент", intent_names) + "</div>"
        + '<div class="sub-block"><div class="sub-label">Все движки вместе (только рядом с разбивкой выше)</div>'
        + (overall_row or f'<p class="empty-msg">{MISSING}</p>') + "</div>"
        + '<div class="sub-block"><div class="sub-label">Отличаются ли движки (парная разница по общим промптам)</div>'
        + (_engine_difference_table(_as_list(metrics.get("engine_difference")))
           if "engine_difference" in metrics else f'<p class="empty-msg">{MISSING}</p>')
        + "</div>"
        + _verdict_rule_block(metrics)
    )
    return (
        '<section id="sec-headline" class="card">'
        '<div class="sec-head"><h2>Главное: назван и рекомендован</h2>'
        '<span class="sec-sub">По каждому движку, затем движок × намерение; общая цифра только после разбивки; нажмите на число, чтобы открыть ответы</span>'
        "</div>"
        + _render_headline_v2(_HEADLINE_REPORT, full)
        + _render_also_named(_HEADLINE_REPORT, full)
        + _render_why_not_enough(_HEADLINE_REPORT, full)
        + _render_review_gate(full)
        + _render_offer_vs_alternatives(_HEADLINE_REPORT, full)
        + _render_question_types(full)
        + _render_engine_by_intent(full)
        + '<details class="sub-block hl-details" open><summary class="sub-label">Доля упоминаний и первое место по парсеру '
        "(разбивка, затем все движки вместе)</summary>"
        + body + "</details></section>"
    )


def _identity_metric_pair(src: dict[str, Any]) -> tuple[Any, Any]:
    return src.get("identity_fusion_rate"), src.get("lookalike_only_rate")


def _identity_story(offer_name: str, look: str, engine: str, fus: Any, lo: Any) -> str:
    """'<engine> не отличает <offer> от <look-alike> в N из M ответов' with N, M from the answer ids."""
    fus_d, lo_d = _as_dict(fus), _as_dict(lo)
    num = set(_extract_id_list(fus_d.get("num_ids"))) | set(_extract_id_list(lo_d.get("num_ids")))
    den = _extract_id_list(lo_d.get("den_ids"))
    den_set = set(den) | set(_extract_id_list(fus_d.get("den_ids")))
    if not den_set:
        return ""
    den_all = sorted(den_set)
    k_f = len(_extract_id_list(fus_d.get("num_ids")))
    k_l = len(_extract_id_list(lo_d.get("num_ids")))
    btn = _render_trace_button(
        f"{len(num)} из {len(den_all)}", den_all, sorted(num),
        label=f"Идентичность · {engine}", metric_key=f"identity.story.{engine}", css_class="cell-val",
    )
    if not num:
        return (
            f'<li class="identity-story"><strong>{_esc(engine)}</strong>: путаницы {_esc(offer_name)} с '
            f"«{_esc(look)}» не найдено ({btn} ответов)</li>"
        )
    return (
        f'<li class="identity-story"><strong>{_esc(engine)}</strong> не отличает {_esc(offer_name)} от '
        f"«{_esc(look)}» в {btn} ответов"
        f'<span class="cell-sub"> (слито в одну организацию: {k_f}; назван только двойник: {k_l})</span></li>'
    )


def _render_identity(report: dict[str, Any], full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    ident = _as_dict(metrics.get("identity"))
    offer = _as_dict(full.get("offer"))
    offer_name = str(offer.get("name") or _as_dict(report.get("offer")).get("name") or "предложение")
    looks = [str(x) for x in _as_list(ident.get("declared_lookalikes")) or _as_list(offer.get("lookalikes")) if x]
    look = looks[0] if looks else "похожая организация"
    overall = _as_dict(ident.get("overall"))
    if not overall and isinstance(_as_dict(metrics.get("overall")).get("identity_fusion_rate"), dict):
        overall = _as_dict(metrics.get("overall"))  # older placement: keys inside overall / by_engine
    by_engine = _as_dict(ident.get("by_engine"))
    if not by_engine:
        by_engine = {e: m for e, m in _as_dict(metrics.get("by_engine")).items()
                     if isinstance(_as_dict(m).get("identity_fusion_rate"), dict)}
    gaps = [g for g in _as_list(full.get("gaps")) if isinstance(g, dict) and g.get("kind") == "identity"]
    if not overall and not by_engine and not gaps:
        body = f'<p class="empty-msg">Идентичность: {MISSING} (в отчёте нет metrics.identity и разрывов вида identity)</p>'
    else:
        stories = [_identity_story(offer_name, look, e, *_identity_metric_pair(_as_dict(m))) for e, m in sorted(by_engine.items())]
        stories = [s for s in stories if s]
        rows: list[str] = []
        for key, src, prefix in ([("все движки", overall, "identity.overall")] if overall else []) + [
            (e, _as_dict(m), f"identity.by_engine.{e}") for e, m in sorted(by_engine.items())
        ]:
            fus, lo = _identity_metric_pair(src)
            rows.append(
                f'<tr><th scope="row"><code>{_esc(key)}</code></th>'
                f'<td class="num">{_headline_cell(fus, f"Слияние с двойником · {key}", f"{prefix}.identity_fusion_rate")}</td>'
                f'<td class="num">{_headline_cell(lo, f"Только двойник · {key}", f"{prefix}.lookalike_only_rate")}</td></tr>'
            )
        table = (
            '<div class="table-wrap"><table class="data-table identity-table"><thead><tr><th>Срез</th>'
            '<th class="num">Слито с двойником (из ответов, где названо предложение)</th>'
            '<th class="num">Назван только двойник (из всех ответов)</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>' if rows else ""
        )
        counts = _as_dict(ident.get("counts"))
        counts_html = (
            '<p class="item-meta">Разметка ответов: '
            + _esc(", ".join(f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda kv: str(kv[0]))))
            + "</p>" if counts else ""
        )
        ev_items = []
        for ev in _as_list(ident.get("evidence"))[:12]:
            if isinstance(ev, dict) and ev.get("answer_id"):
                ev_items.append(
                    f"<li>{_single_answer_button(str(ev['answer_id']), 'Слияние с двойником')} "
                    f'<span class="cell-sub">{_esc(_fmt_text(ev.get("engine")))}</span> '
                    f"{_esc(ev.get('snippet') or '')}</li>"
                )
        gap_html = ""
        for g in gaps:
            aids = _extract_id_list(g.get("answer_ids"))
            gi = _as_dict(g.get("identity"))
            urls = [u for u in _as_list(gi.get("cited_urls")) if isinstance(u, dict)]
            url_items = "".join(
                f"<li>{_render_link(u.get('url'), css_class='url-link')} — в {_esc(_fmt_int(u.get('answers')))} ответах</li>"
                for u in urls
            ) or "".join(f"<li>{_render_link(u, css_class='url-link')}</li>" for u in _as_list(g.get("evidence_urls")))
            gap_html += (
                '<div class="sub-block identity-gap">'
                f'<div class="sub-label">Разрыв идентичности {_esc(g.get("id") or "")}</div>'
                f'<p class="item-body">{_esc(_fmt_text(g.get("finding")))}</p>'
                + (_render_trace_button(f"Ответы ({len(aids)})", aids, aids, label="Разрыв идентичности",
                                        metric_key=f"identity.gap.{g.get('id') or ''}", css_class="btn-chip") if aids else "")
                + (f'<div class="sub-label">Цитируемые ссылки в этих ответах</div><ul class="compact-list">{url_items}</ul>'
                   if url_items else '<p class="cell-sub">в этих ответах нет процитированных ссылок</p>')
                + "</div>"
            )
        if not gaps:
            gap_html = '<p class="cell-sub">Разрывов вида identity в отчёте нет.</p>'
        look_ents = [e for e in _as_list(ident.get("lookalike_entities")) if isinstance(e, dict)]
        body = (
            (f'<ul class="compact-list identity-stories">{"".join(stories)}</ul>' if stories else "")
            + f'<p class="item-meta">Двойник: {_esc(", ".join(looks) if looks else MISSING)}. '
            "Двойник никогда не считается упоминанием предложения"
            + (f"; в списке сущностей: {_esc(', '.join(str(e.get('name')) for e in look_ents))}" if look_ents else "")
            + ".</p>"
            + (f'<p class="cell-sub">{_esc(ident.get("note"))}</p>' if ident.get("note") else "")
            + table + counts_html
            + (f'<div class="sub-block"><div class="sub-label">Фрагменты слитых ответов</div><ul class="compact-list">{"".join(ev_items)}</ul></div>'
               if ev_items else "")
            + gap_html
            + _render_fusion_sources(full)
        )
    return (
        '<section id="sec-identity" class="card">'
        '<div class="sec-head"><h2>Идентичность: путают ли движки предложение с двойником</h2>'
        '<span class="sec-sub">identity_fusion_rate и lookalike_only_rate по движкам; двойник отмечен и в таблице конкурентов</span>'
        f"</div>{body}</section>"
    )


LABEL_NAMES_RU: dict[str, str] = {
    "engine": "движок", "model": "версия модели", "web_search": "веб-поиск", "locale": "локаль", "surface": "поверхность",
}


def _answer_label(a: dict[str, Any], key: str) -> Any:
    for src in (a, _as_dict(a.get("labels")), _as_dict(a.get("engine_meta"))):
        if key in src and src[key] is not None:
            return src[key]
    return None


def _render_hygiene(report: dict[str, Any], full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    labels = _as_dict(metrics.get("measurement_labels"))
    answers = [a for a in _as_list(full.get("answers")) if isinstance(a, dict)]
    # per engine: which model / search / locale / surface values its answers carry
    per_engine: dict[str, dict[str, dict[str, int]]] = {}
    for a in answers:
        eng = str(a.get("engine") or MISSING)
        for key in ("model", "web_search", "locale", "surface"):
            v = _answer_label(a, key)
            vv = MISSING if v is None else (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v))
            d = per_engine.setdefault(eng, {}).setdefault(key, {})
            d[vv] = d.get(vv, 0) + 1
    eng_rows = "".join(
        f'<tr><th scope="row"><code>{_esc(e)}</code></th>'
        + "".join(
            "<td>" + _esc("; ".join(f"{v} ({c})" for v, c in sorted(per_engine[e].get(k, {}).items()))) + "</td>"
            for k in ("model", "web_search", "locale", "surface")
        )
        + "</tr>"
        for e in sorted(per_engine)
    )
    labels_html = (
        '<p class="item-meta">metrics.measurement_labels: '
        + _esc("; ".join(f"{LABEL_NAMES_RU.get(k, k)}: " + ", ".join(f"{v} ({c})" for v, c in sorted(_as_dict(d).items()))
                         for k, d in sorted(labels.items())))
        + "</p>" if labels else f'<p class="item-meta">metrics.measurement_labels: {MISSING}</p>'
    )
    surface_note = (
        '<p class="callout-caveats surface-note" role="note"><strong>Это поверхности CLI/API, а не потребительские '
        "приложения.</strong> Ответы получены через командную строку и API движков (без памяти, в отдельной сессии); "
        "приложения ChatGPT, Gemini или Claude для пользователя используют другой поиск, память и персонализацию, "
        "поэтому их ответы могут отличаться.</p>"
    )
    engines_table = (
        '<div class="table-wrap"><table class="data-table labels-table"><thead><tr><th>Движок</th><th>Версия модели</th>'
        f"<th>Веб-поиск</th><th>Локаль</th><th>Поверхность</th></tr></thead><tbody>{eng_rows}</tbody></table></div>"
        if eng_rows else f'<p class="empty-msg">{MISSING}</p>'
    )
    # frozen prompt set, disclosed in full
    prompts = [p for p in _as_list(full.get("prompts")) if isinstance(p, dict)]
    p_rows = "".join(
        f'<tr><th scope="row"><code>{_esc(p.get("id"))}</code></th><td>{_esc(_fmt_text(p.get("family")))}</td>'
        f'<td>{_esc(_fmt_text(p.get("intent_id")))}</td><td>{_esc(_fmt_text(p.get("language")))}</td>'
        f'<td>{_esc(_fmt_text(p.get("axis")) if p.get("axis") else "—")}</td>'
        f'<td>{_esc(_fmt_text(p.get("wave") or p.get("added") or "") if (p.get("wave") or p.get("added")) else "исходный набор")}</td>'
        f'<td class="prompt-text">{_esc(_fmt_text(p.get("text")))}</td></tr>'
        for p in prompts
    )
    prompts_html = (
        f'<p class="item-meta">Набор заморожен и раскрыт полностью: {len(prompts)} промптов.</p>'
        '<div class="table-wrap"><table class="data-table prompt-set"><thead><tr><th>ID</th><th>Семейство</th><th>Интент</th>'
        f"<th>Язык</th><th>Ось</th><th>Волна</th><th>Текст</th></tr></thead><tbody>{p_rows}</tbody></table></div>"
        if prompts else f'<p class="empty-msg">Набор промптов: {MISSING}</p>'
    )
    # waves of the plan
    plan = _as_dict(full.get("plan"))
    waves = _as_list(plan.get("waves"))
    if waves:
        wave_items = "".join(
            f"<li>{_esc(json.dumps(w, ensure_ascii=False, sort_keys=True) if isinstance(w, dict) else w)}</li>" for w in waves
        )
    else:
        phases: dict[str, list[int]] = {}
        for h in _as_list(plan.get("history")):
            if isinstance(h, dict):
                ph = str(h.get("phase") or MISSING)
                phases.setdefault(ph, [0, 0])
                phases[ph][0] += 1
                phases[ph][1] += len(_as_list(h.get("cells")))
        wave_items = "".join(f"<li>{_esc(ph)}: раундов {r}, ячеек {c}</li>" for ph, (r, c) in phases.items())
    waves_html = (
        f'<div class="sub-block"><div class="sub-label">Волны плана</div><ul class="compact-list">{wave_items}</ul>'
        + (f'<p class="cell-sub">{_esc(plan.get("rule"))}</p>' if plan.get("rule") else "")
        + "</div>" if wave_items else f'<div class="sub-block"><div class="sub-label">Волны плана</div><p>{MISSING}</p></div>'
    )
    statement = [str(s) for s in _as_list(full.get("sample_statement")) if s is not None and str(s).strip()]
    sc_html = (
        '<div class="sub-block"><div class="sub-label">Что поддерживает выборка (оговорки: раздел «Оговорки замера»)</div><ul class="compact-list">'
        + "".join(f"<li>{_esc(s)}</li>" for s in statement)
        + "</ul></div>" if statement else ""
    )
    url_gaps = [g for g in _as_list(full.get("gaps")) if isinstance(g, dict) and _as_dict(g.get("cited_url_check"))]
    urls_html = (
        "".join(_url_check_rows(_as_dict(g.get("cited_url_check"))) for g in url_gaps)
        if url_gaps else
        f'<p class="item-meta">Проверка цитируемых ссылок: {MISSING} (в отчёте нет результата; '
        "разрыв вида source с битыми ссылками появляется, только если такие ссылки найдены)</p>"
    )
    body = (
        _render_gate_summary(full) + surface_note + engines_table + labels_html
        + '<div class="sub-block" id="prompt-set"><div class="sub-label">Замороженный набор промптов</div>' + prompts_html + "</div>"
        + waves_html + sc_html
        + '<div class="sub-block" id="cited-url-check"><div class="sub-label">Существуют ли цитируемые ссылки</div>' + urls_html + "</div>"
    )
    return (
        '<section id="sec-hygiene" class="card">'
        '<div class="sec-head"><h2>Как измерено</h2>'
        '<span class="sec-sub">Движок, версия модели, поиск, локаль, поверхность; набор промптов; волны; оговорки; проверка ссылок</span>'
        f"</div>{body}</section>"
    )


def _render_different(full: dict[str, Any]) -> str:
    reconcile = full.get("reconcile")
    has_rec = bool(reconcile) and isinstance(reconcile, (dict, list))
    items = [
        ("#sec-intents", "Вопросы из задач клиента (JTBD)", "промпты выводятся из jobs-to-be-done и намерений, набор раскрыт полностью",
         "#prompt-set"),
        ("#sec-headline", "Неопределённость показана", "у каждой доли интервал, n и вердикт; «недостаточно данных» — тоже результат",
         "#verdict-rule"),
        ("#sec-recommendations", "Рекомендации со ссылкой на опубликованные эксперименты",
         "у каждого источника уровень доказательности и условия; размер эффекта не обещаем", None),
        ("#sec-experiments", "Журнал экспериментов со статистическим тестом и контролем",
         "мощность до замера, контрольные промпты и конкуренты, вердикт signal / noise / underpowered", None),
        ("#sec-reconcile" if has_rec else "#sec-different", "Сверка нескольких трекеров",
         "таблица сверки ниже" if has_rec else "адаптер и фикстуры, без живых данных", None),
    ]
    lis = "".join(
        f'<li><a href="{href}"><strong>{_esc(title)}</strong></a> — {_esc(text)}'
        + (f' (<a href="{extra}">подробнее</a>)' if extra else "") + "</li>"
        for href, title, text, extra in items
    )
    rec_html = ""
    if has_rec:
        rows = reconcile if isinstance(reconcile, list) else _as_list(_as_dict(reconcile).get("rows"))
        tr = "".join(
            "<tr>" + "".join(f"<td>{_esc(json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)}</td>"
                             for _, v in sorted(_as_dict(r).items())) + "</tr>"
            for r in rows if isinstance(r, dict)
        )
        heads = "".join(f"<th>{_esc(k)}</th>" for k in sorted(_as_dict(rows[0]).keys())) if rows and isinstance(rows[0], dict) else ""
        rec_html = (
            '<div id="sec-reconcile" class="sub-block"><div class="sub-label">Сверка трекеров</div>'
            f'<div class="table-wrap"><table class="data-table"><thead><tr>{heads}</tr></thead><tbody>{tr}</tbody></table></div></div>'
        )
    return (
        '<section id="sec-different" class="card compact">'
        '<div class="sec-head"><h2>Чем это отличается от трекеров</h2>'
        '<span class="sec-sub">Пять мест на этой странице, которых нет у обычного трекера видимости</span></div>'
        f'<ol class="compact-list different-list">{lis}</ol>{rec_html}</section>'
    )



# --------------------------------------------------------------------------- D5: improvement round 13.12
# DESIGN 12.4-12.7 (Fedor's "verifiable measurement" mode) and EXPERT_GEO findings 1, 2, 4, 5, 9.
# Every key is read defensively: absent -> the block says "не измерено", never an exception.

ROLE_WORDS: dict[str, tuple[str, str]] = {
    "recommended": ("рекомендован", "badge-pass"),
    "listed": ("назван", "badge-info"),
    "past_or_not_applicable": ("прошедшее или не подходит", "badge-warn"),
    "negative": ("отговаривает", "badge-fail"),
}
MODE_WORDS: dict[str, str] = {
    "person": "человек",
    "lead-demo": "подтверждено лидом для демо-прогона",
    "auto:test": "подтверждено автоматически (тест)",
    "auto:batch": "подтверждено автоматически (тест)",
}
FUNNEL_COLS: tuple[tuple[str, str], ...] = (
    ("planned", "Запланировано"),
    ("received", "Получено"),
    ("no_ai_block", "Нет AI-блока"),
    ("collection_error", "Ошибка сбора"),
    ("links_not_extracted", "Ссылки не извлечены"),
    ("not_finished", "Не завершено"),
    ("labelled", "Размечено фактов (ответов)"),
    ("labelled_coverage", "Покрытие разметки"),
    ("disputed_facts", "Нужен человек (фактов)"),
    ("answered", "С ответом"),
    ("lost_in_incident", "Потеряно при сбое"),
    ("not_labelled", "Не размечено"),
)
_UNRELIABLE: dict[str, Any] = {}  # metric name -> reliability entry; set at the start of render()
_HEADLINE_REPORT: dict[str, Any] = {}  # the report being rendered (headline_v2 may sit at its top level)


def _mode_words(mode: Any) -> str:
    m = str(mode or "")
    if m.startswith("auto"):
        return f"подтверждено автоматически (тест) [{m}]"
    return MODE_WORDS.get(m, m or MISSING)


def _unreliable_badge(name: str) -> str:
    ent = _UNRELIABLE.get(name)
    if ent is None:
        return ""
    agr = _to_float(_as_dict(ent).get("agreement"))
    n = _as_dict(ent).get("n")
    title = (f"согласие парсера с ручной разметкой {agr * 100:.0f}% на {n} ответах" if agr is not None else
             "metrics.reliability: unreliable")
    return f'<div class="verdict-line"><span class="badge badge-fail unreliable-badge" title="{_esc(title)}">измерение ненадёжно</span></div>'


def _facts_list(full: dict[str, Any]) -> list[dict[str, Any]]:
    """The facts table (DESIGN 12.5) wherever the report carries it."""
    for cand in (full.get("facts"), _as_dict(full.get("facts")).get("facts"), full.get("fact_rows"),
                 _as_dict(full.get("facts_summary")).get("facts"), full.get("facts_table")):
        if isinstance(cand, list):
            out = []
            for f in cand:
                if isinstance(f, dict):
                    if "validation" not in f and f.get("validation_status"):
                        f = {**f, "validation": {"status": f["validation_status"]}}
                    out.append(f)
            return out
    return []


def _metric_val(m: Any) -> float | None:
    d = _as_dict(m)
    return _to_float(d.get("rate") if d.get("rate") is not None else d.get("value"))


def _kn_text(m: Any) -> str:
    d = _as_dict(m)
    k, n = d.get("k"), d.get("n")
    if k is None and isinstance(d.get("num_ids"), list):
        k = len(d["num_ids"])
    if n is None and isinstance(d.get("den_ids"), list):
        n = len(d["den_ids"])
    return f"{_fmt_int(k)} из {_fmt_int(n)}"


def _short_metric(m: Any, label: str, key: str) -> str:
    """'k из n' as a trace button, then value and interval on one line."""
    d = _as_dict(m)
    if not d:
        return f'<span class="muted">{MISSING}</span>'
    btn = _render_trace_button(_esc(_kn_text(d)), _extract_id_list(d.get("den_ids")), _extract_id_list(d.get("num_ids")),
                               label=label, metric_key=key, css_class="cell-val")
    val = _metric_val(d)
    ci = _fmt_ci(d.get("ci95"), "rate")
    return (f'{btn}<div class="cell-ci">{_esc(_fmt_val(val, "rate"))} {_esc(ci if ci != MISSING else "")}</div>'
            + _verdict_badge(d))


def _headline_v2(report: dict[str, Any], full: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """headline_v2 from report.py (D4b) or, until it exists, built here from the metrics blocks."""
    for src in (report.get("headline_v2"), full.get("headline_v2")):
        hv = _as_dict(src)
        if hv.get("sentences") or hv.get("by_engine"):
            return hv, "report"
    metrics = _as_dict(full.get("metrics"))
    hl_be = _as_dict(_as_dict(metrics.get("headline")).get("by_engine")) or _as_dict(metrics.get("by_engine"))
    roles = _as_dict(metrics.get("roles"))
    roles_be = _as_dict(roles.get("by_engine")) if roles.get("source") not in (None, "none") else {}
    by_engine: dict[str, Any] = {}
    for e in sorted(set(hl_be) | set(roles_be)):
        by_engine[e] = {
            "mention": _as_dict(hl_be.get(e)).get("mention_rate"),
            "recommendation": _as_dict(roles_be.get(e)).get("recommendation_rate"),
            "first_place_judged": _as_dict(roles_be.get(e)).get("first_place_rate_judged"),
        }
    sentences = []
    for e, d in by_engine.items():
        parts = []
        for key, word in (("mention", "назван"), ("recommendation", "рекомендован")):
            m = _as_dict(d.get(key))
            if m:
                ci = _fmt_ci(m.get("ci95"), "rate")
                parts.append(f"{word} в {_kn_text(m)} ответов ({_fmt_val(_metric_val(m), 'rate')}"
                             + (f", 95% ДИ {ci}" if ci != MISSING else "") + ")")
            else:
                parts.append(f"{word}: {MISSING}")
        sentences.append(f"{e}: " + ", ".join(parts))
    return {"sentences": sentences, "by_engine": by_engine}, "dashboard"


def _denominator_note(hv: dict[str, Any], sentences: list[str]) -> str:
    """E4 (EXPERT_JUDGE): when the headline sentences use different denominators, say what each one counts."""
    dens = []
    for s in sentences:
        for _, n in re.findall(r"(\d+) из (\d+)", s):
            if int(n) not in dens:
                dens.append(int(n))
    if len(dens) < 2:
        return ""
    engine_n, named_k = {}, {}
    for e, d in _as_dict(hv.get("by_engine")).items():
        m = _as_dict(_as_dict(d).get("mention"))
        if isinstance(m.get("n"), int):
            engine_n.setdefault(m["n"], []).append(str(e))
        if isinstance(m.get("k"), int):
            named_k.setdefault(m["k"], []).append(str(e))
    total = sum(engine_n) if engine_n else None
    parts = []
    for n in dens:
        if n in engine_n:
            parts.append(f"{n}: все ответы {', '.join(engine_n[n])} на вопросы без бренда (знаменатель «назван» и «рекомендован»)")
        elif n in named_k:
            parts.append(f"{n}: только ответы {', '.join(named_k[n])}, где оффер назван (знаменатель доли слияния)")
        elif total is not None and n == total:
            parts.append(f"{n}: все движки вместе")
        else:
            parts.append(f"{n}: ответы одного среза (движок × намерение)")
    return ('<p class="cell-sub denominators-note"><strong>Почему знаменатели разные.</strong> '
            + _esc("; ".join(parts)) + ".</p>")


def _render_headline_v2(report: dict[str, Any], full: dict[str, Any]) -> str:
    hv, origin = _headline_v2(report, full)
    metrics = _as_dict(full.get("metrics"))
    hl_be = _as_dict(_as_dict(metrics.get("headline")).get("by_engine")) or _as_dict(metrics.get("by_engine"))
    sentences = [str(s) for s in _as_list(hv.get("sentences")) if s is not None and str(s).strip()]
    items = []
    for e, d in sorted(_as_dict(hv.get("by_engine")).items()):
        d = _as_dict(d)
        cells = []
        for key, word in (("mention", "Назван"), ("recommendation", "Рекомендован"), ("first_place_judged", "Первым (по разметке фактов)")):
            m = _as_dict(d.get(key))
            # D4b's short form {k, n, rate, ci95} has no ids: take them from the metrics block of the same slice
            if m and not m.get("den_ids"):
                ref = _as_dict(_as_dict(hl_be.get(e)).get("mention_rate")) if key == "mention" else _as_dict(
                    _as_dict(_as_dict(_as_dict(metrics.get("roles")).get("by_engine")).get(e)).get(
                        "recommendation_rate" if key == "recommendation" else "first_place_rate_judged"))
                if ref.get("den_ids"):
                    m = {**ref, **{k: v for k, v in m.items() if v is not None}}
            cells.append(f'<div class="hv2-cell"><div class="sub-label">{_esc(word)}</div>'
                         + _short_metric(m, f"{word} · {e}", f"headline_v2.{e}.{key}") + "</div>")
        items.append(f'<div class="hv2-engine"><div class="hv2-name"><code>{_esc(e)}</code></div>{"".join(cells)}</div>')
    src_note = ("из report.headline_v2" if origin == "report"
                else "собрано страницей из metrics.headline и metrics.roles (report.headline_v2 ещё нет)")
    roles = _as_dict(metrics.get("roles"))
    has_rec = any(_as_dict(_as_dict(d).get("recommendation")) for d in _as_dict(hv.get("by_engine")).values())
    roles_note = ("" if (roles.get("source") not in (None, "none") or has_rec) else
                  f'<p class="cell-sub">Доля рекомендаций: {MISSING} (нет таблицы фактов facts.json)</p>')
    return (
        '<div class="sub-block hv2" id="headline-v2">'
        + "".join(f'<p class="hv2-sentence">{_esc(s)}</p>' for s in sentences)
        + _denominator_note(hv, sentences)
        + (f'<div class="hv2-grid">{"".join(items)}</div>' if items else f'<p class="empty-msg">{MISSING}</p>')
        + roles_note
        + f'<p class="cell-sub">Источник формулировок: {_esc(src_note)}. Знаменатель: все небрендовые ответы движка.</p>'
        + "</div>"
    )


def _render_engine_by_intent(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    ebi = _as_dict(metrics.get("engine_by_intent"))
    cells = _as_dict(ebi.get("cells"))
    if not cells:
        return (f'<div class="sub-block" id="engine-by-intent"><div class="sub-label">Движок × намерение</div>'
                f'<p class="empty-msg">{MISSING} (в отчёте нет metrics.engine_by_intent)</p></div>')
    intent_names = {str(i.get("id")): str(i.get("name") or "") for i in _as_list(full.get("intents")) if isinstance(i, dict)}
    intents = sorted({i for e in cells.values() for i in _as_dict(e)})
    head = "".join(f'<th class="num"><code>{_esc(i)}</code>'
                   + (f'<div class="cell-sub">{_esc(intent_names[i])}</div>' if intent_names.get(i) else "") + "</th>"
                   for i in intents)
    rows = []
    for e in sorted(cells):
        tds = []
        for i in intents:
            c = _as_dict(_as_dict(cells[e]).get(i))
            if not c:
                tds.append(f'<td class="num muted">{MISSING}</td>')
                continue
            tds.append(
                '<td class="num ebi-cell">'
                f'<div class="ebi-line"><span class="ebi-tag">назван</span> '
                + _short_metric(c.get("mention_rate"), f"Назван · {e} · {i}", f"engine_by_intent.{e}.{i}.mention_rate")
                + '</div><div class="ebi-line"><span class="ebi-tag">рекомендован</span> '
                + _short_metric(c.get("recommendation_rate"), f"Рекомендован · {e} · {i}",
                                f"engine_by_intent.{e}.{i}.recommendation_rate")
                + "</div></td>"
            )
        rows.append(f'<tr><th scope="row"><code>{_esc(e)}</code></th>{"".join(tds)}</tr>')
    diffs = []
    for d in _as_list(ebi.get("differences")):
        if not isinstance(d, dict):
            continue
        diff = _to_float(d.get("diff"))
        ci = d.get("ci95") if isinstance(d.get("ci95"), list) and len(d.get("ci95")) == 2 else [None, None]
        lo, hi = _to_float(ci[0]), _to_float(ci[1])
        engs = [str(x) for x in _as_list(d.get("engines"))]
        verdict = str(d.get("verdict") or "")
        text = str(d.get("text") or "").strip()
        if not text:
            mde = _to_float(d.get("mde"))
            text = ("различимо" if verdict == "distinguishable" else
                    f"не различимо, наименьшая различимая разница {mde * 100:.0f} п.п." if mde is not None else
                    "не различимо, наименьшая различимая разница: не измерено")
        cls = "badge-pass" if verdict == "distinguishable" else "badge-muted"
        metric_word = {"mention_rate": "назван", "recommendation_rate": "рекомендован"}.get(str(d.get("metric")), str(d.get("metric") or ""))
        diffs.append(
            f'<li><code>{_esc(d.get("intent_id"))}</code> · {_esc(metric_word)}: '
            f'{_esc(" − ".join(reversed(engs)) if len(engs) == 2 else "")} = '
            f'{_esc(f"{diff * 100:+.0f} п.п." if diff is not None else MISSING)} '
            f'{_esc(f"[{lo * 100:+.0f}; {hi * 100:+.0f}]" if lo is not None and hi is not None else "")} '
            f'<span class="badge {cls}">{_esc(text)}</span></li>'
        )
    summary = [str(s) for s in _as_list(ebi.get("summary")) if s]
    return (
        '<div class="sub-block" id="engine-by-intent"><div class="sub-label">Движок × намерение: названо и рекомендовано '
        '(k из n, нажмите, чтобы открыть ответы)</div>'
        f'<div class="table-wrap"><table class="data-table ebi-table"><thead><tr><th>Движок</th>{head}</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table></div>'
        + (f'<div class="sub-label">Разница движков внутри намерения</div><ul class="compact-list ebi-diffs">{"".join(diffs)}</ul>'
           if diffs else "")
        + (f'<ul class="compact-list cell-sub">{"".join(f"<li>{_esc(s)}</li>" for s in summary)}</ul>' if summary else "")
        + (f'<p class="cell-sub">{_esc(ebi.get("note"))}</p>' if ebi.get("note") else "")
        + "</div>"
    )


def _render_slot_machine(full: dict[str, Any]) -> str:
    """CREATIVE_OPUS idea 2: one buyer question, its repeated answers side by side as ordered brand lists."""
    answers = [a for a in _as_list(full.get("answers")) if isinstance(a, dict)]
    fam = {str(p.get("id")): str(p.get("family") or "") for p in _as_list(full.get("prompts")) if isinstance(p, dict)}
    cells: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for a in answers:
        pid = str(a.get("prompt_id") or "")
        if fam.get(pid, str(a.get("family") or "non_branded")) not in ("", "non_branded"):
            continue
        if a.get("ok") is False:
            continue
        cells.setdefault((pid, str(a.get("engine") or "")), []).append(a)
    if not cells:
        return ('<section id="sec-slot" class="card"><div class="sec-head"><h2>Один вопрос, разные ответы</h2></div>'
                f'<p class="empty-msg">{MISSING}</p></section>')

    def brands_of(a: dict[str, Any]) -> list[dict[str, Any]]:
        bs = [b for b in _as_list(_as_dict(a.get("parsed")).get("brands")) if isinstance(b, dict)
              and (b.get("is_offer") or not _NOT_A_BRAND.search(str(b.get("name_raw") or "").strip()))]
        bs.sort(key=lambda b: b.get("position") if isinstance(b.get("position"), (int, float)) else 9999)
        return bs

    def top1(a: dict[str, Any]) -> str:
        bs = [b for b in _as_list(_as_dict(a.get("parsed")).get("brands")) if isinstance(b, dict)]
        bs.sort(key=lambda b: b.get("position") if isinstance(b.get("position"), (int, float)) else 9999)
        return str(bs[0].get("name_raw") or "") if bs else ""

    key = max(cells, key=lambda k: (len(cells[k]), len({top1(a) for a in cells[k]}), k[0], k[1]))
    group = sorted(cells[key], key=lambda a: (a.get("rep") if isinstance(a.get("rep"), int) else 99, str(a.get("answer_id"))))
    cols = []
    k_named = 0
    for a in group:
        parsed = _as_dict(a.get("parsed"))
        named = bool(parsed.get("offer_mentioned"))
        k_named += named
        bs = brands_of(a)
        lis = "".join(
            f'<li class="{"brand-pill brand-pill-offer" if b.get("is_offer") else "brand-pill"}">{_esc(_fmt_text(b.get("name_raw")))}</li>'
            for b in bs[:8]
        ) or f'<li class="muted">{EMPTY}</li>'
        cols.append(
            '<div class="slot-col">'
            f'<div class="slot-head"><strong>Повтор {_esc(_fmt_int(a.get("rep")))}</strong> '
            f'{_single_answer_button(str(a.get("answer_id") or ""), "Повтор " + _fmt_int(a.get("rep")))}'
            f'<span class="badge {"badge-pass" if named else "badge-muted"}">{"назван" if named else "не назван"}</span></div>'
            f'<ol class="brand-list">{lis}</ol></div>'
        )
    n = len(group)
    p = k_named / n if n else 0.0
    z = 1.96
    if n:
        d = 1 + z * z / n
        c = (p + z * z / (2 * n)) / d
        h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
        ci = [max(0.0, c - h), min(1.0, c + h)]
    else:
        ci = [None, None]
    ptext = next((str(a.get("prompt_text") or "") for a in group if a.get("prompt_text")), "")
    firsts = [top1(a) for a in group]
    ids = [str(a.get("answer_id")) for a in group if a.get("answer_id")]
    num = [str(a.get("answer_id")) for a in group if _as_dict(a.get("parsed")).get("offer_mentioned")]
    return (
        '<section id="sec-slot" class="card"><div class="sec-head"><h2>Один вопрос, разные ответы («игровой автомат»)</h2>'
        '<span class="sec-sub">Один и тот же вопрос покупателя в одном движке, повторы рядом: списки брендов по порядку</span></div>'
        f'<p class="item-body"><code>{_esc(key[0])}</code> · <code>{_esc(key[1])}</code>: «{_esc(ptext)}»</p>'
        f'<div class="slot-grid">{"".join(cols)}</div>'
        f'<p class="item-meta">Первым названо {len(set(firsts))} разных имён в {n} повторах. '
        f'Предложение названо в {_render_trace_button(_esc(f"{k_named} из {n}"), ids, num, label="Игровой автомат", metric_key="slot.mention", css_class="cell-val")} '
        f'повторов: {_esc(_fmt_val(p, "rate"))} {_esc(_fmt_ci(ci, "rate"))}</p>'
        + _render_interval_bar(p, ci, "rate")
        + '<p class="cell-sub">Интервал Уилсона по повторам одного вопроса: только случайность ответов, не «вопросы такого рода вообще». '
        "Списки брендов взяты из разбора парсером; даты, праздники и дни недели убраны как шум разбора.</p></section>"
    )


def _render_rows(full: dict[str, Any]) -> str:
    rows = [r for r in _as_list(full.get("rows")) if isinstance(r, dict)]
    metrics = _as_dict(full.get("metrics"))
    stab = _as_dict(metrics.get("stability"))
    if rows:
        trs = []
        for r in rows:
            num = _extract_id_list(r.get("numerator_ids"))
            den = _extract_id_list(r.get("denominator_ids"))
            rid = str(r.get("row_id") or "")
            trs.append(
                f'<tr><th scope="row">{_esc(_fmt_text(r.get("label")))}<div class="cell-sub"><code>{_esc(rid)}</code></div></th>'
                f'<td><code>{_esc(_fmt_text(r.get("engine")))}</code></td><td>{_esc(_fmt_text(r.get("collector")))}</td>'
                f'<td class="num">{_render_trace_button(_esc(f"{len(num)} из {len(den)}"), den, num, label=str(r.get("label") or rid), metric_key=f"rows.{rid}", css_class="cell-val")}</td>'
                f'<td class="num">{_esc(_fmt_val(r.get("value"), "rate"))}<div class="cell-ci">{_esc(_fmt_ci(r.get("ci95"), "rate"))}</div></td>'
                f'<td>{_verdict_badge({"verdict": r.get("verdict"), "verdict_reason": r.get("verdict_reason")}) if r.get("verdict") else _esc(MISSING)}</td>'
                f'<td class="cell-sub">{_esc(_fmt_text(r.get("calc")))}'
                + (f'<div>фактов-оснований: {len(_extract_id_list(r.get("fact_ids")))}</div>' if r.get("fact_ids") else "")
                + "</td></tr>"
            )
        table = (
            '<div class="table-wrap"><table class="data-table rows-table"><thead><tr><th>Строка</th><th>Движок</th>'
            '<th>Сборщик</th><th class="num">Ответы</th><th class="num">Доля и 95% ДИ</th><th>Вердикт</th><th>Расчёт</th>'
            f'</tr></thead><tbody>{"".join(trs)}</tbody></table></div>'
        )
    else:
        table = f'<p class="empty-msg">Строки отчёта: {MISSING} (в отчёте нет full.rows)</p>'
    if stab:
        stab_html = (
            '<div class="sub-block" id="stability"><div class="sub-label">Устойчивость (отдельно от базовых долей)</div>'
            f'<p class="item-meta">Ячеек: {_esc(_fmt_int(stab.get("n_cells")))}; доля ячеек, где «назван / не назван» меняется между повторами: '
            f'{_esc(_fmt_val(stab.get("flip_rate"), "rate"))}; согласие первого места между повторами: '
            f'{_esc(_fmt_val(stab.get("first_place_agreement"), "rate"))}'
            + (f'; источник: {_esc(stab.get("proxy"))}' if stab.get("proxy") else "") + "</p>"
            + (f'<p class="cell-sub">{_esc(stab.get("note"))}</p>' if stab.get("note") else "")
            + "</div>"
        )
    else:
        stab_html = f'<div class="sub-block" id="stability"><div class="sub-label">Устойчивость</div><p class="empty-msg">{MISSING}</p></div>'
    return (
        '<section id="sec-rows" class="card"><div class="sec-head"><h2>Строки отчёта: числитель, знаменатель, расчёт</h2>'
        '<span class="sec-sub">Этап 6 схемы: доли по базовым ответам; число открывает вопрос, ответ, фразу и ссылки</span></div>'
        + table + stab_html + "</section>"
    )


def _render_competitor_instead(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    ci = _as_dict(metrics.get("competitor_instead"))
    insts = [i for i in _as_list(metrics.get("institutions")) if isinstance(i, dict)]
    if not ci:
        body = f'<p class="empty-msg">Назван конкурент вместо вас: {MISSING} (в отчёте нет metrics.competitor_instead)</p>'
    else:
        rows = []
        for key, m, mk in ([("все движки", ci.get("overall"), "competitor_instead.overall")] if ci.get("overall") else []) + [
            (e, m, f"competitor_instead.by_engine.{e}") for e, m in sorted(_as_dict(ci.get("by_engine")).items())
        ]:
            rows.append(f'<tr><th scope="row"><code>{_esc(key)}</code></th><td class="num">'
                        + _headline_cell(m, f"Назван конкурент вместо вас · {key}", mk) + "</td></tr>")
        comp_rows = []
        for c in _as_list(ci.get("by_competitor"))[:15]:
            if not isinstance(c, dict):
                continue
            look = bool(c.get("declared_lookalike")) or c.get("type") == "lookalike"
            mark = '<span class="badge badge-lookalike">двойник (объявлен клиентом)</span>' if look else ""
            comp_rows.append(
                f'<tr><th scope="row">{_esc(_fmt_text(c.get("name")))} {mark}</th>'
                f'<td class="num">{_headline_cell(c.get("rate"), "Назван вместо вас · " + str(c.get("name") or ""), "competitor_instead.by_competitor." + str(c.get("entity_id") or c.get("name") or ""))}</td></tr>'
            )
        body = (
            '<p class="item-meta">Ответ называет конкурента или двойника и не называет вас. Это победа конкурента, а не путаница '
            'имён: путаница (слияние в одну организацию) показана отдельно в разделе «Идентичность».</p>'
            '<div class="table-wrap"><table class="data-table"><thead><tr><th>Срез</th><th class="num">Назван конкурент вместо вас</th>'
            f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            + ('<div class="sub-label">Кто назван вместо вас</div><div class="table-wrap"><table class="data-table ci-comp">'
               f'<thead><tr><th>Конкурент</th><th class="num">Доля ответов</th></tr></thead><tbody>{"".join(comp_rows)}</tbody></table></div>'
               if comp_rows else "")
            + (f'<p class="cell-sub">{_esc(ci.get("note"))}</p>' if ci.get("note") else "")
        )
    if insts:
        lis = "".join(
            f'<li>{_esc(_fmt_text(i.get("name")))} <span class="badge badge-muted">учреждение</span> '
            f'{_render_metric_cell(i.get("mention_rate"), "rate", label="Учреждение · " + str(i.get("name") or ""), metric_key="institutions." + str(i.get("entity_id") or i.get("name") or "") + ".mention_rate")}</li>'
            for i in insts[:12]
        )
        inst_html = ('<div class="sub-block" id="institutions"><div class="sub-label">Учреждения (университеты и т.п.): '
                     'не конкуренты клуба и не ранжируются вместе с ними</div>'
                     f'<ul class="compact-list inst-list">{lis}</ul></div>')
    else:
        inst_html = ""
    return (
        '<section id="sec-competitor-instead" class="card"><div class="sec-head"><h2>Назван конкурент вместо вас</h2>'
        '<span class="sec-sub">metrics.competitor_instead; учреждения отдельно</span></div>'
        + body + inst_html + "</section>"
    )


def _render_fusion_sources(full: dict[str, Any]) -> str:
    ident = _as_dict(_as_dict(full.get("metrics")).get("identity"))
    srcs = [s for s in _as_list(ident.get("fusion_sources")) if isinstance(s, dict)]
    if not srcs:
        return ""
    lis = "".join(
        f'<li>{_render_link(s.get("url"), css_class="url-link")} — в '
        + _render_trace_button(_esc(_fmt_int(s.get("count") if s.get("count") is not None else len(_extract_id_list(s.get("answer_ids"))))),
                               _extract_id_list(s.get("answer_ids")), _extract_id_list(s.get("answer_ids")),
                               label="Слитые ответы, цитирующие " + str(s.get("url") or ""),
                               metric_key="identity.fusion_sources." + str(s.get("domain") or s.get("url") or ""), css_class="btn-chip")
        + " слитых ответах</li>"
        for s in srcs[:12]
    )
    return ('<div class="sub-block" id="fusion-sources"><div class="sub-label">Процитированные страницы в ответах, где два имени слиты</div>'
            f'<ul class="compact-list">{lis}</ul>'
            + (f'<p class="cell-sub">{_esc(ident.get("fusion_sources_note"))}</p>' if ident.get("fusion_sources_note") else "")
            + "</div>")


def _render_geohealth_excluded(full: dict[str, Any]) -> str:
    gh = _as_dict(full.get("geohealth"))
    ex = _as_list(gh.get("excluded_parts"))
    if not gh:
        return ""
    if not ex:
        return ('<div class="sub-block" id="gh-excluded"><div class="sub-label">Исключённые части</div>'
                f'<p class="cell-sub">{_esc("ни одна часть не исключена" if "excluded_parts" in gh else MISSING + " (в отчёте нет geohealth.excluded_parts)")}</p></div>')
    lis = "".join(
        (f'<li><strong>{_esc(_fmt_text(_as_dict(p).get("label") or _as_dict(p).get("id")))}</strong>: '
         f'{_esc(_fmt_text(_as_dict(p).get("reason") or _as_dict(p).get("verdict")))}</li>') if isinstance(p, dict) else f"<li>{_esc(p)}</li>"
        for p in ex
    )
    return ('<div class="sub-block" id="gh-excluded"><div class="sub-label">Исключённые части (мало данных; веса перенормированы)</div>'
            f'<ul class="compact-list">{lis}</ul></div>')


def _rec_evidence_links(rec: dict[str, Any]) -> str:
    out = []
    for ev in _as_list(rec.get("evidence")):
        if isinstance(ev, dict) and ev.get("url"):
            out.append(_render_link(ev.get("url"), label=str(ev.get("source") or ev.get("url")), css_class="url-link"))
    for eid in _as_list(rec.get("experiment_ids")) + _as_list(rec.get("evidence_ids")):
        out.append(f"<code>{_esc(eid)}</code>")
    return "; ".join(out) or f'<span class="muted">{MISSING}</span>'


def _render_dont_first(full: dict[str, Any]) -> str:
    recs = [r for r in _as_list(full.get("recommendations")) if isinstance(r, dict)]
    extra = [r for r in _as_list(full.get("dont_first")) if isinstance(r, dict)]
    dont = [r for r in recs if r.get("dont_first") or r.get("kind") == "dont" or r.get("group") == "dont"] + extra
    if dont:
        lis = "".join(
            f'<li class="dont-item"><strong>{_esc(_fmt_text(r.get("action")))}</strong>'
            + (f'<div class="cell-sub">{_esc(r.get("dont_first") if isinstance(r.get("dont_first"), str) else (r.get("expected_effect") or ""))}</div>')
            + f'<div class="cell-sub">Эксперимент: {_rec_evidence_links(r)}</div></li>'
            for r in dont
        )
        body = f'<ol class="compact-list dont-list">{lis}</ol>'
    else:
        body = f'<p class="empty-msg">{MISSING}</p>'
    return ('<section id="sec-dont" class="card"><div class="sec-head"><h2>Не тратить время</h2>'
            '<span class="sec-sub">Первым экраном рекомендаций: на что не тратиться, у каждого пункта ссылка на эксперимент</span></div>'
            + body + "</section>")


def _render_own_page(full: dict[str, Any]) -> str:
    """CREATIVE_OPUS idea 4: a wrong statement that also stands on the offer's own page."""
    facts = _facts_list(full)
    by_ans: dict[str, list[dict[str, Any]]] = {}
    for f in facts:
        by_ans.setdefault(str(f.get("answer_id")), []).append(f)
    items = [g for g in _as_list(full.get("gaps")) + _as_list(full.get("recommendations"))
             if isinstance(g, dict) and g.get("source_of_error") == "own_page"]
    if not items:
        return ('<section id="sec-own-page" class="card"><div class="sec-head"><h2>Ваш сайт тоже ошибается</h2></div>'
                f'<p class="empty-msg">{MISSING} (нет разрывов с source_of_error: own_page)</p></section>')
    blocks = []
    for g in items:
        op = _as_dict(g.get("own_page"))
        aids = _extract_id_list(g.get("answer_ids"))
        phrases = []
        for aid in aids[:6]:
            ph = next((f.get("phrase") for f in by_ans.get(aid, []) if f.get("kind") == "mention" and f.get("phrase")), None)
            phrases.append(f'<li>{_single_answer_button(aid, aid)} {_esc("«" + str(ph) + "»" if ph else "")}</li>')
        blocks.append(
            '<div class="sub-block own-page"><div class="own-grid">'
            '<div><div class="sub-label">На вашей странице</div>'
            f'<blockquote class="page-quote">{_esc(_fmt_text(op.get("phrase") or g.get("offer_value")))}</blockquote>'
            f'<div class="cell-sub">{_render_link(op.get("url") or (_as_list(g.get("evidence_urls")) or [None])[0], css_class="url-link")}'
            + (f' · {_esc(op.get("date"))}' if op.get("date") else "") + "</div></div>"
            f'<div><div class="sub-label">В ответах ({len(aids)})</div><ul class="compact-list">{"".join(phrases)}</ul></div>'
            f'</div><p class="item-body">{_esc(_fmt_text(g.get("finding") or g.get("action")))}</p></div>'
        )
    return ('<section id="sec-own-page" class="card"><div class="sec-head"><h2>Ваш сайт тоже ошибается</h2>'
            '<span class="sec-sub">Неверное утверждение стоит и на вашей странице: источник ошибки — страница</span></div>'
            + "".join(blocks) + "</section>")


def _render_feasible(full: dict[str, Any]) -> str:
    exps = [e for e in _as_list(full.get("experiments")) if isinstance(e, dict)]
    if not any("feasible_before" in e for e in exps):
        return ""
    def one(e: dict[str, Any]) -> str:
        fb = e.get("feasible_before")
        if isinstance(fb, dict):  # experiments.py (D3b): {deadline, feasible, earliest_readout, sentence}
            ok, dl = bool(fb.get("feasible")), _fmt_text(fb.get("deadline"))
            badge = (f'<span class="badge badge-pass">реально до {_esc(dl)}</span>' if ok else
                     f'<span class="badge badge-muted">не успеть до {_esc(dl)}; ответ не раньше {_esc(_fmt_text(fb.get("earliest_readout")))}</span>')
            sent = f'<div class="cell-sub">{_esc(fb.get("sentence"))}</div>' if fb.get("sentence") else ""
        else:
            badge = (f'<span class="badge badge-pass">реально до {_esc(fb)}</span>' if fb
                     else '<span class="badge badge-muted">не успеть до хакатона</span>')
            sent = ""
        return f'<li><code>{_esc(e.get("id"))}</code> {_esc(_fmt_text(e.get("title")))}: {badge}{sent}</li>'

    lis = "".join(one(e) for e in exps)
    return f'<div class="sub-block" id="feasible"><div class="sub-label">Что реально до 18.12</div><ul class="compact-list">{lis}</ul></div>'


def _funnel_row(name: str, d: dict[str, Any]) -> str:
    tds = []
    for key, _ in FUNNEL_COLS:
        v = d.get(key)
        tds.append(f'<td class="num">{_esc(_fmt_val(v, "rate") if key == "labelled_coverage" else _fmt_int(v))}</td>')
    return f'<tr><th scope="row"><code>{_esc(name)}</code></th>{"".join(tds)}</tr>'


def _render_funnel(full: dict[str, Any]) -> str:
    fun = _as_dict(full.get("funnel")) or _as_dict(_as_dict(full.get("metrics")).get("funnel"))
    if not fun:
        body = f'<p class="empty-msg">Воронка: {MISSING} (нет full.funnel и metrics.funnel)</p>'
    else:
        overall = _as_dict(fun.get("overall")) or ({k: v for k, v in fun.items() if not isinstance(v, (dict, list))}
                                                    if "planned" in fun else {})  # report.py may flatten the totals
        rows = [_funnel_row("все", overall)] if overall else []
        rows += [_funnel_row(e, _as_dict(d)) for e, d in sorted(_as_dict(fun.get("by_engine")).items())]
        rows += [_funnel_row("сборщик " + c, _as_dict(d)) for c, d in sorted(_as_dict(fun.get("by_collector")).items())]
        by_set = _as_dict(fun.get("by_set")) or _as_dict(fun.get("by_engine_set"))
        rows += ([_funnel_row("набор " + k, _as_dict(d)) for k, d in sorted(by_set.items())] if by_set else
                 [_funnel_row(k + " (пересчёт по ответам)", d) for k, d in _funnel_by_set(full)])
        heads = "".join(f'<th class="num">{_esc(lbl)}</th>' for _, lbl in FUNNEL_COLS)
        body = (f'<div class="table-wrap"><table class="data-table funnel-table"><thead><tr><th>Срез</th>{heads}</tr></thead>'
                f'<tbody>{"".join(rows)}</tbody></table></div>'
                + ("" if fun.get("by_collector") else '<p class="cell-sub">По сборщикам: в замере один сборщик на движок (CLI); разбивка по сборщикам не передана.</p>')
                + (f'<p class="cell-sub">{_esc(fun.get("note"))}</p>' if fun.get("note") else ""))
    fs = _as_dict(full.get("facts_summary"))
    fs_html = ""
    if fs:
        fs_html = ('<p class="item-meta">Таблица фактов: '
                   + _esc("; ".join(f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}"
                                    for k, v in sorted(fs.items()) if k != "facts"))[:1200] + "</p>")
    return ('<section id="sec-funnel" class="card"><div class="sec-head"><h2>Воронка: запланировано, получено, размечено</h2>'
            '<span class="sec-sub">Этап 4 и сводка этапа 6: знаменатели всех долей</span></div>' + body + fs_html + "</section>")


def _vk(m: Any) -> str:
    m = _as_dict(m)
    if not m or m.get("n") in (None, 0):
        return "нет ответов"
    ci = m.get("ci95") or [None, None]
    iv = (f" [{_fmt_val(ci[0], 'rate')}; {_fmt_val(ci[1], 'rate')}]" if len(ci) == 2 and None not in ci else "")
    return f"{m.get('k')} из {m.get('n')}{iv}"


VER_ENGINE = {"claude-cli": "Claude", "gemini": "Gemini"}


def _render_verifiable(full: dict[str, Any]) -> str:
    """F8: the verifiable-measurement block (metrics.verifiable): gates, funnel, per-engine headline with
    prompt-clustered intervals, question types, confirmed alternatives, stability, click path."""
    v = _as_dict(_as_dict(full.get("metrics")).get("verifiable"))
    if not v or v.get("error"):
        return ""
    E = lambda e: VER_ENGINE.get(e, e)
    g = _as_dict(v.get("gates"))
    parts = ['<div class="sub-block"><div class="sub-label">Шаги подтверждения</div>'
             f'<p>{_esc(g.get("sentence"))}</p></div>']
    fun = _as_dict(v.get("funnel"))
    cols = (("planned", "Запланировано"), ("received", "Получено файлов"), ("answered", "С ответом"),
            ("collection_error", "Ошибка сбора"), ("not_finished", "Не завершено"),
            ("lost_in_incident", "Потеряно при сбое"), ("names_offer_or_confirmed_alternative", "Назван оффер или альтернатива"),
            ("labelled", "Размечено"), ("not_labelled", "Не размечено"), ("disputed_facts", "Спорных фактов"))
    rows = []
    for name, d in [("все", _as_dict(fun.get("overall")))] + [(E(e), _as_dict(x)) for e, x in sorted(_as_dict(fun.get("by_engine")).items())]:
        rows.append(f'<tr><th scope="row">{_esc(name)}</th>' + "".join(f'<td class="num">{_esc(_fmt_int(d.get(k)))}</td>' for k, _ in cols)
                    + f'<td>{"сходится" if d.get("adds_up") else "не сходится"}</td></tr>')
    parts.append('<div class="sub-block"><div class="sub-label">Воронка знаменателей</div><div class="table-wrap"><table class="data-table">'
                 '<thead><tr><th>Срез</th>' + "".join(f'<th class="num">{_esc(l)}</th>' for _, l in cols)
                 + '<th>Запланировано = получено + потеряно</th></tr></thead><tbody>' + "".join(rows) + '</tbody></table></div>'
                 f'<p class="cell-sub">{_esc(fun.get("sentence"))}</p><p class="cell-sub">{_esc(fun.get("failed_sentence"))}</p></div>')
    hl = _as_dict(v.get("headline"))
    hrows = []
    for e, h in sorted(hl.items()):
        h = _as_dict(h)
        n, r = _as_dict(h.get("named")), _as_dict(h.get("recommended"))
        hrows.append(f'<tr><th scope="row">{_esc(E(e))}</th><td>{_esc(_vk(n))}</td><td>{_esc(n.get("verdict_text"))}</td>'
                     f'<td>{_esc(_vk(r))}</td><td>{_esc(r.get("verdict_text"))}</td></tr>')
    parts.append('<div class="sub-block"><div class="sub-label">Заголовок по движкам: небрендовые вопросы, базовые ответы</div>'
                 '<div class="table-wrap"><table class="data-table"><thead><tr><th>Движок</th><th>Назван (k из n, 95% ДИ по вопросам)</th>'
                 '<th>Вердикт</th><th>Рекомендован (k из n, 95% ДИ)</th><th>Вердикт</th></tr></thead><tbody>' + "".join(hrows)
                 + '</tbody></table></div>' + "".join(f"<p>{_esc(s)}</p>" for s in v.get("headline_sentences") or [])
                 + f'<p class="cell-sub">{_esc(v.get("verdict_summary"))} <a href="#why-not-enough">Почему и сколько ответов нужно</a>. '
                 'Упоминание не считается рекомендацией: роль берётся из проверенных фактов.</p></div>')
    qrows = []
    for qt, d in _as_dict(v.get("by_question_type")).items():
        d = _as_dict(d)
        cells = "; ".join(f"{E(e)}: назван {_vk(_as_dict(x).get('named'))}, рекомендован {_vk(_as_dict(x).get('recommended'))}"
                          for e, x in sorted(_as_dict(d.get("by_engine")).items()))
        qrows.append(f'<tr><th scope="row">{_esc(qt)}</th><td>{"брендовый" if d.get("branded") else "небрендовый"}</td>'
                     f'<td>{"да" if d.get("in_headline") else "нет"}</td><td class="num">{_esc(d.get("n_prompts"))}</td><td>{_esc(cells)}</td></tr>')
    parts.append('<div class="sub-block"><div class="sub-label">По типам вопросов</div><div class="table-wrap"><table class="data-table">'
                 '<thead><tr><th>Тип</th><th>Бренд в вопросе</th><th>В заголовке</th><th class="num">Вопросов</th><th>По движкам</th></tr></thead><tbody>'
                 + "".join(qrows) + '</tbody></table></div><p class="cell-sub">Брендовые типы (comparison, single_choice) называют оффер в самом вопросе и в небрендовый заголовок не входят.</p></div>')
    al = _as_dict(v.get("alternatives"))
    arows = [f'<tr><th scope="row">{_esc(a.get("name"))}</th>' + "".join(f"<td>{_esc(E(e))}: {_esc(_vk(m))}</td>" for e, m in sorted(_as_dict(a.get("by_engine")).items())) + "</tr>"
             for a in _as_list(al.get("confirmed")) if isinstance(a, dict)]
    rej = "".join(f'<li>{_esc(a.get("name"))}: {_esc(a.get("reason"))}</li>' for a in _as_list(al.get("rejected_or_unverified")) if isinstance(a, dict))
    parts.append('<div class="sub-block"><div class="sub-label">Подтверждённые альтернативы: доля ответов, где названа</div>'
                 '<div class="table-wrap"><table class="data-table"><tbody>' + "".join(arows) + '</tbody></table></div>'
                 f'<p class="cell-sub">{_esc(al.get("note"))}</p><p>Отклонены или не проверены на шаге подтверждения:</p><ul class="compact-list">{rej}</ul></div>')
    st = _as_dict(v.get("stability"))
    srows = "".join(f'<tr><td>{_esc(c.get("prompt_id"))}</td><td>{_esc(E(c.get("engine")))}</td><td class="num">{_esc(c.get("answers"))}</td>'
                    f'<td class="num">{_esc(c.get("named"))}</td><td class="num">{_esc(c.get("recommended"))}</td></tr>'
                    for c in _as_list(st.get("cells")) if isinstance(c, dict))
    parts.append('<div class="sub-block"><div class="sub-label">Устойчивость (набор из трёх вопросов)</div><div class="table-wrap"><table class="data-table">'
                 '<thead><tr><th>Вопрос</th><th>Движок</th><th class="num">Ответов</th><th class="num">Назван</th><th class="num">Рекомендован</th></tr></thead>'
                 f'<tbody>{srows}</tbody></table></div><p>{_esc(st.get("sentence"))}</p></div>')
    clicks = []
    amap_v = {str(a.get("answer_id")): a for a in _as_list(full.get("answers")) if isinstance(a, dict)}
    for c in _as_list(v.get("click_path")):
        c = _as_dict(c)
        eng, what = (str(c.get("number") or ".").split(".", 1) + [""])[:2]
        links = "".join(f'<li><a href="{_esc(u)}" rel="noopener nofollow">{_esc(u)}</a></li>' for u in _as_list(c.get("links")) if isinstance(u, str) and u.startswith("http"))
        clicks.append(f'<li><b>{_esc(E(eng))}, {"назван" if what == "named" else "рекомендован"} №{_esc(c.get("n"))}</b> '
                      f'вопрос {_esc(c.get("prompt_id"))}: «{_esc(c.get("question"))}»; ответ <code>{_esc(c.get("answer_id"))}</code>'
                      + _phrase_block(c, _as_dict(amap_v.get(str(c.get("answer_id")))))
                      + (f'<ul class="compact-list">{links}</ul>' if links else '<p class="cell-sub">Ссылок в ответе нет.</p>') + '</li>')
    parts.append('<div class="sub-block"><div class="sub-label">Путь клика: каждый ответ за числами заголовка</div>'
                 + (f'<ol>{"".join(clicks)}</ol>' if clicks else '<p>За числами заголовка нет ни одного ответа с упоминанием.</p>') + '</div>')
    return ('<section id="sec-verifiable" class="card"><div class="sec-head"><h2>Проверяемый замер</h2>'
            '<span class="sec-sub">Шаги подтверждения, воронка, заголовок по движкам, типы вопросов, альтернативы, устойчивость, путь клика</span></div>'
            + "".join(parts) + "</section>")


def _alt_reason(a: dict[str, Any], shared_note: str) -> str:
    """The reason for one alternative. A note written once for the whole list ('rejected: pages not readable (02,03),
    capacity not stated (08)') is split by the ids in brackets; otherwise the note itself."""
    note = str(a.get("decision_note") or "")
    if not shared_note or note != shared_note:
        return note
    num = re.sub(r"\D", "", str(a.get("offer_id") or ""))
    if a.get("status") == "rejected" and num:
        tail = note.split("rejected:", 1)[1] if "rejected:" in note else note
        for reason, ids in re.findall(r"([^,;:()]+?)\s*\(([\d,\s]+)\)", tail):
            if num.zfill(2) in [x.strip().zfill(2) for x in ids.split(",")]:
                return reason.strip()
        return "см. заметку под таблицей"
    return "подтверждена (заметка под таблицей)" if a.get("status") == "confirmed" else "см. заметку под таблицей"


def _render_gates(report: dict[str, Any], full: dict[str, Any]) -> str:
    conf = _as_dict(full.get("confirmation"))
    pv = _as_dict(full.get("plan_version"))
    appr_raw = full.get("approval")
    appr_d = _as_dict(appr_raw)
    if appr_d.get("status") and not appr_d.get("approved_by"):  # report.py approval_block without an approval record
        approvals = []
    else:
        approvals = [a for a in (_as_list(appr_raw) or ([appr_raw] if isinstance(appr_raw, dict) else [])) if isinstance(a, dict)]
    if not conf and isinstance(appr_d.get("confirmation"), dict):
        conf = appr_d["confirmation"]
    alts_doc = full.get("alternatives")
    alts = [a for a in (_as_list(_as_dict(alts_doc).get("alternatives")) or _as_list(alts_doc)) if isinstance(a, dict)]
    queue_raw = full.get("review_queue")
    queue = [q for q in (_as_list(_as_dict(queue_raw).get("items")) or _as_list(queue_raw)) if isinstance(q, dict)]
    # human step 1: confirmation
    if conf:
        items = _as_dict(conf.get("items"))
        conf_html = (f'<p class="item-body">Подтвердил: <strong>{_esc(_fmt_text(conf.get("confirmed_by")))}</strong>, '
                     f'{_esc(_fmt_text(conf.get("confirmed_at")))}; режим: <strong>{_esc(_mode_words(conf.get("mode")))}</strong></p>'
                     + (f'<p class="cell-sub">Пункты: {_esc(", ".join(f"{k}: {chr(10003) if v else chr(10007)}" for k, v in sorted(items.items())))}</p>' if items else "")
                     + (f'<p class="cell-sub">{_esc(conf.get("note"))}</p>' if conf.get("note") else ""))
    else:
        conf_html = f'<p class="empty-msg">Подтверждение офферов: {MISSING}</p>'
    # plan version and human step 2
    if pv:
        h = str(pv.get("content_hash") or "")
        exp = _as_dict(pv.get("expected"))
        stab = _as_dict(pv.get("stability"))
        pv_html = (f'<p class="item-body">Версия плана <strong>{_esc(_fmt_int(pv.get("version")))}</strong>, пресет '
                   f'<code>{_esc(_fmt_text(pv.get("preset")))}</code>, отпечаток <code title="{_esc(h)}">{_esc(h[:16] or MISSING)}</code></p>'
                   f'<p class="cell-sub">Движки: {_esc(", ".join(str(e) for e in _as_list(pv.get("engines"))) or MISSING)}; вопросов: '
                   f'{_esc(len(_as_list(pv.get("prompt_ids"))))}; базовых повторов: {_esc(_fmt_int(pv.get("base_reps")))}; '
                   f'набор на устойчивость: {_esc(len(_as_list(stab.get("prompt_ids"))))} вопросов × {_esc(_fmt_int(stab.get("extra_reps")))}; '
                   f'ожидается вызовов: {_esc(_fmt_int(exp.get("calls_total")))}</p>')
    else:
        h = ""
        pv_html = f'<p class="empty-msg">Версия плана: {MISSING}</p>'
    if approvals:
        lis = "".join(
            f'<li>Запуск одобрил: <strong>{_esc(_fmt_text(a.get("approved_by")))}</strong>, {_esc(_fmt_text(a.get("approved_at")))}; '
            f'режим: <strong>{_esc(_mode_words(a.get("mode")))}</strong>; отпечаток <code>{_esc(str(a.get("content_hash") or "")[:16])}</code>'
            + (' <span class="badge badge-pass">совпадает с версией плана</span>' if h and a.get("content_hash") == h else
               (' <span class="badge badge-fail">не совпадает с версией плана</span>' if h else ""))
            + "</li>" for a in approvals)
        appr_html = f'<ul class="compact-list">{lis}</ul>'
    elif appr_d.get("status"):
        appr_html = (f'<p class="item-body"><span class="badge badge-warn">{_esc(appr_d.get("status"))}</span> '
                     f'{_esc(_fmt_text(appr_d.get("label")))}</p>')
    else:
        appr_html = f'<p class="empty-msg">Одобрение запуска: {MISSING}</p>'
    # alternatives (stage 2); one note written for the whole list is shown once, each row gets its own reason
    notes = {str(a.get("decision_note") or "") for a in alts}
    shared_note = next(iter(notes)) if len(alts) > 1 and len(notes) == 1 and next(iter(notes)) else ""
    if alts:
        trs = "".join(
            f'<tr><th scope="row"><code>{_esc(_fmt_text(a.get("offer_id")))}</code> {_esc(_fmt_text(a.get("name")))}</th>'
            f'<td>{_render_link(a.get("url"), css_class="url-link")}</td>'
            f'<td>«{_esc(_fmt_text(a.get("basis")))}»<div class="cell-sub">{_render_link(a.get("basis_url"), css_class="url-link") if a.get("basis_url") else ""}</div></td>'
            f'<td>{_esc("; ".join(f"{k}: {v}" for k, v in sorted(_as_dict(a.get("facts")).items()) if v not in (None, "", [])) or MISSING)}</td>'
            f'<td><span class="badge {"badge-pass" if a.get("status") == "confirmed" else "badge-fail" if a.get("status") == "rejected" else "badge-warn"}">{_esc(ALT_STATUS_WORDS.get(str(a.get("status")), _fmt_text(a.get("status"))))}</span>'
            f'<div class="cell-sub">{_esc(_fmt_text(a.get("decided_by")))}{(" · " + _esc(_fmt_text(a.get("decided_at")))) if a.get("decided_at") else ""}</div>'
            + (f'<div class="alt-reason">{"причина отказа" if a.get("status") == "rejected" else "основание решения"}: {_esc(_alt_reason(a, shared_note))}</div>'
               if a.get("decision_note") else ('<div class="alt-reason">причина отказа: не записана</div>' if a.get("status") == "rejected" else ""))
            + '</td></tr>'
            for a in alts)
        alts_html = ('<div class="table-wrap"><table class="data-table alts-table"><thead><tr><th>Альтернатива</th><th>Точная страница</th>'
                     f'<th>Основание (фраза страницы)</th><th>Факты страницы</th><th>Решение человека</th></tr></thead><tbody>{trs}</tbody></table></div>'
                     + (f'<p class="cell-sub">Заметка к решению (одна на весь список): {_esc(shared_note)}</p>' if shared_note else ""))
    else:
        alts_html = f'<p class="empty-msg">Альтернативы: {MISSING} (в отчёте нет full.alternatives)</p>'
    looks = [str(x) for x in _as_list(_as_dict(full.get("offer")).get("lookalikes")) if x]
    looks_html = (f'<p class="cell-sub">Объявленные двойники (отдельный список, в альтернативы не входят): {_esc(", ".join(looks))}</p>'
                  if looks else "")
    # review queue: disputed facts, never counted
    if queue:
        lis = "".join(
            f'<li><span class="badge {"badge-warn" if q.get("status", "open") == "open" else "badge-muted"}">'
            f'{"нужен человек" if q.get("status", "open") == "open" else "решено"}</span> '
            f'{_single_answer_button(str(q.get("answer_id") or ""), str(q.get("answer_id") or ""))} '
            f'<code>{_esc(_fmt_text(q.get("fact_id")))}</code>: {_esc("; ".join(str(r) for r in _as_list(q.get("reasons"))) or MISSING)}'
            + (f' <span class="cell-sub">«{_esc(q.get("phrase"))}»</span>' if q.get("phrase") else "")
            + "</li>" for q in queue)
        queue_html = (f'<ul class="compact-list review-queue">{lis}</ul>'
                      '<p class="cell-sub">Спорные факты в доли не входят, пока человек их не решит. '
                      '<a href="#review-gate">Каждый факт с фразой из ответа и выбором человека</a>.</p>')
    else:
        queue_html = ('<p class="cell-sub">Очередь на проверку человеком пуста.</p>' if isinstance(queue_raw, (list, dict))
                      else f'<p class="empty-msg">Очередь на проверку: {MISSING}</p>')
    return (
        '<section id="sec-gates" class="card"><div class="sec-head"><h2>Шаги человека, план и альтернативы</h2>'
        '<span class="sec-sub">Кто подтвердил офферы, кто одобрил план и в каком режиме; версия плана с отпечатком</span></div>'
        '<div class="sub-block"><div class="sub-label">Шаг 1: подтверждение рынка, оффера, фраз и альтернатив</div>' + conf_html + "</div>"
        '<div class="sub-block"><div class="sub-label">Альтернативы (этап 2)</div>' + alts_html + looks_html + "</div>"
        '<div class="sub-block"><div class="sub-label">План замера</div>' + pv_html + "</div>"
        '<div class="sub-block"><div class="sub-label">Шаг 2: «Запустить»</div>' + appr_html + "</div>"
        '<div class="sub-block" id="review-queue"><div class="sub-label">Нужен человек: спорные факты</div>' + queue_html + "</div>"
        "</section>"
    )


def _render_caveats(report: dict[str, Any]) -> str:
    caveats = [str(c) for c in _as_list(report.get("caveats")) if c is not None and str(c).strip()]
    body = (f'<ul class="compact-list">{"".join(f"<li>{_esc(c)}</li>" for c in caveats)}</ul>' if caveats
            else f'<p class="empty-msg">{EMPTY}</p>')
    return ('<section id="sec-caveats" class="card"><div class="sec-head"><h2>Оговорки замера</h2>'
            '<span class="sec-sub">После результатов и метода</span></div>' + body + "</section>")


# --------------------------------------------------------------------------- E4: gated measurement (DESIGN 12.3-12.7)
# Offer next to its confirmed alternatives, results by question type (branded apart), funnel by engine and set.
# Sources in order: report.headline_v2 / full.rows (report.py), then metrics, then a page-side count from the facts and
# answers the report embeds; the page says which one it used.

BRANDED_QTYPES = ("comparison", "single_choice")
QTYPE_WORDS: dict[str, str] = {
    "open_search": "открытый поиск", "ranking": "рейтинг", "condition": "условие", "purchase": "покупка или заказ",
    "comparison": "сравнение (называет оффер)", "single_choice": "один выбор (называет оффер)",
}
ALT_STATUS_WORDS: dict[str, str] = {"confirmed": "подтверждена", "rejected": "отклонена", "proposed": "не решено"}


def _alternatives_list(full: dict[str, Any]) -> list[dict[str, Any]]:
    doc = full.get("alternatives")
    return [a for a in (_as_list(_as_dict(doc).get("alternatives")) or _as_list(doc)) if isinstance(a, dict)]


def _prompt_meta(full: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(p.get("id")): p for p in _as_list(full.get("prompts")) if isinstance(p, dict)}


def _answer_failed(a: dict[str, Any]) -> bool:
    return bool(a.get("error_category")) or a.get("ok") is False or str(a.get("status") or "answered") not in (
        "answered", "links_not_extracted")


def _base_nonbranded(full: dict[str, Any]) -> list[dict[str, Any]]:
    pm = _prompt_meta(full)
    out = []
    for a in _as_list(full.get("answers")):
        if not isinstance(a, dict) or _answer_failed(a) or str(a.get("set") or "base") != "base":
            continue
        p = _as_dict(pm.get(str(a.get("prompt_id"))))
        fam = str(p.get("family") or a.get("family") or "non_branded")
        branded = p.get("branded") if p.get("branded") is not None else a.get("branded")
        if fam != "non_branded" or branded is True:
            continue
        out.append(a)
    return out


def _page_offer_shares(full: dict[str, Any], offer_id: str) -> dict[str, dict[str, Any]]:
    """Named / recommended per engine for one offer from the facts table: answers with a disputed fact about this
    offer leave numerator and denominator (DESIGN 12.5)."""
    facts = [f for f in _facts_list(full) if str(f.get("offer_id") or "offer") == offer_id]
    by_ans: dict[str, list[dict[str, Any]]] = {}
    for f in facts:
        by_ans.setdefault(str(f.get("answer_id")), []).append(f)
    out: dict[str, dict[str, Any]] = {}
    for a in _base_nonbranded(full):
        aid = str(a.get("answer_id") or "")
        fs = by_ans.get(aid, [])
        if any(_as_dict(f.get("validation")).get("status") == "disputed" for f in fs):
            continue
        e = str(a.get("engine") or "")
        d = out.setdefault(e, {"den": [], "named": [], "rec": []})
        d["den"].append(aid)
        valid = [f for f in fs if _as_dict(f.get("validation")).get("status", "valid") != "disputed"]
        named = any(f.get("kind") in ("mention", "recommendation", "place") for f in valid)
        if not fs and offer_id == "offer":
            named = bool(_as_dict(a.get("parsed")).get("offer_mentioned"))
        if named:
            d["named"].append(aid)
        if any(f.get("kind") == "recommendation" or (f.get("kind") == "mention" and f.get("role") == "recommended") for f in valid):
            d["rec"].append(aid)
    return out


def _hv2_offer_block(report: dict[str, Any], full: dict[str, Any], offer_id: str) -> dict[str, Any]:
    """headline_v2 per offer, whichever of the shapes report.py writes: by_offer / alternatives / offers."""
    for src in (report.get("headline_v2"), full.get("headline_v2")):
        hv = _as_dict(src)
        for key in ("by_offer", "alternatives", "offers"):
            cand = hv.get(key)
            if isinstance(cand, dict) and isinstance(cand.get(offer_id), dict):
                blk = _as_dict(cand[offer_id])
                return _as_dict(blk.get("by_engine")) or blk
            if isinstance(cand, list):
                for c in cand:
                    if isinstance(c, dict) and str(c.get("offer_id")) == offer_id:
                        return _as_dict(c.get("by_engine"))
        if offer_id == "offer" and isinstance(hv.get("by_engine"), dict):
            return _as_dict(hv["by_engine"])
    return {}


def _rows_offer_block(full: dict[str, Any], offer_id: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for r in _as_list(full.get("rows")):
        if not isinstance(r, dict) or str(r.get("offer_id") or "offer") != offer_id:
            continue
        rid = str(r.get("row_id") or "") + " " + str(r.get("metric") or "")
        key = "recommendation" if ("rec" in rid or "recommend" in rid) else "mention" if ("mention" in rid or "named" in rid) else None
        if key and r.get("engine"):
            out.setdefault(str(r["engine"]), {})[key] = {
                "k": len(_extract_id_list(r.get("numerator_ids"))), "n": len(_extract_id_list(r.get("denominator_ids"))),
                "rate": r.get("value"), "ci95": r.get("ci95"),
                "num_ids": _extract_id_list(r.get("numerator_ids")), "den_ids": _extract_id_list(r.get("denominator_ids"))}
    return out


def _share_cell(m: Any, label: str, key: str) -> str:
    d = _as_dict(m)
    if not d:
        return f'<td class="num muted">{MISSING}</td>'
    return f'<td class="num">{_short_metric(d, label, key)}</td>'


def _render_offer_vs_alternatives(report: dict[str, Any], full: dict[str, Any]) -> str:
    alts = [a for a in _alternatives_list(full) if a.get("status") == "confirmed"]
    if not alts:
        return ""
    offer_name = str(_as_dict(full.get("offer")).get("name") or "оффер")
    entries = [("offer", offer_name)] + [(str(a.get("offer_id")), str(a.get("name") or a.get("offer_id"))) for a in alts]
    engines = sorted({str(a.get("engine")) for a in _base_nonbranded(full) if a.get("engine")})
    # one source for the whole table, so offer and alternatives share one denominator
    def page_block(oid: str) -> dict[str, Any]:
        page = _page_offer_shares(full, oid)
        return {e: {"mention": {"k": len(d["named"]), "n": len(d["den"]), "rate": (len(d["named"]) / len(d["den"]) if d["den"] else None),
                                   "num_ids": d["named"], "den_ids": d["den"]},
                       "recommendation": {"k": len(d["rec"]), "n": len(d["den"]), "rate": (len(d["rec"]) / len(d["den"]) if d["den"] else None),
                                          "num_ids": d["rec"], "den_ids": d["den"]}} for e, d in page.items()}

    src, blocks = "страница по таблице фактов", {oid: page_block(oid) for oid, _ in entries}
    for name_src, fn in (("report.headline_v2", lambda o: _hv2_offer_block(report, full, o)),
                         ("full.rows", lambda o: _rows_offer_block(full, o))):
        cand = {oid: fn(oid) for oid, _ in entries}
        if all(cand.values()):
            src, blocks = name_src, cand
            break
    sources = {src}
    trs = []
    for oid, name in entries:
        blk = blocks[oid]
        tds = []
        for e in engines:
            eb = _as_dict(blk.get(e))
            tds.append(_share_cell(eb.get("mention"), f"Назван · {name} · {e}", f"alt.{oid}.{e}.mention"))
            tds.append(_share_cell(eb.get("recommendation"), f"Рекомендован · {name} · {e}", f"alt.{oid}.{e}.recommendation"))
        cls = ' class="offer-row"' if oid == "offer" else ""
        trs.append(f'<tr{cls}><th scope="row"><code>{_esc(oid)}</code> {_esc(name)}</th>{"".join(tds)}</tr>')
    head = "".join(f'<th class="num">{_esc(e)}: назван</th><th class="num">{_esc(e)}: рекомендован</th>' for e in engines)
    return ('<div class="sub-block" id="offer-vs-alternatives"><div class="sub-label">Оффер рядом с подтверждёнными '
            'альтернативами: назван и рекомендован, по движкам (небрендовые вопросы, базовый набор)</div>'
            f'<div class="table-wrap"><table class="data-table alt-shares"><thead><tr><th>Оффер</th>{head}</tr></thead>'
            f'<tbody>{"".join(trs)}</tbody></table></div>'
            f'<p class="cell-sub">Источник чисел: {_esc(", ".join(sorted(sources)))}. Знаменатель у всех строк один: '
            "базовые небрендовые ответы движка; ответ со спорным фактом об этом оффере выходит из числителя и знаменателя.</p></div>")


def _qtype_rows(full: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], str]:
    bqt = _as_dict(_as_dict(full.get("metrics")).get("by_question_type"))
    if bqt:
        return {str(k): _as_dict(v) for k, v in bqt.items()}, "metrics.by_question_type"
    pm = _prompt_meta(full)
    out: dict[str, dict[str, Any]] = {}
    for a in _as_list(full.get("answers")):
        if not isinstance(a, dict) or _answer_failed(a) or str(a.get("set") or "base") != "base":
            continue
        qt = str(_as_dict(pm.get(str(a.get("prompt_id")))).get("question_type") or a.get("question_type") or "")
        if not qt:
            continue
        d = out.setdefault(qt, {"den": [], "num": []})
        d["den"].append(str(a.get("answer_id")))
        if _as_dict(a.get("parsed")).get("offer_mentioned"):
            d["num"].append(str(a.get("answer_id")))
    return ({k: {"mention_rate": {"k": len(v["num"]), "n": len(v["den"]), "rate": len(v["num"]) / len(v["den"]) if v["den"] else None,
                                  "num_ids": v["num"], "den_ids": v["den"]}} for k, v in out.items()},
            "страница по ответам (парсер)" if out else "")


def _render_question_types(full: dict[str, Any]) -> str:
    rows, src = _qtype_rows(full)
    if not rows:
        return ""

    def table(keys: list[str]) -> str:
        trs = []
        for qt in keys:
            d = rows[qt]
            m = d.get("mention_rate") if isinstance(d.get("mention_rate"), dict) else (d.get("mention") or d)
            r = d.get("recommendation_rate") or d.get("recommendation")
            trs.append(f'<tr><th scope="row">{_esc(QTYPE_WORDS.get(qt, qt))} <code>{_esc(qt)}</code></th>'
                       + _share_cell(m, f"Назван · {qt}", f"qtype.{qt}.mention")
                       + _share_cell(r, f"Рекомендован · {qt}", f"qtype.{qt}.recommendation") + "</tr>")
        return ('<div class="table-wrap"><table class="data-table qtype-table"><thead><tr><th>Тип вопроса</th>'
                f'<th class="num">Назван</th><th class="num">Рекомендован</th></tr></thead><tbody>{"".join(trs)}</tbody></table></div>')

    plain = [q for q in sorted(rows) if q not in BRANDED_QTYPES]
    branded = [q for q in sorted(rows) if q in BRANDED_QTYPES]
    return ('<div class="sub-block" id="question-types"><div class="sub-label">По типам вопросов Фёдора</div>'
            + (table(plain) if plain else "")
            + ('<div class="branded-apart"><div class="sub-label">Брендовые типы: вопрос сам называет оффер, поэтому они '
               'не входят в заголовок и не сравниваются с небрендовыми</div>' + table(branded) + "</div>" if branded else "")
            + f'<p class="cell-sub">Источник: {_esc(src)}.</p></div>')


def _funnel_by_set(full: dict[str, Any]) -> list[tuple[str, dict[str, int]]]:
    out: dict[tuple[str, str], dict[str, int]] = {}
    for a in _as_list(full.get("answers")):
        if not isinstance(a, dict):
            continue
        key = (str(a.get("engine") or "?"), str(a.get("set") or "base"))
        st = str(a.get("status") or ("collection_error" if a.get("ok") is False else "answered"))
        d = out.setdefault(key, {"planned": 0, "received": 0, "no_ai_block": 0, "collection_error": 0,
                                 "links_not_extracted": 0, "not_finished": 0})
        d["planned"] += 1
        if st in ("answered", "links_not_extracted"):
            d["received"] += 1
        if st in d and st != "answered":
            d[st] += 1
    return [(f"{e} · {s}", d) for (e, s), d in sorted(out.items())]


def _who_confirmed(full: dict[str, Any]) -> str:
    """FIX1 (EXPERT_GEO_R2 B8): who confirmed the alternatives, as the records say it. In a person-mode record:
    the person's name; otherwise the recording agent and mode, that a model checked each alternative, and that a
    person's confirmation is still open."""
    conf = _as_dict(full.get("confirmation")) or _as_dict(_as_dict(full.get("approval")).get("confirmation"))
    by, mode = _fmt_text(conf.get("confirmed_by")), conf.get("mode")
    if not conf:
        return "кто подтвердил, не записано"
    if mode == "person":
        return f"их подтвердил человек на шаге 1: {by}"
    alts = _alternatives_list(full)
    model = any(a.get("verified_by") == "model" for a in alts if a.get("status") == "confirmed")
    return (f"на шаге 1 их записал {by} в режиме «{_mode_words(mode)}»"
            + ("; каждую альтернативу по странице проверила модель" if model else "")
            + "; подтверждение человеком ещё не получено")


def _render_gate_summary(full: dict[str, Any]) -> str:
    """'Как измерено' opens with who confirmed what, in which mode; details in #sec-gates."""
    conf = _as_dict(full.get("confirmation")) or _as_dict(_as_dict(full.get("approval")).get("confirmation"))
    pv = _as_dict(full.get("plan_version"))
    appr = [a for a in (_as_list(full.get("approval")) or ([full["approval"]] if isinstance(full.get("approval"), dict) else []))
            if isinstance(a, dict) and a.get("approved_by")]
    alts = _alternatives_list(full)
    if not (conf or pv or appr or alts):
        return ('<p class="item-meta gate-summary">Шаги человека: план этого замера не проходил шаг подтверждения '
                "(замер сделан до введения шагов).</p>")
    n_conf = sum(1 for a in alts if a.get("status") == "confirmed")
    n_rej = sum(1 for a in alts if a.get("status") == "rejected")
    parts = []
    if conf:
        parts.append(f"Рынок, оффер, фразы и альтернативы подтвердил {_fmt_text(conf.get('confirmed_by'))}: "
                     f"{_mode_words(conf.get('mode'))}"
                     + ("" if conf.get("mode") == "person" else
                        " (ведущий агент, не человек; подтверждение человеком ещё не получено)"))
    if alts:
        parts.append(f"альтернатив подтверждено {n_conf}, отклонено {n_rej}")
    if pv:
        parts.append(f"план версии {_fmt_int(pv.get('version'))}, отпечаток {str(pv.get('content_hash') or '')[:12] or MISSING}")
    for a in appr[:1]:
        parts.append(f"запуск одобрил {_fmt_text(a.get('approved_by'))}: {_mode_words(a.get('mode'))}")
    return (f'<p class="item-body gate-summary">{_esc("; ".join(parts))}. '
            '<a href="#sec-gates">Шаги человека, альтернативы и план подробно</a>.</p>')


# --------------------------------------------------------------------------- P3 (13.12): lead, "why not enough data",
# the review queue as the person's gate, the phrase exactly as it stands in the answer.

def _eng(e: Any) -> str:
    return VER_ENGINE.get(str(e)) or {"xai": "Grok", "grok": "Grok", "openai": "ChatGPT (API)"}.get(str(e), str(e))


def _hv2_metric(report: dict[str, Any], full: dict[str, Any], engine: str, key: str) -> dict[str, Any]:
    """One headline_v2 number with its answer ids (taken from metrics when the short form has none)."""
    hv, _ = _headline_v2(report, full)
    m = dict(_as_dict(_as_dict(_as_dict(hv.get("by_engine")).get(engine)).get(key)))
    if m and not m.get("den_ids"):
        metrics = _as_dict(full.get("metrics"))
        if key == "mention":
            ref = _as_dict(_as_dict(_as_dict(_as_dict(metrics.get("headline")).get("by_engine")).get(engine)).get("mention_rate"))
        else:
            ref = _as_dict(_as_dict(_as_dict(_as_dict(metrics.get("roles")).get("by_engine")).get(engine)).get(
                "recommendation_rate" if key == "recommendation" else "first_place_rate_judged"))
        # take the ids only when they describe the same number
        if ref.get("den_ids") and len(_extract_id_list(ref.get("den_ids"))) == m.get("n"):
            m["den_ids"], m["num_ids"] = ref.get("den_ids"), ref.get("num_ids") or []
    return m


def _lookalike_name(full: dict[str, Any], hv: dict[str, Any]) -> str:
    looks = [str(x) for x in _as_list(_as_dict(full.get("offer")).get("lookalikes")) if x]
    if looks:
        return looks[0]
    for s in _as_list(hv.get("sentences")):
        mm = re.match(r"Слияние с (.+?):", str(s))
        if mm:
            return mm.group(1)
    return ""


def _lead_numbers(report: dict[str, Any], full: dict[str, Any]) -> dict[str, Any]:
    """The numbers the first sentence is built from; all read from headline_v2, nothing hard-coded."""
    hv, _ = _headline_v2(report, full)
    be_all = _as_dict(hv.get("by_engine"))
    # FIX1: the opening sentence stays the sentence of the measurement itself; an engine added later as a new
    # wave (plan.added_engines) gets its own sentence (see _added_wave_sentences) and does not change this one.
    added = _added_waves(full)
    be = {e: d for e, d in be_all.items() if e not in added} or be_all
    k = n = rk = rn = 0
    have = False
    for e, d in be.items():
        m, r = _as_dict(_as_dict(d).get("mention")), _as_dict(_as_dict(d).get("recommendation"))
        if isinstance(m.get("k"), int) and isinstance(m.get("n"), int):
            k, n, have = k + m["k"], n + m["n"], True
        if isinstance(r.get("k"), int) and isinstance(r.get("n"), int):
            rk, rn = rk + r["k"], rn + r["n"]
    fusion = None
    for e, f in _as_dict(hv.get("identity_fusion")).items():
        f = _as_dict(f)
        if e not in be:
            continue
        if isinstance(f.get("k"), int) and f.get("k", 0) > 0 and isinstance(f.get("n"), int):
            if fusion is None or f["k"] > fusion["k"]:
                fusion = {"engine": e, **f}
    return {"k": k, "n": n, "rk": rk, "rn": rn, "have": have, "fusion": fusion,
            "lookalike": _lookalike_name(full, hv), "by_engine": be,
            "added": {e: (be_all.get(e), w, _as_dict(_as_dict(hv.get("identity_fusion")).get(e)))
                      for e, w in added.items() if e in be_all}}


def _added_waves(full: dict[str, Any]) -> dict[str, Any]:
    """engine -> its add-engine wave record (plan.added_engines), last record per engine."""
    out = {}
    for w in _as_list(_as_dict(full.get("plan")).get("added_engines")):
        if isinstance(w, dict) and w.get("engine"):
            out[str(w["engine"])] = w
    return out


def _added_wave_sentences(L: dict[str, Any], name: str) -> list[str]:
    out = []
    for e, (d, w, fu) in sorted(L.get("added", {}).items()):
        m, r = _as_dict(_as_dict(d).get("mention")), _as_dict(_as_dict(d).get("recommendation"))
        if not isinstance(m.get("k"), int):
            continue
        day = str(_as_dict(w).get("added_at") or "")[:10]
        s = (f"Добавленная волна {_eng(e)}" + (f" ({day})" if day else "")
             + f": «{name}» назван в {m['k']} из {m.get('n')} ответов на те же вопросы")
        s += (f", рекомендован в {r['k']} из {r.get('n')}" if isinstance(r.get("k"), int)
              else "; роль (рекомендует или только называет) ещё не размечена")
        if isinstance(fu.get("k"), int) and fu.get("n") and L.get("lookalike"):
            s += f"; смешивает с {L['lookalike']} в {fu['k']} из {fu['n']} ответов, где «{name}» назван"
        out.append(s + ". В фразы выше эта волна не входит.")
    return out


def _one_in(k: int, n: int) -> str:
    if k <= 0 or n <= 0:
        return f"ни в одном из {n} ответов"
    ratio = n / k
    words = {2: "двух", 3: "трёх", 4: "четырёх", 5: "пяти", 6: "шести", 7: "семи", 8: "восьми", 9: "девяти", 10: "десяти"}
    r = round(ratio)
    if 2 <= r <= 10 and abs(ratio - r) / r < 0.15:
        return f"примерно в одном ответе из {words[r]} ({k} из {n})"
    return f"в {k} из {n} ответов"


def _all_headline_insufficient(full: dict[str, Any]) -> bool:
    v = _as_dict(_as_dict(full.get("metrics")).get("verifiable"))
    hl = _as_dict(v.get("headline"))
    texts = [str(_as_dict(_as_dict(h).get(k)).get("verdict_text") or "") for h in hl.values() for k in ("named", "recommended")]
    return bool(texts) and all("недостаточно данных" in t for t in texts)


def _render_lead(report: dict[str, Any], full: dict[str, Any]) -> str:
    """The first sentence and the one number (EXPERT_JUDGE section 3), built from the report's own numbers."""
    L = _lead_numbers(report, full)
    if not L["have"] or not L["n"]:
        return ""
    name = str(_as_dict(full.get("offer")).get("name") or _as_dict(report.get("offer")).get("name") or "оффер")
    market = _format_market(_as_dict(full.get("offer")), _as_dict(report.get("offer")))
    market = "" if market == MISSING else market
    times = "раза" if (L["n"] % 10 in (2, 3, 4) and L["n"] % 100 not in (12, 13, 14)) else "раз"
    per_eng = ", ".join(f"{_eng(e)} {_as_dict(_as_dict(d).get('mention')).get('k')} из {_as_dict(_as_dict(d).get('mention')).get('n')}"
                        for e, d in sorted(L["by_engine"].items()) if _as_dict(_as_dict(d).get("mention")))
    first = (f"Мы {L['n']} {times} задали ИИ вопросы покупателя без названия «{name}»"
             + (f" (рынок: {market})" if market else "") + f". «{name}» назвали {_one_in(L['k'], L['n'])}"
             + (f"; по движкам: {per_eng}" if len(L["by_engine"]) > 1 and per_eng else ""))
    fus = L["fusion"]
    if fus and L["lookalike"]:
        first += (f", а {_eng(fus['engine'])} в {fus['k']} из {fus['n']} ответов, где «{name}» назван, смешивает его "
                  f"с другой организацией, {L['lookalike']}.")
        big = f"{fus['k']} из {fus['n']}"
        ci = _fmt_ci(fus.get("ci95"), "rate")
        big_sub = (f"ответов {_eng(fus['engine'])}, где «{name}» назван, смешивают его с {L['lookalike']}"
                   + (f"; 95% интервал {ci}" if ci != MISSING else ""))
    else:
        first += "."
        big = f"{L['k']} из {L['n']}"
        big_sub = f"ответов на вопросы без бренда называют «{name}» (все движки вместе; по движкам ниже)"
    rec_parts = []
    for e, d in sorted(L["by_engine"].items()):
        r = _as_dict(_as_dict(d).get("recommendation"))
        if isinstance(r.get("k"), int):
            rec_parts.append(f"{_eng(e)} {r['k']} из {r.get('n')}")
    second = (f"Назван ещё не значит рекомендован: рекомендуют «{name}» в {L['rk']} из {L['rn']} ответов"
              + (f" ({', '.join(rec_parts)})" if rec_parts else "") + ". Роль берётся из проверенных фраз ответа, не из факта упоминания.")
    insufficient = ""
    if _all_headline_insufficient(full):
        insufficient = ('<p class="lead-warn"><strong>Вывод делать рано.</strong> Ответов пока мало, интервалы шире порога отчёта. '
                        '<a href="#why-not-enough">Почему и сколько ответов нужно</a>.</p>')
    waves = "".join(f'<p class="lead-second lead-wave">{_esc(x)}</p>' for x in _added_wave_sentences(L, name))
    return ('<div class="lead-pitch" id="lead">'
            f'<p class="lead-sentence">{_esc(first)}</p>'
            f'<div class="lead-number"><span class="lead-big">{_esc(big)}</span><span class="lead-big-sub">{_esc(big_sub)}</span></div>'
            f'<p class="lead-second">{_esc(second)}</p>' + waves + insufficient
            + '<p class="cell-sub">Каждое число ниже открывается до вопроса, ответа и дословной фразы: нажмите на «k из n».</p>'
            "</div>")


def _render_also_named(report: dict[str, Any], full: dict[str, Any]) -> str:
    """Confirmed alternatives named instead of the offer, and apart from them what else the answers name
    (headline_v2.competitor_instead.also_named_unconfirmed): not competitors, never ranked with them."""
    ci = _as_dict(_as_dict(report.get("headline_v2")).get("competitor_instead")) or _as_dict(
        _as_dict(full.get("metrics")).get("competitor_instead"))
    also = [a for a in _as_list(ci.get("also_named_unconfirmed")) if isinstance(a, dict) and a.get("name")]
    if not also:
        return ""
    name = str(_as_dict(full.get("offer")).get("name") or "оффер")
    ov = _as_dict(ci.get("overall"))
    mci = _as_dict(_as_dict(full.get("metrics")).get("competitor_instead"))
    conf = [str(c.get("name")) for c in _as_list(mci.get("by_competitor"))
            if isinstance(c, dict) and c.get("type") == "confirmed_alternative" and c.get("name")]
    conf_html = ""
    if ov.get("k") is not None and (conf or ci.get("basis") == "confirmed_alternatives"):
        cci = _fmt_ci(ov.get("ci95"), "rate")
        conf_html = (f'<p class="item-body"><strong>Подтверждённые альтернативы</strong> ({_esc(_who_confirmed(full))}) названы '
                     f'вместо «{_esc(name)}» в {_esc(_kn_text(ov))} ответов'
                     + (f", 95% интервал {_esc(cci)}" if cci != MISSING else "")
                     + (f": {_esc(', '.join(conf))}" if conf else "") + ".</p>")
    label = str(ci.get("also_named_label") or "также названы, не подтверждены как альтернативы")
    lis = "".join(f'<li>{_esc(a.get("name"))}: {_esc(a.get("k"))} из {_esc(a.get("n"))}</li>' for a in also)
    return ('<div class="sub-block also-named" id="also-named"><div class="sub-label">Кого называют вместо вас</div>'
            + conf_html
            + f'<div class="also-unconfirmed"><p class="item-body"><strong>{_esc(label[:1].upper() + label[1:])}</strong> '
            f'(в ответах без «{_esc(name)}»). Это не конкуренты: здесь всё, что парсер выделил как название, включая места '
            '(районы, вокзалы), учреждения и общие слова; человек их не проверял, и в доли «конкурент вместо вас» они не входят.</p>'
            f'<ul class="compact-list also-list">{lis}</ul></div></div>')


# ---- 1. "not enough data" explains itself

_RULE_DEFAULT = {"min_prompts": 4, "min_answers": 8, "max_halfwidth": 0.2, "relative": 0.5, "min_halfwidth": 0.05}


def _threshold(m: dict[str, Any], rule: dict[str, Any]) -> float | None:
    mm = re.search(r"порог ±\s*([\d.,]+)", str(m.get("verdict_reason") or ""))
    if mm:
        try:
            return float(mm.group(1).replace(",", "."))
        except ValueError:
            pass
    p = _metric_val(m)
    if p is None:
        return None
    r = {**_RULE_DEFAULT, **{k: v for k, v in rule.items() if isinstance(v, (int, float))}}
    return min(r["max_halfwidth"], max(r["min_halfwidth"], r["relative"] * p))


def _cells_for(m: dict[str, Any], amap: dict[str, dict[str, Any]], engine: str) -> list[dict[str, Any]]:
    num = set(_extract_id_list(m.get("num_ids")))
    by_p: dict[str, list[int]] = {}
    for aid in _extract_id_list(m.get("den_ids")):
        a = amap.get(aid)
        if a is None:
            return []
        by_p.setdefault(str(a.get("prompt_id")), []).append(1 if aid in num else 0)
    return [{"prompt_id": p, "engine": engine, "outcomes": o} for p, o in sorted(by_p.items())]


def _sizing(cells: list[dict[str, Any]], thr: float, rule: dict[str, Any]) -> dict[str, Any]:
    """How many questions (and answers) the report's own interval method needs for a half-width <= thr, if new
    questions vary as these did; and what the run planner (sampling.plan_main_run) says. Read-only use."""
    out: dict[str, Any] = {}
    try:
        from . import sampling, stats  # noqa: PLC0415 - optional: the page renders without them
    except Exception:  # pragma: no cover
        return out
    P = len(cells)
    if not P:
        return out
    reps = max(1, round(sum(len(c["outcomes"]) for c in cells) / P))
    r = {**_RULE_DEFAULT, **{k: v for k, v in rule.items() if isinstance(v, (int, float))}}
    try:
        for Q in range(max(P, int(r["min_prompts"])), 2001):
            cs = [dict(cells[i % P], prompt_id=f"q{i}") for i in range(Q)]
            lo, hi, _ = stats.prompt_interval(cs, method="wilson_t_prompts")
            n_ans = sum(len(c["outcomes"]) for c in cs)
            if lo is not None and (hi - lo) / 2 <= thr and n_ans >= r["min_answers"]:
                out["interval"] = {"prompts": Q, "answers": n_ans, "halfwidth": (hi - lo) / 2}
                break
    except Exception:
        pass
    try:
        pm = sampling.plan_main_run(cells, 1, sum(len(c["outcomes"]) for c in cells), target_halfwidth=thr, reps_options=(reps,))
        ft = _as_dict(pm.get("calls_for_target"))
        if ft:
            out["planner"] = {"prompts": ft.get("prompts"), "answers": ft.get("calls"), "reps": ft.get("reps")}
    except Exception:
        pass
    out["reps"] = reps
    return out


def _pp1(x: float | None) -> str:
    return MISSING if x is None else "±" + f"{x * 100:.1f}".replace(".", ",") + " п.п."


def _plural(n: Any, one: str, few: str, many: str) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return many
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def _render_why_not_enough(report: dict[str, Any], full: dict[str, Any]) -> str:
    """Every headline number whose verdict is 'not enough data' or 'wide': why in numbers, and what is needed."""
    metrics = _as_dict(full.get("metrics"))
    v = _as_dict(metrics.get("verifiable"))
    rule = _as_dict(_as_dict(_as_dict(report.get("headline")).get("verdict_rule")) or _as_dict(metrics.get("verdict_rule")))
    amap = {str(a.get("answer_id")): a for a in _as_list(full.get("answers")) if isinstance(a, dict)}
    rows: list[dict[str, Any]] = []
    if _as_dict(v.get("headline")):
        for e, h in sorted(_as_dict(v.get("headline")).items()):
            for key, word in (("named", "назван"), ("recommended", "рекомендован")):
                m = _as_dict(_as_dict(h).get(key))
                if m and m.get("verdict") in ("wide", "not_enough_data"):
                    rows.append({"engine": e, "word": word, "m": m, "verdict_text": m.get("verdict_text")})
    else:
        hv, _ = _headline_v2(report, full)
        for e in sorted(_as_dict(hv.get("by_engine"))):
            for key, word in (("mention", "назван"), ("recommendation", "рекомендован")):
                m = _hv2_metric(report, full, e, key)
                if m and m.get("verdict") in ("wide", "not_enough_data"):
                    rows.append({"engine": e, "word": word, "m": m,
                                 "verdict_text": VERDICT_LABELS.get(str(m.get("verdict")), (m.get("verdict"), ""))[0]})
    if not rows:
        return ""
    any_nem = any("недостаточно" in str(r["verdict_text"]) or r["m"].get("verdict") == "not_enough_data" for r in rows)
    trs = []
    for r in rows:
        m = r["m"]
        ci = m.get("ci95") or [None, None]
        hw = ((ci[1] - ci[0]) / 2) if len(ci) == 2 and None not in ci else None
        thr = _threshold(m, rule)
        n_prompts = m.get("n_prompts") or len({str(_as_dict(amap.get(a)).get("prompt_id")) for a in _extract_id_list(m.get("den_ids"))}) or None
        cells = _cells_for(m, amap, r["engine"])
        sz = _sizing(cells, thr, rule) if (cells and thr) else {}
        need = _as_dict(sz.get("interval"))
        if need:
            need_txt = (f"около {need['prompts']} {_plural(need['prompts'], 'вопроса', 'вопросов', 'вопросов')} "
                        f"по {sz['reps']} {_plural(sz['reps'], 'повтору', 'повтора', 'повторов')}, это {need['answers']} "
                        f"{_plural(need['answers'], 'ответ', 'ответа', 'ответов')} {_eng(r['engine'])} "
                        f"(сейчас {n_prompts} {_plural(n_prompts, 'вопрос', 'вопроса', 'вопросов')} и {m.get('n')} "
                        f"{_plural(m.get('n'), 'ответ', 'ответа', 'ответов')})")
        elif cells:
            need_txt = "даже 2000 вопросов не сужают интервал до порога: нужна другая постановка"
        else:
            need_txt = "состав ответов за числом не передан в отчёт: оценки нет"
        pl = _as_dict(sz.get("planner"))
        plan_txt = (f"планировщик замера: {pl.get('prompts')} {_plural(pl.get('prompts'), 'вопрос', 'вопроса', 'вопросов')}, "
                    f"{pl.get('answers')} {_plural(pl.get('answers'), 'ответ', 'ответа', 'ответов')}"
                    if pl else "")
        trs.append(
            f'<tr><th scope="row">{_esc(_eng(r["engine"]))}: {_esc(r["word"])}</th>'
            f'<td class="num">{_esc(_kn_text(m))}</td>'
            f'<td class="num">{_esc(n_prompts if n_prompts is not None else MISSING)}</td>'
            f'<td class="num">{_esc(_fmt_ci(m.get("ci95"), "rate"))}</td>'
            f'<td class="num">{_esc(_pp1(hw))} при пороге {_esc(_pp1(thr))}</td>'
            f'<td>{_esc(need_txt)}' + (f'<div class="cell-sub">{_esc(plan_txt)}</div>' if plan_txt else "") + '</td></tr>')
    title = ("Почему «недостаточно данных» и сколько ответов нужно" if any_nem
             else "Почему интервал широкий и сколько ответов нужно")
    plain = ("Ответов пока слишком мало, чтобы делать вывод: правда может лежать где угодно внутри интервала, "
             "а интервал шире, чем допускает правило отчёта. Больше разных вопросов сузят его.")
    return ('<div class="sub-block why-not-enough" id="why-not-enough">'
            f'<div class="sub-label">{_esc(title)}</div><p class="item-body">{_esc(plain)}</p>'
            '<div class="table-wrap"><table class="data-table"><thead><tr><th>Число</th><th class="num">k из n ответов</th>'
            '<th class="num">Вопросов за числом</th><th class="num">95% интервал</th><th class="num">Полуширина против порога</th>'
            '<th>Что нужно для ширины не больше порога</th></tr></thead><tbody>' + "".join(trs) + '</tbody></table></div>'
            '<p class="cell-sub">Порог: полуширина интервала не больше max(5 п.п., половины доли), но не больше 20 п.п.; '
            "меньше 4 вопросов или 8 ответов за числом значит «недостаточно данных» без расчёта. "
            "«Что нужно» посчитано тем же методом интервала, что у числа (Уилсон по вопросам), в предположении, что новые "
            "вопросы дадут такой же разброс, как эти; это оценка, а не обещание. Строка «планировщик замера» показывает "
            "расчёт планировщика (sampling.plan_main_run, нормальное приближение): у долей около нуля он оптимистичнее.</p></div>")


# ---- 3. the phrase exactly as it stands in the answer

_MD_MARKS = re.compile(r"[*_`#>~\[\]]|\(\s*\)")


def _strip_md(s: str) -> str:
    return re.sub(r"\s+", " ", _MD_MARKS.sub("", s)).strip()


def _md_flag(item: dict[str, Any]) -> bool | None:
    if isinstance(item.get("phrase_differs_markdown_only"), bool):
        return item["phrase_differs_markdown_only"]
    for k, val in item.items():
        if "markdown" in str(k).lower() and isinstance(val, bool):
            return val
    return None


def phrase_in_answer(item: dict[str, Any], raw_text: Any) -> dict[str, Any]:
    """Where a fact's phrase stands in the raw answer: {raw, span, match}. match: exact | markdown_only | differs |
    not_found. Prefers P2's phrase_raw and its Markdown flag; else slices the stored span; else searches the phrase."""
    raw = str(raw_text or "")
    phrase = str(item.get("phrase") or "")
    span = item.get("span")
    s0 = s1 = None
    if (isinstance(span, (list, tuple)) and len(span) == 2 and all(isinstance(x, int) for x in span)
            and 0 <= span[0] < span[1] <= len(raw)):
        s0, s1 = span
    praw = item.get("phrase_raw")
    if not isinstance(praw, str) or not praw:
        praw = raw[s0:s1] if s0 is not None else None
    if praw is None and phrase:
        i = raw.find(phrase)
        if i >= 0:
            s0, s1, praw = i, i + len(phrase), phrase
        elif len(phrase) <= 2000:
            # the same words with Markdown marks in between (a queue item without its span)
            core = _strip_md(phrase)
            if core:
                pat = r"[*_`]*\s*".join(re.escape(ch) if not ch.isspace() else r"\s+" for ch in core.replace(" ", " "))
                mm = re.search(pat, raw)
                if mm:
                    s0, s1, praw = mm.start(), mm.end(), mm.group(0)
    if praw is None:
        return {"raw": None, "span": None, "match": "not_found"}
    if s0 is None:
        i = raw.find(praw)
        if i >= 0:
            s0, s1 = i, i + len(praw)
    flag = _md_flag(item)
    if praw == phrase:
        match = "exact"
    elif flag is True or (flag is None and _strip_md(praw) == _strip_md(phrase)):
        match = "markdown_only"
    else:
        match = "differs"
    return {"raw": praw, "span": [s0, s1] if s0 is not None else None, "match": match}


MATCH_WORDS = {
    "exact": "фраза совпадает с ответом буква в букву",
    "markdown_only": "в ответе та же фраза с разметкой Markdown (звёздочки, решётки); слова те же",
    "differs": "фраза факта отличается от текста ответа на этом месте: проверьте глазами",
    "not_found": "фраза не найдена в тексте ответа",
}


def _answer_excerpt(raw_text: Any, span: Any, ctx: int = 220) -> str:
    raw = str(raw_text or "")
    if not (isinstance(span, list) and len(span) == 2 and span[0] is not None):
        return ""
    s0, s1 = span
    a, b = max(0, s0 - ctx), min(len(raw), s1 + ctx)
    return ('<pre class="raw-text answer-excerpt">' + ("…" if a > 0 else "") + _esc(raw[a:s0])
            + f'<mark class="fact-mark">{_esc(raw[s0:s1])}</mark>' + _esc(raw[s1:b]) + ("…" if b < len(raw) else "") + "</pre>")


def _phrase_block(item: dict[str, Any], answer: dict[str, Any]) -> str:
    pos = phrase_in_answer(item, answer.get("raw_text"))
    if pos["raw"] is None:
        return (f'<blockquote>{_esc(item.get("phrase") or "точной фразы нет")}</blockquote>'
                f'<p class="cell-sub phrase-match phrase-not_found">{_esc(MATCH_WORDS["not_found"])}</p>')
    return (f'<blockquote class="phrase-raw">{_esc(pos["raw"])}</blockquote>'
            f'<p class="cell-sub phrase-match phrase-{pos["match"]}">{_esc(MATCH_WORDS[pos["match"]])}</p>'
            + _answer_excerpt(answer.get("raw_text"), pos["span"]))


# ---- 2. the review queue as the step where a person confirms

QUEUE_REASON_WORDS = {
    "phrase_does_not_name_offer": "фраза, на которую опирается факт, не называет оффер по имени",
    "phrase_not_in_answer": "фразы нет в тексте ответа дословно",
    "phrase_missing": "у факта нет фразы из ответа",
    "offer_id_not_confirmed": "оффер не подтверждён человеком на шаге 1",
    "url_not_in_citations": "ссылка факта не входит в ссылки ответа",
    "unknown_kind": "неизвестный вид факта",
    "role_invalid": "роль записана с ошибкой",
    "place_invalid": "место записано с ошибкой",
}
KIND_WORDS = {"mention": "упоминание", "recommendation": "рекомендация", "place": "место в списке"}


def _reason_words(r: Any) -> str:
    code = str(r).split(":", 1)[0].strip()
    return QUEUE_REASON_WORDS.get(code, str(r))


def _queue_items(full: dict[str, Any]) -> tuple[list[dict[str, Any]], Any]:
    raw = full.get("review_queue")
    return [q for q in (_as_list(_as_dict(raw).get("items")) or _as_list(raw)) if isinstance(q, dict)], raw


def _render_review_gate(full: dict[str, Any]) -> str:
    items, raw = _queue_items(full)
    if not items and not isinstance(raw, (list, dict)):
        return ""
    open_items = [q for q in items if q.get("status", "open") == "open"]
    names = {"offer": str(_as_dict(full.get("offer")).get("name") or "оффер")}
    names.update({str(a.get("offer_id")): str(a.get("name") or a.get("offer_id")) for a in _alternatives_list(full)})
    amap = {str(a.get("answer_id")): a for a in _as_list(full.get("answers")) if isinstance(a, dict)}
    if not items:
        return ('<div class="sub-block review-gate" id="review-gate"><div class="sub-label">Шаг человека: спорные факты</div>'
                '<p class="item-body">Спорных фактов нет: каждая фраза за числами прошла проверку.</p></div>')
    reasons: dict[str, int] = {}
    for q in open_items:
        for r in _as_list(q.get("reasons")) or ["?"]:
            w = _reason_words(r)
            reasons[w] = reasons.get(w, 0) + 1
    by_offer: dict[str, int] = {}
    for q in open_items:
        nm = names.get(str(q.get("offer_id") or "offer"), str(q.get("offer_id") or ""))
        by_offer[nm] = by_offer.get(nm, 0) + 1
    lis = []
    for q in items:
        aid = str(q.get("answer_id") or "")
        a = _as_dict(amap.get(aid))
        st_open = q.get("status", "open") == "open"
        res = _as_dict(q.get("resolution"))
        status = ('<span class="badge badge-warn">ждёт решения человека</span>' if st_open else
                  f'<span class="badge badge-muted">решено: {"принят" if res.get("decision") == "accept" else "отклонён" if res.get("decision") == "reject" else "решено"}</span>')
        lis.append(
            '<li class="queue-item">' + status
            + f' <strong>{_esc(names.get(str(q.get("offer_id") or "offer"), q.get("offer_id")))}</strong>: '
            f'{_esc(KIND_WORDS.get(str(q.get("kind")), q.get("kind") or "факт"))}; '
            f'{_esc("; ".join(_reason_words(r) for r in _as_list(q.get("reasons"))) or MISSING)}'
            f'<div class="cell-sub">{_esc(_eng(a.get("engine")))}, вопрос {_esc(a.get("prompt_id") or "")}: '
            f'«{_esc(a.get("prompt_text") or MISSING)}» · ответ {_single_answer_button(aid, aid)}</div>'
            + _phrase_block(q, a)
            + ('<p class="queue-choice">Что может сделать человек: <b>принять</b> факт (он войдёт в доли), принять с '
               'исправленной ролью или местом, или <b>отклонить</b> (факт останется вне долей).</p>' if st_open else "")
            + "</li>")
    reason_txt = "; ".join(f"{w}: {c}" for w, c in sorted(reasons.items(), key=lambda x: -x[1]))
    offer_txt = ", ".join(f"{nm}: {c}" for nm, c in sorted(by_offer.items(), key=lambda x: -x[1]))
    return ('<div class="sub-block review-gate" id="review-gate">'
            '<div class="sub-label">Шаг человека: спорные факты ждут решения</div>'
            f'<p class="item-body"><strong>{len(open_items)}</strong> {_plural(len(open_items), "факт", "факта", "фактов")} '
            f'из ответов {_plural(len(open_items), "ждёт", "ждут", "ждут")} человека. Проверка нашла в них '
            'то, что машина не может решить сама, поэтому решает человек. Пока он не решил, эти факты не входят ни в одно '
            'число отчёта: ни в числитель, ни в знаменатель; ни один из них не посчитан как рекомендация.</p>'
            f'<p class="cell-sub">Почему: {_esc(reason_txt)}. О ком: {_esc(offer_txt)}.</p>'
            f'<details class="queue-details"><summary>Все {len(items)} {_plural(len(items), "факт", "факта", "фактов")}: ответ, вопрос, фраза как в ответе, выбор человека</summary>'
            f'<ol class="compact-list review-queue-list">{"".join(lis)}</ol></details></div>')


def render(report: dict[str, Any]) -> str:
    """Render a GEO report dictionary into a self-contained HTML page."""
    rep = public_report(_as_dict(report))  # E4 S-B2: no section sees operator details
    full = _as_dict(rep.get("full"))
    offer_full = _as_dict(full.get("offer"))
    offer_top = _as_dict(rep.get("offer"))
    offer_name = str(offer_full.get("name") or offer_top.get("name") or "GEO Lab").strip()
    page_title = f"GEO Lab — {offer_name}"

    global _UNRELIABLE, _HEADLINE_REPORT
    rel = _as_dict(_as_dict(full.get("metrics")).get("reliability"))
    _UNRELIABLE = {str(k): v for k, v in _as_dict(rel.get("by_metric")).items()
                   if isinstance(v, dict) and v.get("flag") == "unreliable"}
    _HEADLINE_REPORT = rep

    # D5: results first (EXPERT_GEO finding 9), then diagnosis, gaps and recommendations, then the method,
    # the caveats, the raw answers, and "how this differs" last.
    order = [
        ("#sec-header", "Обзор", lambda: _render_header(rep, full)),
        ("#sec-headline", "Главное", lambda: _render_headline(full)),
        ("#sec-slot", "Один вопрос", lambda: _render_slot_machine(full)),
        ("#sec-identity", "Идентичность", lambda: _render_identity(rep, full)),
        ("#sec-own-page", "Ваш сайт", lambda: _render_own_page(full)),
        ("#sec-dont", "Не тратить время", lambda: _render_dont_first(full)),
        ("#sec-recommendations", "Рекомендации", lambda: _render_recommendations(full)),
        ("#sec-rows", "Строки отчёта", lambda: _render_rows(full)),
        ("#sec-competitor-instead", "Конкурент вместо вас", lambda: _render_competitor_instead(full)),
        ("#sec-competitors", "Конкуренты", lambda: _render_competitors(rep, full)),
        ("#sec-scores", "Все движки вместе", lambda: _render_scores(rep, full)),
        ("#sec-engines", "Движки", lambda: _render_engines(full)),
        ("#sec-intents", "Интенты", lambda: _render_intents(full)),
        ("#sec-languages", "Языки", lambda: _render_languages(full)),
        ("#sec-geohealth", "Диагноз", lambda: _render_geohealth(full)),
        ("#sec-comparison", "Сравнение", lambda: _render_comparison(full)),
        ("#sec-accuracy", "Факты", lambda: _render_accuracy(full)),
        ("#sec-sources", "Источники", lambda: _render_sources(full)),
        ("#sec-readiness", "Готовность", lambda: _render_readiness(full)),
        ("#sec-gaps", "Разрывы", lambda: _render_gaps(rep, full)),
        ("#sec-experiments", "Эксперименты", lambda: _render_experiments(full)),
        ("#sec-hygiene", "Как измерено", lambda: _render_hygiene(rep, full)),
        ("#sec-funnel", "Воронка", lambda: _render_funnel(full)),
        ("#sec-verifiable", "Проверяемый замер", lambda: _render_verifiable(full)),
        ("#sec-gates", "План и шаги человека", lambda: _render_gates(rep, full)),
        ("#sec-precision", "Точность", lambda: _render_precision(full)),
        ("#sec-caveats", "Оговорки", lambda: _render_caveats(rep)),
        ("#sec-answers", "Ответы", lambda: _render_answers(full)),
        ("#sec-different", "Отличия", lambda: _render_different(full)),
    ]
    nav_html = "".join(f'<a href="{href}">{_esc(lbl)}</a>' for href, lbl, _ in order)
    sections = [fn() for _, _, fn in order]

    embedded_json = _embed_json(rep)

    return (
        "<!DOCTYPE html>\n"
        '<html lang="ru">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_esc(page_title)}</title>\n"
        f"<style>{CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        '<nav class="top-nav" aria-label="Разделы отчёта">'
        '<div class="top-nav-inner">'
        '<span class="top-nav-brand">GEO Lab</span>'
        f"{nav_html}"
        "</div>"
        "</nav>\n"
        '<main class="container">\n'
        + "\n".join(sections)
        + "\n</main>\n"
        '<div id="trace-backdrop" class="drawer-backdrop" hidden></div>\n'
        '<aside id="trace-drawer" class="drawer" hidden aria-hidden="true" role="dialog" aria-label="Ответы за метрикой">\n'
        '<div class="drawer-head">\n'
        "<div>"
        '<h2 id="trace-title" class="drawer-title">Ответы за метрикой</h2>'
        '<div id="trace-sub" class="drawer-sub"></div>'
        "</div>\n"
        '<button type="button" id="trace-close" class="drawer-close">Закрыть</button>\n'
        "</div>\n"
        '<div id="trace-body" class="drawer-body"></div>\n'
        "</aside>\n"
        f'<script type="application/json" id="report-data">{embedded_json}</script>\n'
        f"<script>{JS}</script>\n"
        "</body>\n"
        "</html>\n"
    )


def write(report: dict[str, Any], out_path: str | Path) -> str:
    """Render report HTML and write it to out_path, returning the path string."""
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(report), encoding="utf-8")
    return str(out_path)
