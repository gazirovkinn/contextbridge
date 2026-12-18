"""Review page (gate 1, review.html) and plan page (gate 2, plan.html), plus the same content as plain text.

Self-contained HTML, no scripts, every value escaped (texts from pages and models are material).
"""
from __future__ import annotations

import html
import json

from .gates import MODE_LABEL, question_type, is_branded

CSS = ("body{font:15px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;"
       "color:#1d1d1f}h1{font-size:22px}h2{font-size:17px;margin-top:28px;border-bottom:1px solid #ddd;padding-bottom:4px}"
       "table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border:1px solid #ddd;padding:5px 7px;"
       "vertical-align:top;text-align:left}th{background:#f5f5f7}.st{font-weight:600}.proposed{color:#b25000}"
       ".confirmed{color:#0a7d32}.rejected{color:#a0a0a0;text-decoration:line-through}.muted{color:#666;font-size:13px}"
       ".box{background:#f5f5f7;padding:8px 12px;border-radius:6px}code{font-size:13px}")


def e(x) -> str:
    if x is None:
        return "—"
    if isinstance(x, (dict, list)):
        x = json.dumps(x, ensure_ascii=False)
    return html.escape(str(x))


def _page(title, body) -> str:
    return (f"<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'><title>{e(title)}</title>"
            f"<style>{CSS}</style></head><body><h1>{e(title)}</h1>{body}</body></html>")


def _facts(f) -> str:
    if not f:
        return "—"
    if isinstance(f, dict):
        return "; ".join(f"{k}: {v}" for k, v in f.items() if v not in (None, "", []))
    return str(f)


# ------------------------------------------------------------------------------ review (gate 1)

def review_text(items: dict) -> str:
    o, m = items["offer"], items["market"]
    lines = [f"Проверка перед замером (шаг человека 1): {items['draft']}",
             f"РЫНОК: {m.get('label') or '—'}  (категория: {m.get('category') or '—'}; языки: {', '.join(m.get('languages') or []) or '—'})",
             f"ОФФЕР [offer]: {o.get('name')}  алиасы: {', '.join(o.get('aliases') or []) or '—'}",
             f"  запрошенный URL: {o.get('requested_url') or '—'}",
             f"  конечный URL:    {o.get('final_url') or '—'}",
             f"ФРАЗЫ СТРАНИЦЫ ({len(items['page_phrases'])}):"]
    for p in items["page_phrases"]:
        lines.append(f"  [{p.get('id') or '-'}] «{p.get('text')}»  критерий: {p.get('criterion') or '—'}  {p.get('url') or ''}")
    if items["criteria"]:
        lines.append("КРИТЕРИИ: " + "; ".join(f"{c.get('name')}={c.get('value')} ({c.get('phrase_id') or '-'})"
                                               for c in items["criteria"]))
    if items["lookalikes"]:
        lines.append("ОБЪЯВЛЕННЫЕ ДВОЙНИКИ (не альтернативы): " + ", ".join(map(str, items["lookalikes"])))
    if not items["alternatives_file"]:
        lines.append("АЛЬТЕРНАТИВЫ: alternatives.json нет (выполните geolab alternatives или подтвердите без них)")
    else:
        s = items.get("search") or {}
        lines.append(f"АЛЬТЕРНАТИВЫ ({len(items['alternatives'])}; поиск: {s.get('adapter') or '—'}):")
        for a in items["alternatives"]:
            lines.append(f"  [{a.get('offer_id')}] {a.get('name')}  статус: {a.get('status')}"
                         + (f" ({a.get('decided_by')})" if a.get("decided_by") else ""))
            lines.append(f"      URL: {a.get('url') or '—'}" + (f"  -> {a.get('final_url')}" if a.get("final_url") and a.get("final_url") != a.get("url") else ""))
            lines.append(f"      факты: {_facts(a.get('facts'))}")
            lines.append(f"      основание: «{a.get('basis') or '—'}»  {a.get('basis_url') or ''}")
            lines.append(f"      проверено: {a.get('verified_by') or '—'}; страница: {a.get('fetch_status') or '—'}")
    conf = items.get("confirmation")
    if conf:
        lines.append(f"ТЕКУЩЕЕ ПОДТВЕРЖДЕНИЕ: {conf.get('confirmed_by')} {conf.get('confirmed_at')} "
                     f"({MODE_LABEL.get(conf.get('mode'), conf.get('mode'))}); пункты {conf.get('items')}")
    ids = [a.get("offer_id") for a in items["alternatives"]]
    lines.append("")
    lines.append("Записать решение: geolab confirm <draft> --by ИМЯ --mode person --market yes --offer yes --phrases yes"
                 + (f" --accept {','.join(ids[:2])} --reject {','.join(ids[2:])}" if ids else "") + " [--note ТЕКСТ]")
    return "\n".join(lines)


