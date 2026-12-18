# GEO Lab: дизайн (раунд 1, собственное решение до сравнения с рынком)

Автор: lead проекта B. Дата: 12.12.2026. Этот файл задаёт контракт между модулями: билдеры пишут код строго по нему. Изменения контракта идут через lead.

## 1. Что строим

Одна ссылка на предложение (услуга, не только бренд) на входе, отчёт на выходе: насколько предложение видно в ответах ИИ, на каком месте, что о нём говорят, чем отличаются конкуренты, что устарело, что делать и как проверить эффект повторным замером.

Цепочка (слова команды: «распознать, сравнить, измерить, улучшить»; три этапа Миши: jobs, промпты в движки, сбор результатов):

```
URL -> recognise -> jobs/intents -> prompts -> plan -> engines (повторы, сырой ответ на диск)
    -> parser -> entities -> judge -> metrics (+интервалы) -> gaps -> readiness
    -> recommend (только с evidence) -> report.json -> dashboard (report.html)
                                              \-> MCP server geo-lab / Agent Card
experiments registry: baseline measurement -> change -> remeasure -> verdict
```

## 2. Принципы (они же отличие от трекеров)

1. **Число без ответа не существует.** У каждой метрики есть списки `num_ids` и `den_ids` с идентификаторами ответов; сырые ответы лежат на диске и открываются из дашборда одним кликом.
2. **Один запрос ничего не значит** (Федя, Артём). Каждый промпт повторяется, у каждой доли есть 95% интервал, в отчёте сказано, что выборка поддерживает и что нет.
3. **Мало денег** (Миша). Бюджет вызовов задаётся заранее, повторы распределяются последовательно: больше туда, где ответ движков неустойчив; правило остановки записано в `plan.json`.
4. **Запрос и интент важнее рейтинга** (Федя). Промпты выводятся из jobs-to-be-done с ограничениями (бюджет, функции, срок), а не из списка ключевых слов; непрямые конкуренты учитываются (Миша).
5. **Диагноз до лечения.** Отдельно измеряем: видно ли предложение, на каком месте, что именно движок о нём утверждает и совпадает ли это со страницей (устаревшее, неверное).
6. **Рекомендации не слоп.** Рекомендацию выбирает правило по найденному разрыву, а не модель; у каждой есть ссылка на запись базы экспериментов и на данные замера. Тактики с вердиктом «не работает» выводятся как «не тратьте время».
7. **Движок отвечает как пользователю.** Промпт уходит дословно, без просьбы вернуть JSON и без контекста владельца (изоляция от памяти, CLAUDE.md, MCP). Разбор ответа делается после.
8. **Сервис для агентов.** Тот же отчёт отдаётся через MCP по `integration/CONTRACT.md`.

## 3. Технические решения

- Python 3.10+, **только стандартная библиотека** (никаких установок в день хакатона). Тесты: `python3 -m unittest discover -s tests -t .` из `geo-lab/`.
- Пакет `geo-lab/geolab/`. Данные `geo-lab/data/` (переопределяется `GEOLAB_DATA`). Журнал вызовов `geo-lab/runs.jsonl`.
- Живые вызовы моделей только через `geolab.llm` и `geolab.engines` (оба пишут в `runs.jsonl` и проверяют лимит). В тестах `GEOLAB_NO_LIVE=1`: любой живой адаптер обязан бросить исключение.
- Общий лимит раунда: 260 вызовов (`GEOLAB_CALL_CAP`, по числу строк `runs.jsonl`).
- Язык: код, ключи JSON, имена файлов на английском; тексты отчёта и дашборда на русском (значения, пришедшие от движков, остаются как есть).

## 4. Хранилище

```
geo-lab/
  README.md  DESIGN.md  GAPS.md  DECISIONS.md  FINAL_REPORT.md  AGY_COMPARISON.md
  runs.jsonl
  geolab/            код
  tests/             unittest + tests/fixtures/
  evidence/evidence_base.json
  mcp/server.py  mcp/agent-card.json
  eval/
  data/
    measurements/<measurement_id>/
      offer.json jobs.json prompts.json plan.json
      answers/<answer_id>.json        сырой ответ, один файл на вызов
      parsed/<answer_id>.json
      entities.json metrics.json readiness.json gaps.json recommendations.json
      report.json report.html
    experiments/registry.json
    jobs/<job_id>.json                состояние заданий MCP
```

`measurement_id = m-<offer_slug>-<YYYYMMDD-HHMMSS>`; `answer_id = a-<engine>-<prompt_id>-r<rep>` (уникален внутри замера); `prompt_id = p01..`; `intent_id = i1..`; `job_id` (JTBD) `= j1..`.

