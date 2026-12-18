"""Self-contained HTML dashboard renderer for a single GEO Lab report.

Standard library only (Python 3.10+). Renders deterministic, XSS-safe Russian UI
with zero external resources and full metric-to-answer traceability.
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from typing import Any

MISSING = "не измерено"
EMPTY = "нет данных"

OVERALL_METRIC_SPECS: tuple[tuple[str, str, str], ...] = (
    ("mention_rate", "Доля упоминаний", "rate"),
    ("top3_rate", "Попадание в топ-3", "rate"),
    ("avg_position", "Средняя позиция", "position"),
    ("share_of_voice", "Доля голоса (SoV)", "rate"),
    ("sentiment", "Тональность", "sentiment"),
    ("citation_rate", "Цитируемость домена", "rate"),
)

CI_METHOD_LABELS: dict[str, str] = {
    "prompt_bootstrap": "Двухступенчатый бутстрэп по промптам (prompt_bootstrap)",
    "run_bootstrap": "Бутстрэп по повторам (run_bootstrap)",
    "wilson": "Интервал Уилсона (wilson)",
    "wilson_prompts": "Интервал Уилсона по промптам (wilson_prompts)",
    "none": "Без интервала (none)",
}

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

REC_KIND_LABELS: dict[str, tuple[str, str]] = {
    "do": ("Делать (do)", "badge-pass"),
    "dont": ("Не тратить время (dont)", "badge-fail"),
    "test": ("Проверить тестом (test)", "badge-info"),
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
        return float(value)
    except (TypeError, ValueError):
        return None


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
    if kind == "rate":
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
    except (TypeError, ValueError):
        return MISSING


def _embed_json(report: dict[str, Any]) -> str:
    """Serialize report deterministically and escape sequences unsafe in <script>."""
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True)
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

    if kind == "rate":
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
    return f"{primary}{ci_line}"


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
    n_answers = (
        sample.get("answers")
        if sample.get("answers") is not None
        else (sample.get("total_calls") if sample.get("total_calls") is not None else (len(answers_list) if answers_list else plan.get("calls_made")))
    )
    reps_info = sample.get("repetitions")
    if reps_info is None and plan.get("pilot_reps") is not None:
        max_r = plan.get("max_reps")
        reps_info = f"{plan.get('pilot_reps')}–{max_r}" if max_r is not None else str(plan.get("pilot_reps"))

    sample_parts: list[str] = []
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
    if caveats:
        caveat_items = "".join(f"<li>{_esc(c)}</li>" for c in caveats)
        caveats_html = (
            '<div class="callout-caveats" role="note">'
            '<div class="callout-title">Ограничения и оговорки замера</div>'
            f"<ul>{caveat_items}</ul>"
            "</div>"
        )
    else:
        caveats_html = (
            '<div class="callout-caveats" role="note">'
            '<div class="callout-title">Ограничения и оговорки замера</div>'
            f'<p class="muted">{EMPTY}</p>'
            "</div>"
        )

    pos_html = (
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
        '<dl class="meta-grid">'
        f'<div><dt>Рынок</dt><dd>{_esc(market)}</dd></div>'
        f'<div><dt>Язык</dt><dd>{_esc(languages)}</dd></div>'
        f'<div><dt>Категория</dt><dd>{_esc(category)}</dd></div>'
        f'<div><dt>Дата замера</dt><dd><code>{_esc(measured_at)}</code></dd></div>'
        f'<div><dt>Движки</dt><dd>{_esc(engines_str)}</dd></div>'
        f'<div><dt>Выборка</dt><dd>{_esc(sample_summary)}</dd></div>'
        "</dl>"
        f"{caveats_html}"
        "</section>"
    )


def _render_geohealth(full: dict[str, Any]) -> str:
    gh = _as_dict(full.get("geohealth"))
    score = gh.get("score")
    ci95 = gh.get("ci95")
    version = _fmt_text(gh.get("version"))
    parts = _as_list(gh.get("parts"))

    score_txt = _fmt_val(score, "score100")
    ci_txt = _fmt_ci(ci95, "score100")

    if not gh:
        body = f'<p class="empty-msg">{MISSING}</p>'
    else:
        score_bar = _render_interval_bar(score, ci95, "score100")
        score_block = (
            '<div class="gh-hero">'
            '<div class="gh-score-box">'
            f'<div class="gh-score-val{" muted" if score_txt == MISSING else ""}">{_esc(score_txt)}'
            + ('<span class="gh-score-max"> / 100</span>' if score_txt != MISSING else "")
            + "</div>"
            f'<div class="gh-score-ci">95% ДИ: <strong>{_esc(ci_txt)}</strong> · версия {_esc(version)}</div>'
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
        body = score_block + parts_html

    return (
        '<section id="sec-geohealth" class="card">'
        '<div class="sec-head">'
        "<h2>Индекс GeoHealth</h2>"
        '<span class="sec-sub">Сводный показатель 0–100 по доступным компонентам</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_scores(report: dict[str, Any], full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    overall = _as_dict(metrics.get("overall"))
    top_scores = _as_dict(report.get("scores"))
    top_ci95 = _as_dict(top_scores.get("ci95"))

    cards: list[str] = ['<div class="kpi-grid">']
    for key, label_ru, kind in OVERALL_METRIC_SPECS:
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
        method_key = str(ci_method) if ci_method else ""
        method_txt = CI_METHOD_LABELS.get(method_key, method_key) if method_key else MISSING

        val_cls = "kpi-val muted" if val_txt == MISSING else "kpi-val"
        primary = _render_trace_button(
            _esc(val_txt),
            den_ids,
            num_ids,
            label=f"{label_ru} · Всего",
            metric_key=f"overall.{key}",
            css_class=val_cls,
        )

        bar_html = _render_interval_bar(val, ci95, kind)
        counts_html = ""
        if n_val is not None:
            if k_val is not None and kind == "rate":
                counts_html = f'<span class="kpi-count">k={_esc(_fmt_int(k_val))}, n={_esc(_fmt_int(n_val))}</span>'
            else:
                counts_html = f'<span class="kpi-count">n={_esc(_fmt_int(n_val))}</span>'

        runs_html = (
            f'<div class="kpi-sub">По повторам (ci95_runs): {_esc(runs_txt)}</div>'
            if runs_txt and runs_txt != MISSING
            else ""
        )
        note_html = f'<div class="kpi-note">{_esc(note)}</div>' if note else ""

        cards.append(
            '<div class="kpi-card">'
            '<div class="kpi-head">'
            f'<span class="kpi-label">{_esc(label_ru)}</span>'
            f"{counts_html}"
            "</div>"
            f'<div class="kpi-value-row">{primary}</div>'
            f'<div class="kpi-ci">95% ДИ: <strong>{_esc(ci_txt)}</strong></div>'
            f"{bar_html}"
            f'<div class="kpi-method">Метод: {_esc(method_txt)}</div>'
            f"{runs_html}"
            f"{note_html}"
            "</div>"
        )
    cards.append("</div>")

    scope = _fmt_text(metrics.get("scope") or "non_branded")
    return (
        '<section id="sec-scores" class="card">'
        '<div class="sec-head">'
        "<h2>Ключевые метрики видимости</h2>"
        f'<span class="sec-sub">Срез: <code>{_esc(scope)}</code> · нажмите на число, чтобы открыть ответы</span>'
        "</div>"
        + "".join(cards)
        + "</section>"
    )


def _render_engines(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    by_engine = _as_dict(metrics.get("by_engine"))

    if not by_engine:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        headers = "".join(
            f'<th class="num">{_esc(label_ru)}</th>'
            for _, label_ru, _ in OVERALL_METRIC_SPECS
        )
        rows: list[str] = []
        for engine_name, eng_metrics in sorted(by_engine.items()):
            em = _as_dict(eng_metrics)
            cells = []
            for key, label_ru, kind in OVERALL_METRIC_SPECS:
                cell_html = _render_metric_cell(
                    em.get(key),
                    kind,
                    label=f"{label_ru} · {engine_name}",
                    metric_key=f"by_engine.{engine_name}.{key}",
                )
                cells.append(f'<td class="num">{cell_html}</td>')
            rows.append(
                f'<tr><th scope="row"><code>{_esc(engine_name)}</code></th>{"".join(cells)}</tr>'
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            f'<thead><tr><th>Движок</th>{headers}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody>'
            "</table></div>"
        )

    return (
        '<section id="sec-engines" class="card">'
        '<div class="sec-head">'
        "<h2>Метрики по движкам</h2>"
        '<span class="sec-sub">Оценки и 95% доверительные интервалы по каждому ИИ-движку</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_intents(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    by_intent = _as_dict(metrics.get("by_intent"))
    intents_list = _as_list(full.get("intents"))
    intent_meta: dict[str, dict[str, Any]] = {}
    for item in intents_list:
        if isinstance(item, dict) and item.get("id"):
            intent_meta[str(item["id"])] = item

    if not by_intent:
        body = f'<p class="empty-msg">{EMPTY}</p>'
    else:
        headers = "".join(
            f'<th class="num">{_esc(label_ru)}</th>'
            for _, label_ru, _ in OVERALL_METRIC_SPECS
        )
        rows: list[str] = []
        for intent_id, intent_metrics in sorted(by_intent.items()):
            im = _as_dict(intent_metrics)
            meta = intent_meta.get(str(intent_id), {})
            name = _fmt_text(meta.get("name") or intent_id)
            stage_raw = str(meta.get("journey_stage") or "").strip()
            stage_ru = STAGE_LABELS.get(stage_raw, stage_raw) if stage_raw else MISSING
            stage_badge = (
                f'<span class="badge badge-info">{_esc(stage_ru)}'
                + (f" ({_esc(stage_raw)})" if stage_raw and stage_ru != stage_raw else "")
                + "</span>"
                if stage_raw
                else f'<span class="muted">{MISSING}</span>'
            )
            cells = []
            for key, label_ru, kind in OVERALL_METRIC_SPECS:
                cell_html = _render_metric_cell(
                    im.get(key),
                    kind,
                    label=f"{label_ru} · {name}",
                    metric_key=f"by_intent.{intent_id}.{key}",
                )
                cells.append(f'<td class="num">{cell_html}</td>')
            rows.append(
                "<tr>"
                f'<th scope="row"><div class="intent-name">{_esc(name)}</div>'
                f'<div class="cell-sub"><code>{_esc(intent_id)}</code></div></th>'
                f"<td>{stage_badge}</td>"
                f'{"".join(cells)}'
                "</tr>"
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            f'<thead><tr><th>Интент</th><th>Этап пути</th>{headers}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody>'
            "</table></div>"
        )

    return (
        '<section id="sec-intents" class="card">'
        '<div class="sec-head">'
        "<h2>Метрики по интентам</h2>"
        '<span class="sec-sub">Видимость и заметность по пользовательским сценариям (JTBD)</span>'
        "</div>"
        f"{body}"
        "</section>"
    )


def _render_precision(full: dict[str, Any]) -> str:
    metrics = _as_dict(full.get("metrics"))
    precision_table = _as_list(metrics.get("precision_table"))
    variance = _as_dict(metrics.get("variance"))
    plan = _as_dict(full.get("plan"))

    parts: list[str] = []

    if precision_table:
        rows: list[str] = []
        for row in precision_table:
            if not isinstance(row, dict):
                continue
            hw = _to_float(row.get("expected_halfwidth"))
            hw_txt = f"±{hw * 100:.1f}%" if hw is not None else MISSING
            rows.append(
                "<tr>"
                f'<td class="num">{_esc(_fmt_int(row.get("prompts")))}</td>'
                f'<td class="num">{_esc(_fmt_int(row.get("reps")))}</td>'
                f'<td class="num">{_esc(_fmt_int(row.get("engines")))}</td>'
                f'<td class="num">{_esc(_fmt_int(row.get("calls")))}</td>'
                f'<td class="num"><strong>{_esc(hw_txt)}</strong></td>'
                "</tr>"
            )
        parts.append(
            "<h3>Таблица точности (прогноз полуширины 95% ДИ)</h3>"
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr>"
            '<th class="num">Промпты</th>'
            '<th class="num">Повторы</th>'
            '<th class="num">Движки</th>'
            '<th class="num">Вызовы</th>'
            '<th class="num">Ожидаемая полуширина</th>'
            "</tr></thead>"
            f'<tbody>{"".join(rows)}</tbody>'
            "</table></div>"
        )
    else:
        parts.append(f'<h3>Таблица точности</h3><p class="empty-msg">{EMPTY}</p>')

    if variance:
        bpv = _to_float(variance.get("between_prompt_var"))
        wpv = _to_float(variance.get("within_prompt_var"))
        icc = _to_float(variance.get("icc"))
        n_cells = variance.get("n_cells")
        parts.append(
            '<dl class="inline-stats">'
            f'<div><dt>Дисперсия между промптами</dt><dd>{_esc(f"{bpv:.3f}" if bpv is not None else MISSING)}</dd></div>'
            f'<div><dt>Дисперсия внутри промпта</dt><dd>{_esc(f"{wpv:.3f}" if wpv is not None else MISSING)}</dd></div>'
            f'<div><dt>ICC</dt><dd>{_esc(f"{icc:.3f}" if icc is not None else MISSING)}</dd></div>'
            f'<div><dt>Ячеек (промпт × движок)</dt><dd>{_esc(_fmt_int(n_cells))}</dd></div>'
            "</dl>"
        )

    if plan:
        stop_raw = plan.get("stop_reason")
        stop_txt = (
            STOP_REASON_LABELS.get(str(stop_raw), str(stop_raw))
            if stop_raw is not None and str(stop_raw).strip() != ""
            else MISSING
        )
        target_hw = _to_float(plan.get("target_halfwidth"))
        target_hw_txt = f"±{target_hw * 100:.1f}%" if target_hw is not None else MISSING
        cells_list = _as_list(plan.get("cells"))
        parts.append(
            "<h3>План сэмплирования и правило остановки</h3>"
            '<dl class="meta-grid">'
            f'<div><dt>Причина остановки</dt><dd><span class="badge badge-info">{_esc(stop_txt)}</span></dd></div>'
            f'<div><dt>Вызовов выполнено / бюджет</dt><dd>{_esc(_fmt_int(plan.get("calls_made")))} / {_esc(_fmt_int(plan.get("budget_calls")))}</dd></div>'
            f'<div><dt>Пилотных / макс. повторов</dt><dd>{_esc(_fmt_int(plan.get("pilot_reps")))} / {_esc(_fmt_int(plan.get("max_reps")))}</dd></div>'
            f'<div><dt>Целевая полуширина</dt><dd>{_esc(target_hw_txt)}</dd></div>'
            f'<div><dt>Всего ячеек в плане</dt><dd>{_esc(str(len(cells_list)))}</dd></div>'
            "</dl>"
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
        ctype = str(item.get("type") or "direct")
        is_offer = ctype == "offer" or (offer_name != "" and str(item.get("name") or "") == offer_name)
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
            wr_method_raw = str(win_rate.get("ci_method") or "")
            wr_method = CI_METHOD_LABELS.get(wr_method_raw, wr_method_raw) if wr_method_raw else MISSING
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
            f'<div><dt>Доля ошибок (error_rate)</dt><dd>{er_btn} <span class="muted">{_esc(er_ci)}</span></dd></div>'
            "</dl>"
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
                f'<td class="num">{_esc(count_txt)}</td>'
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
                '<article class="item-card">'
                '<div class="item-head">'
                '<div class="badges">'
                f'<span class="badge {_esc(sev_cls)}">Важность: {_esc(sev_lbl)}</span>'
                + (f'<span class="badge badge-muted">{_esc(kind_raw)}</span>' if kind_raw else "")
                + (f'<code>{_esc(gid)}</code>' if gid else "")
                + "</div>"
                f"{ans_html}"
                "</div>"
                f'<h3 class="item-title">{_esc(criterion)}</h3>'
                f'<div class="item-meta"><strong>Что сравнивается:</strong> {_esc(what_comp)}</div>'
                f'<p class="item-body">{_esc(finding)}</p>'
                f"{comp_html}"
                f"{dp_html}"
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


def _render_recommendations(full: dict[str, Any]) -> str:
    recs = [r for r in _as_list(full.get("recommendations")) if isinstance(r, dict)]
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
                    ev_items.append(
                        f"<li><strong>{link_html}</strong> — {_esc(ev_res)}</li>"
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
                f'<div><dt>Ожидаемый эффект</dt><dd>{_esc(effect)}</dd></div>'
                f'<div><dt>Повторный замер</dt><dd>{_esc(days_txt)}</dd></div>'
                "</dl>"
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
                f'<td><code>{_esc(metric_name or MISSING)}</code></td>'
                f'<td class="num">{baseline_html}</td>'
                f'<td class="num">{_esc(mde_txt)}</td>'
                f'<td class="num">{followup_html}</td>'
                f'<td><span class="badge {_esc(st_cls)}">{_esc(st_lbl)}</span></td>'
                f'<td class="{verdict_cls}">{_esc(verdict_txt)}</td>'
                "</tr>"
            )
        body = (
            '<div class="table-wrap"><table class="data-table">'
            "<thead><tr>"
            "<th>Гипотеза</th>"
            "<th>Изменение</th>"
            "<th>Метрика</th>"
            '<th class="num">Базовый замер</th>'
            '<th class="num">MDE</th>'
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
        f"{body}"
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
            f'<pre class="raw-text">{_esc(raw_text)}</pre>'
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

        card.appendChild(makeEl("pre", "raw-text", ans.raw_text || ""));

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


def render(report: dict[str, Any]) -> str:
    """Render a GEO report dictionary into a self-contained HTML page."""
    rep = _as_dict(report)
    full = _as_dict(rep.get("full"))
    offer_full = _as_dict(full.get("offer"))
    offer_top = _as_dict(rep.get("offer"))
    offer_name = str(offer_full.get("name") or offer_top.get("name") or "GEO Lab").strip()
    page_title = f"GEO Lab — {offer_name}"

    nav_links = [
        ("#sec-header", "Обзор"),
        ("#sec-geohealth", "GeoHealth"),
        ("#sec-scores", "Метрики"),
        ("#sec-engines", "Движки"),
        ("#sec-intents", "Интенты"),
        ("#sec-precision", "Точность"),
        ("#sec-competitors", "Конкуренты"),
        ("#sec-comparison", "Сравнение"),
        ("#sec-accuracy", "Факты"),
        ("#sec-sources", "Источники"),
        ("#sec-readiness", "Готовность"),
        ("#sec-gaps", "Разрывы"),
        ("#sec-recommendations", "Рекомендации"),
        ("#sec-experiments", "Эксперименты"),
        ("#sec-answers", "Ответы"),
    ]
    nav_html = "".join(f'<a href="{href}">{_esc(lbl)}</a>' for href, lbl in nav_links)

    sections = [
        _render_header(rep, full),
        _render_geohealth(full),
        _render_scores(rep, full),
        _render_engines(full),
        _render_intents(full),
        _render_precision(full),
        _render_competitors(rep, full),
        _render_comparison(full),
        _render_accuracy(full),
        _render_sources(full),
        _render_readiness(full),
        _render_gaps(rep, full),
        _render_recommendations(full),
        _render_experiments(full),
        _render_answers(full),
    ]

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