def review_html(items: dict) -> str:
    o, m = items["offer"], items["market"]
    b = [f"<p class='muted'>Шаг человека 1 схемы Фёдора. Черновик: <code>{e(items['draft'])}</code>. "
         "Решение записывается командой <code>geolab confirm</code> с флагами (см. внизу).</p>",
         "<h2>Рынок</h2><div class='box'>", e(m.get("label")), f" <span class='muted'>категория: {e(m.get('category'))}; "
         f"языки: {e(', '.join(m.get('languages') or []))}</span></div>",
         "<h2>Оффер <code>offer</code></h2><table>",
         f"<tr><th>Название</th><td>{e(o.get('name'))}</td></tr>",
         f"<tr><th>Алиасы</th><td>{e(', '.join(o.get('aliases') or []))}</td></tr>",
         f"<tr><th>Запрошенный URL</th><td>{e(o.get('requested_url'))}</td></tr>",
         f"<tr><th>Конечный URL</th><td>{e(o.get('final_url'))}</td></tr>",
         f"<tr><th>Позиционирование</th><td>{e(o.get('positioning'))}</td></tr></table>",
         f"<h2>Фразы страницы ({len(items['page_phrases'])})</h2><table><tr><th>id</th><th>Фраза (дословно)</th>"
         "<th>Критерий</th><th>URL</th></tr>"]
    for p in items["page_phrases"]:
        b.append(f"<tr><td>{e(p.get('id'))}</td><td>«{e(p.get('text'))}»</td><td>{e(p.get('criterion'))}</td>"
                 f"<td>{e(p.get('url'))}</td></tr>")
    b.append("</table>")
    if items["criteria"]:
        b.append("<h2>Критерии</h2><table><tr><th>id</th><th>Критерий</th><th>Значение</th><th>Фраза</th></tr>")
        b += [f"<tr><td>{e(c.get('id'))}</td><td>{e(c.get('name'))}</td><td>{e(c.get('value'))}</td>"
              f"<td>{e(c.get('phrase_id'))}</td></tr>" for c in items["criteria"]]
        b.append("</table>")
    if items["lookalikes"]:
        b.append(f"<h2>Объявленные двойники</h2><p>{e(', '.join(map(str, items['lookalikes'])))} "
                 "<span class='muted'>(не альтернативы: в доли конкурентов не входят)</span></p>")
    b.append(f"<h2>Альтернативы ({len(items['alternatives'])})</h2>")
    if not items["alternatives_file"]:
        b.append("<p>alternatives.json нет: выполните <code>geolab alternatives</code>.</p>")
    else:
        s = items.get("search") or {}
        b.append(f"<p class='muted'>поиск: {e(s.get('adapter'))}; запросы: {e(s.get('queries'))}</p>")
        b.append("<table><tr><th>id</th><th>Название и точный URL</th><th>Факты</th><th>Основание (фраза страницы)</th>"
                 "<th>Статус</th></tr>")
        for a in items["alternatives"]:
            st = a.get("status") or "proposed"
            b.append(f"<tr><td>{e(a.get('offer_id'))}</td><td><b>{e(a.get('name'))}</b><br>{e(a.get('url'))}"
                     + (f"<br><span class='muted'>→ {e(a.get('final_url'))}</span>" if a.get("final_url") and a.get("final_url") != a.get("url") else "")
                     + f"</td><td>{e(_facts(a.get('facts')))}</td><td>«{e(a.get('basis'))}»<br>"
                     f"<span class='muted'>{e(a.get('basis_url'))}; проверено: {e(a.get('verified_by'))}; "
                     f"страница: {e(a.get('fetch_status'))}</span></td>"
                     f"<td class='st {e(st)}'>{e(st)}"
                     + (f"<br><span class='muted'>{e(a.get('decided_by'))} {e(a.get('decided_at'))}</span>" if a.get("decided_by") else "")
                     + "</td></tr>")
        b.append("</table>")
    conf = items.get("confirmation")
    if conf:
        b.append(f"<h2>Записанное подтверждение</h2><p>{e(conf.get('confirmed_by'))}, {e(conf.get('confirmed_at'))}, "
                 f"{e(MODE_LABEL.get(conf.get('mode'), conf.get('mode')))}; пункты: {e(conf.get('items'))}; "
                 f"hash альтернатив: <code>{e(str(conf.get('alternatives_hash'))[:16])}</code></p>")
    ids = [a.get("offer_id") for a in items["alternatives"]]
    b.append("<h2>Как записать решение</h2><pre class='box'>geolab confirm &lt;draft&gt; --by ИМЯ --mode person "
             "--market yes --offer yes --phrases yes" + (f" --accept {e(','.join(ids))}" if ids else "")
             + " [--reject ...] [--note ТЕКСТ]</pre><p class='muted'>Каждая альтернатива должна стать confirmed или "
             "rejected. Любое изменение alternatives.json после подтверждения делает его недействительным.</p>")
    return _page("Проверка офферов перед замером", "".join(b))