## 5. Схемы данных (JSON)

### offer.json
```json
{"url":"", "final_url":"", "domain":"", "fetched_at":"ISO", "name":"", "aliases":[""],
 "category":"", "market":{"city":"","country":"","segment":""}, "market_label":"",
 "languages":["en","de"], "audience":"", "positioning":"",
 "claims":[{"id":"c1","kind":"price|date|event|feature|location|contact|number|other","text":"","value":"","source_url":""}],
 "pages":[{"url":"","status":200,"chars":0,"text_path":"pages/0.txt"}],
 "recognised_by":"llm|rules"}
```
`aliases` включает домен без TLD и варианты написания; по ним парсер ищет упоминание.

### jobs.json
```json
{"jobs":[{"id":"j1","level":"big|core|small|micro","statement":"When ..., I want ..., so I can ...",
          "situation":"","constraints":["budget<=30 EUR/day"],"journey_stage":"awareness|consideration|decision",
          "expected_alternatives":["direct","indirect"]}],
 "intents":[{"id":"i1","name":"","description":"","job_ids":["j1"],"journey_stage":"","weight":0.25,"weight_source":"equal|keywords"}],
 "derived_by":"llm|rules","keyword_source":"none|fixture|ahrefs|semrush"}
```
Интентов 3-4 (слова команды). Уровни job: big, core, small, micro (Миша говорил о четырёх уровнях; названия взяты из распространённой схемы JTBD, отмечено как наше допущение).

### prompts.json
```json
{"prompts":[{"id":"p01","intent_id":"i1","family":"non_branded|comparison|brand_probe",
             "language":"en","text":"","constraints":[""],"competitor":null}],
 "generated_by":"llm|rules","frozen":true}
```
Семейства: `non_branded` и `comparison` из колоды; `brand_probe` добавлено нами («Что такое X, что предлагает, когда ближайшее событие, сколько стоит?»), потому что устаревшие сведения нельзя диагностировать по ответам, где предложение не упомянуто. Заголовочные метрики видимости считаются **только по non_branded**.

### plan.json
```json
{"engines":["claude-cli","gemini"],"budget_calls":80,"pilot_reps":2,"max_reps":6,"target_halfwidth":0.10,
 "cells":[{"prompt_id":"p01","engine":"claude-cli","reps_done":0}],
 "calls_made":0,"stop_reason":"target_reached|budget|max_reps|null","history":[{"round":1,"cells":[["p01","claude-cli"]]}]}
```

### answers/<answer_id>.json
```json
{"answer_id":"","measurement_id":"","engine":"","model":"","prompt_id":"","rep":1,"ts":"ISO","seconds":0.0,
 "ok":true,"error":null,"prompt_text":"","raw_text":"","citations":[{"url":"","title":""}],
 "usage":{"input_tokens":null,"output_tokens":null,"cost_usd":null},
 "engine_meta":{"web_search":true,"isolated":true,"cmd":"без секретов"}}
```

### parsed/<answer_id>.json
```json
{"answer_id":"","parser_version":"","list_style":"numbered|bulleted|headings|table|prose",
 "brands":[{"name_raw":"","entity_id":null,"position":1,"is_offer":false,"snippet":"","url":null}],
 "n_brands":0,"offer_mentioned":false,"offer_position":null,"offer_in_top3":false,
 "cited_urls":[""],"cited_domains":[""],"offer_cited":false,
 "sentiment":null,"sentiment_label":null,
 "offer_facts":[{"text":"","kind":"","status":"matches|contradicts|not_on_page|stale|unknown","claim_id":null,"note":""}],
 "comparison":null,
 "judged_by":"none|rules|llm"}
```
`position` это порядок первого появления бренда в ответе (1 = первый), для списков порядок пунктов. `comparison = {"winner":"offer|competitor|tie|none","competitor":""}` только для family `comparison`. `sentiment` в [-1, 1], null если предложение не упомянуто.

### entities.json
```json
{"entities":[{"id":"e1","name":"","aliases":[""],"type":"offer|direct|indirect|source|other","url":null}]}
```

### Metric (единая форма для любой доли или среднего)
```json
{"value":0.0,"n":0,"k":0,"ci95":[0.0,0.0],"ci_method":"prompt_bootstrap|run_bootstrap|wilson|wilson_prompts|none",
 "ci95_runs":[0.0,0.0],"num_ids":[""],"den_ids":[""],"note":""}
```
`value` null, если не измерено. `den_ids` это ответы в знаменателе, `num_ids` в числителе.

### metrics.json
```json
{"scope":"non_branded",
 "overall":{"mention_rate":Metric,"top3_rate":Metric,"avg_position":Metric,"share_of_voice":Metric,"sentiment":Metric,"citation_rate":Metric},
 "by_engine":{"<engine>":{...те же ключи...}}, "by_intent":{"<intent_id>":{...}}, "by_language":{"<lang>":{...}},
 "by_prompt":{"<prompt_id>":{"<engine>":{"n":0,"mentions":0,"top3":0,"positions":[1,3],"answer_ids":[""]}}},
 "competitors":[{"entity_id":"","name":"","type":"direct|indirect","mention_rate":Metric,"top3_rate":Metric,"avg_position":null}],
 "comparison":{"win_rate":Metric,"rows":[{"prompt_id":"","competitor":"","wins":0,"ties":0,"losses":0,"answer_ids":[""]}]},
 "accuracy":{"facts_checked":0,"contradicted":0,"stale":0,"not_on_page":0,"error_rate":Metric,
             "facts":[{"text":"","status":"","claim_id":null,"answer_id":"","engine":""}]},
 "sources":[{"domain":"","count":0,"share":0.0,"mentions_offer":null,"urls":[""]}],
 "variance":{"between_prompt_var":0.0,"within_prompt_var":0.0,"icc":0.0,"n_cells":0},
 "precision_table":[{"prompts":8,"reps":2,"engines":2,"calls":32,"expected_halfwidth":0.0}]}
```

### readiness.json
```json
{"url":"","checked_at":"ISO","score":0.0,
 "checks":[{"id":"robots_ai_bots|sitemap|llms_txt|structured_data|content_in_html|http_status|meta_basics",
            "label":"","status":"pass|warn|fail|info","detail":"","evidence_url":"","data":{}}]}
```
`llms_txt` всегда `info`: «нет измеримого эффекта по эксперименту OtterlyAI №1», если база доказательств не говорит иное. `score` в [0,1] по проверкам со статусом pass/warn/fail.

### gaps.json
```json
[{"id":"g1","kind":"visibility|criterion|source|stale_fact|positioning|technical",
  "criterion":"","what_compared":"","finding":"","offer_value":"","competitor_values":[{"name":"","value":""}],
  "evidence_urls":[""],"answer_ids":[""],"severity":"high|medium|low","data_points":[""]}]
```

### recommendations.json (расширение Recommendation из контракта)
```json
[{"id":"rec-1","action":"","why":"","evidence":[{"source":"","url":"","result":""}],
  "effort":"low|medium|high","expected_effect":"","remeasure_after_days":14,
  "evidence_ids":["otterly-3"],"gap_ids":["g1"],"data_points":[""],"priority":1,"kind":"do|dont|test"}]
```
`kind=dont`: тактика с вердиктом «не работает»; `kind=test`: тактика без подтверждения, кандидат в наш эксперимент.

### evidence_base.json (та же форма, что у R3)
```json
[{"id":"otterly-1","tactic":"","type":"","difficulty":"","status":"","hypothesis":"","result":"",
  "verdict":"works|does_not_work|mixed|pending|unknown","url":""}]
```
Загрузчик берёт `research/R3-otterly/evidence_base.json`, если файл существует и читается в этой форме, иначе `geo-lab/evidence/evidence_base.json`.

### experiments/registry.json
```json
{"experiments":[{"id":"exp-saii-01","offer_url":"","title":"","hypothesis":"","change":"","metric":"mention_rate",
  "scope":{"family":"non_branded","intent_ids":[],"engines":[]},
  "baseline_measurement_id":"","baseline":{"value":0.0,"ci95":[0,0],"n":0},
  "mde":0.0,"followup_measurement_id":null,"followup":null,
  "control":{"metric":"competitors_mean_mention_rate","baseline":0.0,"followup":null},
  "status":"planned|running|measured|closed","verdict":null,"evidence_ids":[""],"gap_ids":[""],
  "created_at":"ISO","remeasure_after_days":14,"notes":""}]}
```
`mde` это минимальный эффект, который повторный замер того же размера способен отличить от шума. Контроль: средняя доля упоминаний конкурентов; если она сдвинулась так же, это дрейф движка, а не эффект изменения.