# ------------------------------------------------------------------------------ plan (gate 2)

def plan_text(pv: dict, prompts_by_id: dict) -> str:
    x = pv["expected"]
    st = pv["stability"]
    lines = [f"План замера {pv['plan_id']} (версия {pv['version']}, пресет {pv['preset']}, hash {pv['content_hash'][:12]})",
             f"Движки: {', '.join(pv['engines'])}; базовых повторов на вопрос: {pv['base_reps']}; "
             f"набор на устойчивость: {len(st['prompt_ids'])} вопросов × {st['extra_reps']} доп. повтора"]
    for qt, ids in pv.get("question_types", {}).items():
        br = " (брендовый тип: вне небрендового заголовка)" if qt in ("comparison", "single_choice") else ""
        lines.append(f"ТИП {qt}{br}: {len(ids)} вопросов")
        for pid in ids:
            p = prompts_by_id.get(pid) or {}
            mark = " [устойчивость]" if pid in st["prompt_ids"] else ""
            lines.append(f"  {pid}{mark}: {p.get('text')}")
    per_engine = len(pv["prompt_ids"]) * pv["base_reps"] + len(st["prompt_ids"]) * st["extra_reps"]
    lines.append(f"ПРОГОНЫ: на движок {per_engine} (базовые {len(pv['prompt_ids']) * pv['base_reps']}, "
                 f"устойчивость {len(st['prompt_ids']) * st['extra_reps']}); всего вызовов {x['calls_total']} "
                 f"(базовые {x['calls_base']}, устойчивость {x['calls_stability']}); время около {x['seconds'] // 60} мин")
    lines.append(f"СТОИМОСТЬ: {x['cost_note']}")
    lines.append(f"ТОЧНОСТЬ: {x.get('halfwidth_note')}")
    if pv.get("dropped_for_budget"):
        lines.append(f"НЕ ВОШЛИ ПО БЮДЖЕТУ {pv.get('budget_calls')}: {', '.join(pv['dropped_for_budget'])}")
    if pv.get("fedor_full_target"):
        lines.append("FEDOR_FULL: " + pv["fedor_full_target"]["note"])
    lines.append("ПРОВЕРКИ: " + " | ".join(pv["checks"]))
    lines.append("ПОДДЕРЖИТ: " + " | ".join(pv["supports"]))
    lines.append("НЕ ПОДДЕРЖИТ: " + " | ".join(pv["does_not_support"]))
    lines.append("")
    lines.append("Одобрить запуск: geolab approve <draft> --by ИМЯ --mode person")
    return "\n".join(lines)