### report.json
Верхний уровень в точности объект отчёта из `integration/CONTRACT.md` (job_id, offer, measured_at, engines, sample, scores, competitors, top_gaps, caveats) плюс `schema_version` и ключ `full`:
```json
{"full":{"measurement_id":"","offer":{...offer.json...},"jobs":[...],"intents":[...],"prompts":[...],"plan":{...},
  "geohealth":{"score":0,"ci95":[0,0],"parts":[{"id":"visibility|prominence|comparison|accuracy|sentiment|technical",
               "label":"","value":0.0,"weight":0.35,"metric_ref":"overall.mention_rate","note":""}],"version":"v0"},
  "metrics":{...metrics.json...},"readiness":{...},"gaps":[...],"recommendations":[...],"experiments":[...],
  "cost":{"calls":0,"seconds":0.0,"input_tokens":null,"output_tokens":null,"cost_usd":null},
  "answers":[{...answer..., "parsed":{...parsed...}}]}}
```
`scores` контракта: `mention_rate`, `top3_rate`, `avg_position`, `share_of_voice`, `sentiment` это `metrics.overall.*.value`; `ci95` это `metrics.overall.*.ci95`.

## 6. Измерение и статистика

**Единица наблюдения**: ячейка (промпт, движок) с n повторами. **Оценка доли** = среднее по ячейкам долей внутри ячейки (macro), а не доля по всем ответам: при адаптивных повторах неустойчивые промпты получают больше повторов, и общая доля была бы смещена к ним. Веса интентов равные; если есть спрос по ключевым словам (адаптер Ahrefs/Semrush), веса из него.

**Два интервала**:
- `ci95_runs` (bootstrap по повторам внутри фиксированных промптов): «если завтра повторить те же промпты».
- `ci95` (двухступенчатый bootstrap: промпты, затем повторы; `prompt_bootstrap`): «для вопросов такого рода вообще». Он шире и является заголовочным. Если промптов в срезе меньше 6 или bootstrap вырожден (все 0 или все 1), используется Wilson по числу промптов (`wilson_prompts`), и это написано в `ci_method`.

**План и остановка** (`sampling.py`): пилот `pilot_reps=2` на каждую ячейку; затем по одному повтору в ячейку с наибольшим ожидаемым снижением дисперсии `p~(1-p~)/(n(n+1))`, где `p~` сглажено по Джеффрису (ячейки, где ответы расходятся, получают повторы; ячейки «всегда да» и «всегда нет» останавливаются рано); стоп, когда полуширина `ci95_runs` общей доли упоминаний не больше `target_halfwidth`, либо исчерпан бюджет, либо все ячейки на `max_reps`. Повторы добавляются только к non_branded; comparison и brand_probe идут с фиксированным числом повторов.

**Таблица точности** в отчёте: по измеренным компонентам дисперсии (между промптами, внутри промпта) считается ожидаемая полуширина для сетки (промпты, повторы, движки) и число вызовов. Из неё читается самый дешёвый запуск с приемлемой точностью.

**Проверка интервалов без моделей**: симуляция на mock-мире с известными вероятностями (покрытие номинальных 95%).

**Метрики** (по non_branded): `mention_rate`; `top3_rate` (знаменатель: все ответы); `avg_position` (только ответы с упоминанием); `share_of_voice` (упоминания предложения к упоминаниям всех брендов типов offer/direct/indirect); `sentiment` (все ответы с упоминанием); `citation_rate` (домен предложения среди цитируемых ссылок). По comparison: `win_rate` (ничья = 0.5). По brand_probe: `accuracy.error_rate` (доля проверенных фактов со статусом contradicts или stale).

**GeoHealth v0** (0-100) = 100 × взвешенное среднее доступных частей: visibility 0.35 (mention_rate), prominence 0.20 (top3_rate), comparison 0.10 (win_rate), accuracy 0.15 (1 − error_rate), sentiment 0.05 ((s+1)/2), technical 0.15 (readiness.score). Недоступная часть исключается, веса перенормируются, это пишется в `note`. Веса являются соглашением, а не проверенным индексом: вопрос вынесен в DECISIONS.md.

## 7. Движки

Единый интерфейс `Engine.ask(prompt_text) -> dict` (ключи ответа из схемы answers, без id). Адаптеры:

| имя | как | статус в раунде |
|---|---|---|
| `mock` | детерминированный мир из `tests/fixtures/mock_world.json` (вероятности упоминаний по промптам, seed) | тесты и симуляции |
| `claude-cli` | `claude -p` с `--model sonnet`, только веб-поиск, без памяти, CLAUDE.md, MCP и skills, из пустой временной папки | живой |
| `gemini` | `agy-delegate --tier flash`, только чтение и URL, из пустой временной папки | живой |
| `xai` | Responses API с web search и Grok Build CLI | только mock-тест, без входа |
| `openai` | Responses API | только адаптер, вызовы выключены |

Оговорка, которая идёт в `caveats` каждого отчёта: это ответы моделей через CLI/API с веб-поиском, а не потребительских приложений (ChatGPT, приложение Gemini, AI Overviews) с их персонализацией и геолокацией.

`geolab.llm.call_json(purpose, prompt, schema_hint="")` служебные вызовы (распознавание, jobs, промпты, слияние сущностей, судья, разрывы): пакетные, по возможности один вызов на этап.

## 8. Границы модулей (сигнатуры)

Владелец B1 (engine room): `schemas.py`, `store.py`, `budget.py`, `engines/`, `llm.py`, `runner.py`, `pipeline.py`, `report.py`, `cli.py`, `__main__.py`, `mcp/`.
```python
store.Store(root=None)  # .new_measurement(offer_slug)->mid, .mdir(mid)->Path, .write_json(mid,name,obj), .read_json(mid,name,default=None)
                        # .save_answer(mid,answer), .iter_answers(mid), .save_parsed(mid,parsed), .iter_parsed(mid)
                        # .list_measurements()->[mid], .latest_for_domain(domain)->mid|None
budget.log_run(engine, model, purpose, ok, seconds, **extra); budget.calls_used()->int; budget.check(n=1)  # raises BudgetExceeded
engines.get_engine(name, **opts)->Engine;  Engine.ask(prompt_text)->dict
llm.call_json(purpose, prompt, schema_hint="", model="sonnet")->dict|list;  llm.call_text(purpose, prompt, model="sonnet")->str
runner.run_measurement(store, mid, prompts, plan, offer, engines=None, allocator=None, outcome_fn=None)->plan
pipeline.audit(url, engines, budget_calls, ...)->mid;  pipeline.analyse(mid)  # parse..report без вызовов движков;  report.build_report(store, mid)->dict
```
Владелец B2 (statistician): `parser.py`, `entities.py`, `judge.py`, `stats.py`, `sampling.py`, `metrics.py`, `score.py`.
```python
parser.offer_mentioned(raw_text, offer)->bool
parser.parse_answer(answer, offer, entities=None)->parsed            # чистая функция, без моделей
entities.build_entities(parsed_list, offer, llm=None)->entities      # правила; необязательный один вызов llm для слияния и типов
entities.apply(parsed_list, entities, offer)->parsed_list
judge.judge_answers(answers, parsed_list, offer, prompts, llm=None)->parsed_list   # sentiment, offer_facts, comparison; пакетами
stats.wilson(k, n)->(lo,hi); stats.cell_rate(cells)->float; stats.bootstrap_ci(cells, level="prompt|run", B=2000, seed=0)->(lo,hi,method)
stats.variance_components(cells)->dict; stats.expected_halfwidth(vc, prompts, reps, engines)->float
stats.diff_ci(cells_a, cells_b, B=2000, seed=0)->dict; stats.mde(cells)->float
sampling.make_plan(prompts, engines, budget_calls, pilot_reps=2, max_reps=6, target_halfwidth=0.10)->plan
sampling.next_batch(plan, outcomes)->[(prompt_id, engine)]           # outcomes: {(prompt_id, engine): [0|1,...]}; пусто = стоп, plan.stop_reason заполнен
metrics.compute_metrics(answers, parsed_list, prompts, jobs, offer, entities)->metrics
metrics.compare(metrics_inputs_a, metrics_inputs_b, metric="mention_rate", scope=None)->dict   # для экспериментов
score.geohealth(metrics, readiness)->dict
```
`cells` = список `{"prompt_id","engine","outcomes":[0|1,...]}`.

Владелец B3 (offer side, knowledge, lab): `net.py`, `recognise.py`, `readiness.py`, `jtbd.py`, `prompts.py`, `evidence.py`, `gaps.py`, `recommend.py`, `experiments.py`, `sources/`, `evidence/evidence_base.json`.
```python
net.fetch(url, timeout=15)->{"status","final_url","headers","text"}     # честный User-Agent, robots.txt, пауза, не больше нескольких страниц на сайт
recognise.recognise_offer(url, llm=None, fetch=None)->offer
readiness.check_site(url, fetch=None, evidence=None)->readiness
jtbd.derive_jobs(offer, llm=None, keyword_source=None)->jobs
prompts.generate_prompts(offer, jobs, llm=None, n_non_branded=8, n_comparison=2, n_probe=2, competitors=None)->prompts
evidence.convert_csv(csv_path, out_path)->int;  evidence.load_evidence(path=None)->list
gaps.find_gaps(offer, answers, parsed_list, entities, metrics, readiness, llm=None, fetch=None)->list
recommend.recommend(gaps, readiness, metrics, evidence, max_items=8)->list;  recommend.validate(recs, evidence)->list[str]
experiments.Registry(path=None)  # .all(), .get(id), .add(exp), .propose(offer, gaps, recs, metrics_inputs, baseline_mid)->[exp], .record_followup(id, followup_mid, comparison), .save()
sources.keywords.get_source(name)  # fixture|ahrefs|semrush: .questions(topic, market)->[{"text","volume"}]
sources.trackers.import_export(path, kind)  # otterly|rankscale CSV -> answers в нашей схеме
```
Antigravity: `dashboard.py` (`dashboard.render(report: dict) -> str`, `dashboard.write(report, out_path)`), `tests/test_dashboard.py`, `tests/fixtures/report_full_fixture.json`.