def plan_html(pv: dict, prompts_by_id: dict) -> str:
    x, st = pv["expected"], pv["stability"]
    b = [f"<p class='muted'>Шаг человека 2 схемы Фёдора («Запустить»). Версия плана {e(pv['version'])}, "
         f"hash <code>{e(pv['content_hash'][:16])}</code>, пресет {e(pv['preset'])}, создана {e(pv.get('created_at'))}. "
         "Любое изменение текстов, движков, повторов или набора на устойчивость даёт новую версию, "
         "и её нужно одобрить заново.</p>",
         "<h2>Числа</h2><table>",
         f"<tr><th>Движки</th><td>{e(', '.join(pv['engines']))}</td></tr>",
         f"<tr><th>Вопросов</th><td>{len(pv['prompt_ids'])} (небрендовых "
         f"{len(pv['prompt_ids']) - len(pv.get('branded_prompt_ids') or [])})</td></tr>",
         f"<tr><th>Базовые повторы</th><td>{e(pv['base_reps'])} на вопрос и движок: {e(x['calls_base'])} вызовов</td></tr>",
         f"<tr><th>Набор на устойчивость</th><td>{len(st['prompt_ids'])} вопросов × {e(st['extra_reps'])} доп. повтора: "
         f"{e(x['calls_stability'])} вызовов</td></tr>",
         f"<tr><th>Всего</th><td><b>{e(x['calls_total'])}</b> вызовов, около {e(x['seconds'] // 60)} мин</td></tr>",
         f"<tr><th>Стоимость</th><td>{e(x['cost_note'])}</td></tr>",
         f"<tr><th>Ожидаемая точность</th><td>{e(x.get('halfwidth_note'))}</td></tr></table>"]
    if pv.get("fedor_full_target"):
        b.append(f"<p class='box'>{e(pv['fedor_full_target']['note'])}</p>")
    if pv.get("dropped_for_budget"):
        b.append(f"<p class='box'>Не вошли по бюджету {e(pv.get('budget_calls'))}: {e(', '.join(pv['dropped_for_budget']))}</p>")
    b.append("<h2>Тип → точные вопросы → прогоны</h2><table><tr><th>Тип</th><th>id</th><th>Вопрос (точный текст)</th>"
             + "".join(f"<th>{e(en)}</th>" for en in pv["engines"]) + "</tr>")
    for qt, ids in pv.get("question_types", {}).items():
        for i, pid in enumerate(ids):
            p = prompts_by_id.get(pid) or {}
            n = pv["base_reps"] + (st["extra_reps"] if pid in st["prompt_ids"] else 0)
            cell = f"{pv['base_reps']}" + (f" + {st['extra_reps']} устойч." if pid in st["prompt_ids"] else "")
            tcell = (f"<td rowspan='{len(ids)}'><b>{e(qt)}</b>"
                     + ("<br><span class='muted'>брендовый</span>" if qt in ("comparison", "single_choice") else "")
                     + "</td>") if i == 0 else ""
            b.append(f"<tr>{tcell}<td>{e(pid)}</td><td>{e(p.get('text'))}</td>"
                     + "".join(f"<td title='{n}'>{e(cell)}</td>" for _ in pv["engines"]) + "</tr>")
    b.append("</table>")
    b.append("<h2>Проверки</h2><ul>" + "".join(f"<li>{e(c)}</li>" for c in pv["checks"]) + "</ul>")
    b.append("<h2>Что замер поддержит</h2><ul>" + "".join(f"<li>{e(c)}</li>" for c in pv["supports"]) + "</ul>")
    b.append("<h2>Что не поддержит</h2><ul>" + "".join(f"<li>{e(c)}</li>" for c in pv["does_not_support"]) + "</ul>")
    b.append("<h2>Как одобрить</h2><pre class='box'>geolab approve &lt;draft&gt; --by ИМЯ --mode person</pre>")
    return _page(f"План замера {pv['plan_id']}", "".join(b))


def refusal_text(problems: list) -> str:
    return "geolab run отказался запускать замер:\n" + "\n".join(f"  - {p}" for p in problems)


__all__ = ["review_text", "review_html", "plan_text", "plan_html", "refusal_text", "question_type", "is_branded"]