Везде `llm=None` означает режим правил без моделей (нужен тестам и `mock`).

## 9. Команды

```
python3 -m geolab demo                       # пересобрать отчёт и дашборд из сохранённого замера SAII, без вызовов моделей
python3 -m geolab audit <url> --engines claude-cli,gemini --budget 80 [--mock]
python3 -m geolab analyse <measurement_id>   # parse..report заново из сырых ответов
python3 -m geolab trace <measurement_id> <metric> [--engine E] [--intent I]   # ответы за числом
python3 -m geolab experiments list|propose|remeasure <exp_id> [--budget N]
python3 -m geolab readiness <url>
python3 mcp/server.py                        # MCP stdio
```

## 10. Что из стека колоды заменено в этом раунде

Grok как оркестратор: оркестрация в обычном коде, Grok идёт как один из движков (адаптер проверен на mock, входа нет). Langfuse: `runs.jsonl` и `cost` в отчёте. Daytona: предпросмотр улучшенного блока не делается. Apify: собственная вежливая загрузка страниц, адаптер-заглушка. Ahrefs/Semrush, OtterlyAI/Rankscale: адаптеры с фикстурами (доступа нет).

## 12. Раунд улучшений 13.12: режим «проверяемый замер» (схема Фёдора) и правки по экспертной оценке

Написано LEAD-B2 до запуска билдеров. Это контракт между модулями: имена файлов и ключей здесь обязательны для всех, кто пишет или читает. Новые ключи только добавляются; старые остаются. Всё новое читается защитно (нет ключа: блок не строится, исключения нет).

### 12.1 Принцип
Схема Фёдора исполняется как нарисована: шесть этапов, два шага человека, статусы исходов, таблица фактов с дословными фразами, строки отчёта со знаменателями. Сверху остаётся наше: интервалы по кластерам промптов, вердикты, план «ширина вместо глубины», интенты, объявленные двойники, рекомендации, эксперименты. Каждое отступление от схемы записывается в REVIEW_PACKAGE.

### 12.2 Идентификаторы офферов
`offer` это оффер клиента. Альтернативы: `alt-01`, `alt-02`, ... Объявленные двойники остаются отдельным списком `offer.lookalikes` и в альтернативы не попадают.

### 12.3 Файлы в папке черновика (`data/drafts/<slug>/`), копируются в папку замера при запуске
- `offer.json`: добавляются `requested_url`, `final_url`, `page_phrases: [{id, text, url, criterion}]` (дословные фразы страницы как основания критериев), `criteria: [{id, name, value, phrase_id}]`.
- `alternatives.json`: `{"version": 1, "offer_id": "offer", "search": {"adapter": "claude-cli-websearch" | "apify-fixture" | "manual", "queries": [...], "ts"}, "alternatives": [{"offer_id": "alt-01", "name", "aliases": [], "url" (точная страница оффера), "final_url", "domain", "facts": {"price": ..., "capacity": ..., ...}, "page_phrases": [{"text", "url"}], "basis" (дословная фраза страницы, по которой это замена), "basis_url", "verified_by": "model" | "manual", "fetch_status", "status": "proposed" | "confirmed" | "rejected", "decided_by", "decided_at", "decision_note"}]}`.
- `confirmation.json` (шаг человека 1): `{"confirmed_by", "confirmed_at", "mode": "person" | "lead-demo" | "auto:test" | "auto:batch", "items": {"market": bool, "offer": bool, "page_phrases": bool, "alternatives": bool}, "alternatives_hash", "note"}`.
- `prompts.json`: у каждого промпта добавляется `question_type`: `open_search | ranking | comparison | condition | single_choice | purchase` и `branded: bool`. `comparison` и `single_choice` называют оффер по имени: `branded: true`, `family` не `non_branded` (`comparison` или `single_choice`). Остальные четыре типа: `family: "non_branded"`. В заголовок входят только `family == "non_branded"`. У старых промптов SAII тип выводится: небрендовые `open_search`, пока не размечены иначе.
- `plan_version.json` (пишет `geolab plan`): `{"plan_id", "version": int, "preset": "width_first" | "fedor_full" | "custom", "engines": [...], "prompt_ids": [...], "prompts_hash", "base_reps": int, "stability": {"prompt_ids": [...], "extra_reps": int}, "checks": [...], "expected": {"calls_base", "calls_stability", "calls_total", "seconds", "cost_note", "halfwidth_prompts", "halfwidth_note"}, "content_hash" (sha256 канонического JSON: тексты и id промптов, движки, base_reps, stability, preset), "created_at"}`; страница `plan.html`.
- `approvals.json` (шаг человека 2): `[{"content_hash", "approved_by", "approved_at", "mode": "person" | "lead-demo" | "auto:test" | "auto:batch"}]`. `geolab run` отказывается работать, если для текущего `content_hash` нет записи, или нет `confirmation.json`, или в `alternatives.json` остались `proposed`. Авторежимы допустимы, но отчёт пишет: «подтверждено автоматически (тест)».

### 12.4 Очередь и статусы (этап 4)
- Позиция очереди: `{"attempt_id" (= answer_id), "prompt_id", "engine", "rep", "set": "base" | "stability"}`. Базовые повторы и набор на устойчивость раздельны: доли считаются только по `base`, устойчивость только по `stability` вместе с базовыми повторами тех же промптов.
- У ответа: `status`: `answered | no_ai_block | collection_error | links_not_extracted | not_finished`, плюс `set`, `surface` (`cli | api | consumer_web`), `collector` (`claude-cli | agy | xai-api | apify:zen-studio | apify:kaleidoscopelabs | fixture`). `ok` остаётся: `ok = status in (answered, links_not_extracted)`. Старые ответы: `ok: true` значит `answered`, `ok: false` значит `collection_error`, `set: "base"` (у замера SAII отдельного набора на устойчивость не было; это пишется в отчёте).
- Знаменатели: доли упоминаний и рекомендаций считаются по ответам `base` со статусом `answered` или `links_not_extracted`; метрики цитирований без `links_not_extracted`; `no_ai_block` это отдельная доля от (получено + нет блока); `collection_error` и `not_finished` исключаются и считаются.
- Воронка `metrics["funnel"]` (всего и по движкам): `planned`, `received`, `no_ai_block`, `collection_error`, `links_not_extracted`, `not_finished`, `labelled` (ответы, прошедшие выделение фактов), `labelled_coverage` (labelled / ответы, где парсер нашёл подтверждённый оффер), `disputed_facts`.

### 12.5 Таблица фактов (этап 5; то же, что роли упоминаний из экспертной оценки)
Модуль `geolab/facts.py`, файлы в папке замера `facts.json` и `review_queue.json`.
- `facts.json`: `{"version": 1, "measurement_id", "extractor": {"model", "prompt_version", "calls"}, "offers": [{"offer_id", "name", "aliases"}], "answers_labelled": [answer_id], "facts": [Fact], "per_answer": {answer_id: {offer_id: {"mentioned": bool, "role": Role | null, "recommended": bool, "place": int | null, "fact_ids": [...], "valid": bool}}}}`.
- `Fact`: `{"fact_id", "answer_id", "engine", "prompt_id", "kind": "mention" | "recommendation" | "place" | "claim", "offer_id", "phrase" (дословно из ответа), "span": [start, end] (символы в `raw_text`), "cited_urls": [...], "role" (у `mention`): "recommended" | "listed" | "past_or_not_applicable" | "negative", "place" (у `place`): int, место оффера среди названных в ответе, 1 = первый, "claim" (у `claim`): {"text", "about"}, "source": "model" | "rule", "validation": {"status": "valid" | "disputed", "checks": {"phrase_verbatim": bool, "offer_confirmed": bool, "urls_in_citations": bool}, "reasons": [...]}}`.
- Функция сверки (без модели): фраза дословно есть в ответе (с нормализацией пробелов; `span` пересчитывается кодом, а не берётся у модели на веру), `offer_id` из подтверждённого списка, каждый URL факта есть среди ссылок ответа. Спорные факты идут в `review_queue.json` (`[{"fact_id", "answer_id", "reasons", "status": "open" | "resolved", "resolution"}]`) и показываются как «нужен человек»; в доли они не входят, пока не решены, и это видно в воронке.
- `per_answer` это единственное, что читают метрики. Роль одна на пару (ответ, оффер): `recommended` (ответ советует оффер под этот запрос), `listed` (назван без совета), `past_or_not_applicable` (назван как прошедшее или неподходящее), `negative` (отговаривает).
- Выделяются факты для ответов, где парсер нашёл оффер клиента или подтверждённую альтернативу. Для SAII это 27 ответов с упоминанием SAII.

### 12.6 Метрики (добавления в `metrics.json`; срезы `overall/by_engine/by_intent/by_language` не трогаем)
- `metrics["roles"] = {"overall": {...}, "by_engine": {e: {...}}, "by_intent": {i: {...}}, "source": "facts.json" | "none"}`; в каждом: `recommendation_rate`, `listed_rate`, `past_or_na_rate`, `negative_rate`, `first_place_rate_judged` (форма Metric, знаменатель: все базовые небрендовые ответы среза).
- `metrics["engine_by_intent"] = {"cells": {engine: {intent_id: {"mention_rate": Metric, "recommendation_rate": Metric}}}, "differences": [{"intent_id", "engines": [a, b], "metric", "diff", "ci95", "mde", "verdict": "distinguishable" | "not_distinguishable", "text"}]}`. Слово «noise» в текстах заменяется на «не различимо, наименьшая различимая разница X п.п.».
- `metrics["competitor_instead"] = {"overall": Metric, "by_engine": {...}, "by_competitor": [...]}`: ответ называет подтверждённого конкурента или двойника и не называет оффер. Это победа конкурента, не путаница. `metrics["identity"]` остаётся только про слияние (`identity_fusion_rate`), к нему `fusion_sources`: процитированные страницы, где оба имени стоят вместе. `lookalike_only_rate` остаётся как устаревший синоним.
- `metrics["by_question_type"]`, `metrics["funnel"]`, `metrics["stability"]` (по набору на устойчивость: доля промптов, где исход «назван или нет» меняется между повторами; согласие первого места).
- Кластер промпта: `paraphrase_of`, если есть, иначе свой id. Все интервалы «по промптам» считаются по кластерам.
- Вердикт среза: `ok`, если полуширина 95% не больше `max(0.05, p/2)`; иначе `wide`; `not_enough_data` как раньше. `verdict_rule` обновляется.
- `metrics["reliability"] = {"flag": "ok" | "unreliable", "by_metric": {"first_place_rate": {...}, "avg_position": {...}}, "inputs": {...}}` из `eval/parser_accuracy.json`, если он есть.
- `n_failed_excluded` считается верно. GeoHealth: части с `not_enough_data` исключаются, веса перенормируются, в `geohealth.excluded_parts` сказано что и почему.
- Мощность: `stats.power_prompts(p0, p1, icc, reps, alpha=0.05, power=0.8)` возвращает число промптов на сторону; эксперименты показывают её вместе с числом ответов.

### 12.7 Отчёт (`report.json`)
Порядок: результаты, затем метод, затем оговорки. Добавления: `headline_v2 = {"sentences": [...], "by_engine": {e: {"mention": {k, n, rate, ci95}, "recommendation": {...}, "first_place_judged": {...}}}, "engine_by_intent": ...}`; `full.funnel`, `full.facts_summary`, `full.review_queue`, `full.alternatives`, `full.confirmation`, `full.plan_version`, `full.approval`, `full.rows` (строки отчёта Фёдора: `{"row_id", "label", "engine", "collector", "numerator_ids", "denominator_ids", "value", "ci95", "verdict", "calc", "fact_ids"}`). `report.py` сам читает файлы 12.3-12.5 из папки замера. Сырые строки ошибок движков в клиентский текст не попадают (остаются в `full.failed_answers`). GeoHealth уходит из заголовка в панель диагноза. Путь проверки на странице: число, вопрос, ответ, фраза (подсвечена по `span`), ссылки.

### 12.8 Пресеты плана
- `width_first` (по умолчанию): много вопросов по 2 базовых повтора, размер из `sampling.plan_main_run`; набор на устойчивость: несколько вопросов с дополнительными повторами.
- `fedor_full`: 864 основных и 108 дополнительных позиций на 3 движках. Разложение на схеме не указано; реконструкция по умолчанию: 3 движка × 6 типов × 16 вопросов × 3 повтора = 864 и 3 движка × 12 вопросов × 3 дополнительных повтора = 108; параметры пресета открыты. Вопрос Фёдору: P11 в DECISIONS.md.

### 12.9 Команды
`geolab alternatives <draft>` (этап 2: найти, прочитать, проверить), `geolab confirm <draft>` (шаг человека 1 и страница `review.html`), `geolab plan <draft>` (страница `plan.html`, версия плана), `geolab approve <draft>` (шаг человека 2), `geolab run <draft>` (очередь, сбор), `geolab facts <measurement_id>` (этап 5), `geolab analyse`, `geolab demo`.
