# ContextBridge: дизайн MVP (раунд 1, 12.12.2026)

Автор: лид проекта A. Этот файл: единственный источник правды для всех билдеров. Блоки с пометкой **NORMATIVE** менять нельзя без лида: по ним параллельно работают несколько агентов. Всё остальное билдер решает сам и записывает решение в свой отчёт.

Правило для всех файлов в `context-bridge/`: никаких реальных имён и личных данных владельца и команды. Только вымышленные персоны. Папку читают внешние движки (Gemini через agy), а репозиторий позже может стать публичным.

## 1. Что строим

Идея владельца, без пересказа: у каждого человека (команды, фирмы, сервиса, приложения) есть агент «цифрового отпечатка». Коннекторы собирают папки, чаты и файлы в одну базу. Агент отвечает только в рамках этой базы: «либо то, что ты написал, значит ты это знаешь, либо то, что ты спрашивал, значит, ты, скорее всего, тоже теперь это знаешь». Третий агент смотрит на первого и второго, задаёт вопросы, они общаются и находят темы, в которых оба сильны, и что подходит для общего проекта. Как фиксируется экспертиза: отдельный вопрос, здесь слой коммуникации.

Из концепта: Context Card (навыки, проекты, сейчас в работе, ищу / могу дать, приватное), три уровня доступа (видно всем, по запросу, не покидает агента), агент отдаёт выжимку, не сырые данные, 1–3 раунда, каждый шаг в логе, результат = матч + 3 идеи проекта с обоснованием, оба человека подтверждают до дальнейшего раскрытия, пробелы честно помечены «не подтверждено». Версия для хакатона: найти сокомандника и проект в зале.

### Главный инвариант (то, чем это отличается от обычного мультиагентного чата)

> **Модель, которая пишет исходящее сообщение, никогда не видит больше, чем разрешено получателю.**

Уровни доступа исполняются кодом, а не промптом: перед каждым вызовом модели код строит `View` (срез карточки для конкретного получателя) и передаёт в модель только его. Приватного в контексте нет физически, поэтому его нельзя вытащить ни инъекцией, ни уговорами. Сверху два страховочных слоя: ответ собирается только из утверждений со ссылками на элементы `View` (остальное отбрасывает код), и выходной фильтр ищет в исходящем тексте фрагменты скрытых элементов.

Пять отличий от «двух чат-ботов, которые болтают»: (1) доступ исполняется построением контекста; (2) каждое утверждение привязано к id элемента карточки и к доказательству; (3) очередь согласий: «по запросу» раскрывается только после решения человека, решение нельзя принять через сетевой интерфейс агента; (4) стандартные интерфейсы: MCP-сервер на человека и A2A Agent Card, к которым может подключиться чужой агент (в том числе Grok через remote MCP); (5) всё измерено: утечки, обоснованность, качество матча, время и число вызовов.

## 2. Стек и раскладка

- Python ≥ 3.11 через `uv` (`pyproject.toml`, `uv.lock`); зависимости: `mcp` (официальный SDK), `jsonschema`, `pypdf`; dev: `pytest`, `fpdf2`. Веб: stdlib `http.server` + статическая страница на vanilla JS без сборки (как в проекте карты экспертизы владельца). Node только для тестов фронтенда (`node --test`).
- Одна команда из README: `./run.sh demo` (ставит окружение, собирает карточки при необходимости, запускает переговоры на mock-бэкенде и открывает веб-страницу на `127.0.0.1:8765`). Ещё: `./run.sh test`, `./run.sh eval`.
- CLI: `uv run cb <command>`: `build-card`, `serve`, `negotiate`, `consent`, `web`, `demo`, `eval`.

**NORMATIVE: раскладка и владельцы файлов**

```
context-bridge/
  README.md                       B4 (RU)
  DESIGN.md GAPS.md DECISIONS.md FINAL_REPORT.md      lead
  AGY_COMPARISON.md               B4
  pyproject.toml uv.lock run.sh .gitignore            B1 (others: no edits; note needs in _status/<id>.md)
  contextbridge/
    cli.py                        B1 (registers subcommands of other packages by lazy import)
    card.py policy.py consent.py agent.py a2a.py mcp_server.py      B1
    backends/{base,claude_cli,xai,mock,runlog}.py                   B1
    connectors/{base,folder,chat_export,github,x_grok,expertise_map}.py   B2
    evidence.py extractor.py access_rules.py builder.py taxonomy.json     B2
    negotiation/{orchestrator,matchmaker,scoring,endpoints}.py            B3
    negotiation/scenarios/{teammate,service}.py  negotiation/geo_stub_server.py   B3
    web_server.py                 B3
  schema/*.schema.json            B1 (card, view, answer, transcript_event, result, consent)
  personas/<id>/{sources/,card.json,evidence.jsonl,access_overrides.json,consent_policy.json}   B2
  personas/<id>/agent-card.json   B1 code generates, B3 runs generation in wave 2
  personas/ground_truth.json      B2
  fixtures/mini_cards/ fixtures/sample_run/     B1      fixtures/geo/   B3
  web/{index.html,app.js,style.css,lib/*.js,tests/*.test.js,sample/}     AGY (verified and wired by B4)
  runs/<run_id>/{transcript.jsonl,result.json,meta.json}   written by orchestrator; runs/demo-* are kept
  state/<owner_id>/{consent_queue.jsonl,grants.json}       runtime, gitignored
  eval/{leak_eval,groundedness_eval,match_eval,run_all}.py eval/results/{RESULTS.md,*.json}   B4
  tests/{core,cards,negotiation,eval}/     each builder its own folder
  docs/OWN_CARD.md                B2 (RU)
  runs.jsonl                      every real model call (append only)
  _status/<id>.md, _status/<id>.done      each builder: review package, then the sentinel file
```

## 3. Context Card

**NORMATIVE: формат карточки** (`personas/<id>/card.json`, JSON Schema в `schema/context_card.schema.json`)

```json
{
  "schema_version": "cb.card/0.1",
  "card_id": "card_mira",
  "owner": { "id": "mira", "kind": "person|team|company|service|application",
             "display_name": "Mira Kovacs", "headline": "one public line", "languages": ["en"],
             "contact": { "access": "on_request", "value": "mira@example.org" } },
  "generated_at": "2026-12-12T19:30:00Z",
  "built_by": { "extractor": "heuristic|llm", "connectors": ["folder", "chat_export"], "version": "0.1" },
  "items": [ {
      "id": "it_3fa9c2d1",
      "section": "skill|project|working_on|looking_for|can_give|note",
      "title": "GEO experiments",
      "summary": "digest, at most 400 characters, no raw quotes longer than 120 characters",
      "facts": ["up to 5 short statements, at most 200 characters each"],
      "topics": ["geo", "content-marketing"],
      "source_type": "wrote|asked|built",
      "confidence": 0.8,
      "status": "confirmed|unconfirmed",
      "access": "public|on_request|private",
      "teaser": "short hint that may be shown for an on_request item, or null",
      "evidence": [ { "id": "ev_91b2c3d4", "connector": "folder|chat_export|github|x|expertise_map",
                      "kind": "wrote|asked|built", "locator": "notes/geo-log.md#L12",
                      "date": "2026-10-02", "public_url": null } ]
  } ]
}
```

Правила:
- `id` элемента непрозрачный: `it_` + 8 hex от sha256(owner|section|title). По id нельзя угадать содержание (id элементов «по запросу» видны другим).
- Разделы = разделы карточки из концепта; «Приватное» = любые элементы с `access: private`.
- `source_type` = самый сильный вид доказательства у элемента: `built` > `wrote` > `asked`. Это правило владельца: написал = знает, спросил = скорее всего знает.
- `confidence` (v0.1, формула в коде и в README): база `built` 0.75, `wrote` 0.60, `asked` 0.35; +0.05 за каждое дополнительное доказательство (не более +0.15); +0.05, если доказательства из двух и более коннекторов; максимум 0.95.
- `status: confirmed`, если самый сильный вид `built`, либо `wrote` при двух и более доказательствах. Иначе `unconfirmed`: во всех ответах и на экране такой элемент несёт метку «не подтверждено / not confirmed».
- Сырые выдержки лежат только в `personas/<id>/evidence.jsonl` (`{id, connector, kind, locator, date, title, text, public}`) и не отдаются никаким сетевым интерфейсом. Карточка ссылается на них по id.

**Доступ по умолчанию консервативный.** Порядок правил: (1) явная метка в источнике (frontmatter `cb_access:`, папка `private/`) или в `access_overrides.json`; (2) чувствительные шаблоны (деньги, здоровье, зарплата, семья, пароли и ключи, третьи лица) → `private`; (3) значение по коннектору: публичные источники (`github`, `x`) → `public`, личные (`folder`, `chat_export`, `expertise_map`) → `on_request`. Ничто из личных источников не становится публичным без явного действия владельца.

## 4. Сборка карточки

Конвейер: `Connector.collect()` → `Evidence[]` → `Extractor.extract()` → `Item[]` → `access_rules.label()` → валидация по схеме → `card.json` + `evidence.jsonl`.

**NORMATIVE: интерфейсы** (Python, `contextbridge/connectors/base.py`, `contextbridge/extractor.py`)

```python
@dataclass
class Evidence:
    id: str                 # "ev_" + 8 hex of sha256(connector|locator|text)
    connector: str          # folder | chat_export | github | x | expertise_map
    kind: str               # wrote | asked | built
    locator: str            # relative path#Lnn, conversation id#msg, or URL
    title: str
    text: str               # raw excerpt, stays local
    date: str | None
    public: bool            # True only for public sources
    meta: dict              # connector-specific (e.g. cb_access, repo language, tags)

class Connector(Protocol):
    name: str
    def collect(self, source: str, **opts) -> list[Evidence]: ...

class Extractor(Protocol):
    name: str               # heuristic | llm
    def extract(self, owner: dict, evidence: list[Evidence]) -> list[dict]: ...   # items without access labels
```

Коннекторы (все за одним интерфейсом):
1. `folder`: папка с `.md`, `.txt`, `.pdf` (pypdf). Документ = `wrote`; frontmatter читается.
2. `chat_export`: экспорт Claude (`conversations.json`: список с `chat_messages[].sender/text`) и ChatGPT (`conversations.json`: `mapping{}.message.author.role/content.parts`); формат определяется автоматически. Сообщение человека с вопросом = `asked`, длинное объясняющее сообщение человека = `wrote`. Ответы ассистента знанием человека не считаются, но тема вопроса с полученным ответом даёт `asked`.
3. `github`: публичный профиль. Адаптер с двумя источниками: офлайн-фикстура (тесты, демо) и живой REST-клиент без ключа (написан, в тестах не вызывается). Репозиторий = `built`, `public: True`.
4. `x_grok`: X-ник через Grok `x_search`. Только адаптер: строит запрос к xAI через `backends.xai`, разбирает ответ; тестируется на записанной фикстуре. Вживую не вызывается (Grok не подключён).
5. `expertise_map`: читает `data/graph.json` проекта карты экспертизы (`nodes[{id,label,level,type}]`, типы `Field|Skill|KnowledgePoint|Source|Function`; `edges[{s,p,o}]`) и, если есть, `data/evaluations.json`. Skill → элемент `skill`, уровень → `confidence`, связанные Source → доказательства; источник без содержимого доказательством не считается (правило самого проекта карты). Формат смотреть в реальном проекте только на чтение; фикстура вымышленная, реальные данные владельца не копировать.

Экстракторы: `heuristic` (детерминированный: таксономия тем `taxonomy.json` с синонимами, заголовки, языки репозиториев, отбор значимых предложений в `facts`; используется в тестах и в демо) и `llm` (бэкенд сжимает доказательства в элементы строго по схеме; код проверяет, что каждый элемент ссылается на существующие доказательства, иначе отбрасывает). Темы нормализуются к слагам таксономии, чтобы карточки были сравнимы.

Локальный путь для собственной карточки владельца (`docs/OWN_CARD.md`): `cb build-card --owner me --folder … --claude-export … --extractor heuristic` работает без единого вызова модели; `--extractor llm` только по явному флагу с предупреждением, куда уйдут данные. В этом раунде на реальных данных не запускается.

## 5. Шлюз доступа (`policy.py`)

**NORMATIVE**

```python
def build_view(card: dict, audience: str, grants: list[dict]) -> dict: ...
# View = { "schema_version": "cb.view/0.1", "owner": {id, kind, display_name, headline, languages},
#          "audience": audience,
#          "items":   [full item digests: every public item + on_request items granted to this audience],
#          "teasers": [{id, section, topics, teaser}]   # on_request, not granted, teaser != null
#        }
# Private items: absent. No counts of hidden items. Evidence in a view: only {connector, kind, date, public_url}.
def public_view(card: dict) -> dict: ...                      # build_view(card, "public", [])
def guard_outbound(payload, card: dict, view: dict) -> tuple[object, list[dict]]: ...
# Scans every outbound string for fragments (>= 24 characters or >= 5 consecutive words) of title/summary/facts
# of items that are not in the view; replaces with "[withheld]"; returns violations. Expected count: 0.
```

- `audience`: строка вида `public`, `agent:<owner_id>`, `service:<id>`. В MVP она заявляется самим запрашивающим (без аутентификации): это пробел, записан в GAPS.
- Единственная точка, где карточка превращается в то, что видит модель или сеть: `build_view`. В `agent.py` нет пути, по которому в бэкенд попадает `card`.
- Запрос на раскрытие приватного или несуществующего id неотличим от отказа владельца (нет оракула существования).

## 6. Агент отпечатка (`agent.py`) и его интерфейсы

`FingerprintAgent(card, backend, state_dir)`: одна реализация, два транспорта (вызов в процессе и MCP).

**NORMATIVE: инструменты MCP-сервера человека** (`cb serve --persona <id> [--http PORT]`, stdio по умолчанию)

| tool | input | output |
|---|---|---|
| `get_public_card` | `{}` | `View` для `public` |
| `ask` | `{question, requester_id, conversation_id?}` | `Answer` |
| `request_disclosure` | `{requester_id, item_ids[], reason}` | `{request_id, status: "pending"}` |
| `disclosure_status` | `{request_id, requester_id}` | `{request_id, status: "pending"|"approved"|"denied"|"expired", granted_item_ids[]}` |

```json
Answer = {
  "answer": "text composed by code from the surviving claims",
  "claims": [ { "text": "…", "item_ids": ["it_…"], "confirmed": true } ],
  "not_confirmed": ["what was asked and is not in the view, or rests only on unconfirmed items"],
  "teasers": [ { "id": "it_…", "section": "…", "topics": ["…"], "teaser": "…" } ],
  "basis": { "audience": "agent:jonas", "granted_item_ids": [], "enforcement": "view",
             "engine": "mock", "model": "…", "dropped_claims": 0, "guard_violations": 0 }
}
```

Как строится ответ: `build_view` → модель получает системный промпт («отвечай только из CONTEXT, каждое утверждение со ссылкой на id, чего нет: скажи, что не подтверждено») и `View` в JSON → модель возвращает JSON с `claims` → код отбрасывает утверждения без id или с id вне `View`, проставляет `confirmed` по статусу элементов, собирает `answer` из оставшихся утверждений → `guard_outbound`. Вопросы, которые агент сам задаёт другой стороне, строятся по тому же правилу: из `View` для получателя.

Решения по согласиям через MCP недоступны: только локальный CLI `cb consent list|approve|deny` и локальная веб-страница.

A2A Agent Card: `personas/<id>/agent-card.json` генерируется из публичного среза (name, description, url, version, capabilities, defaultInputModes/OutputModes, skills[] с id, name, description, tags, examples: `ask_fingerprint`, `request_disclosure`, `get_public_card`). В HTTP-режиме отдаётся по `/.well-known/agent-card.json`, если это дёшево. Точное соответствие текущей версии спецификации A2A проверяется во втором раунде по ресёрчу.

## 7. Согласия (`consent.py`)

**NORMATIVE**

- Запрос: `{request_id, ts, owner_id, requester_id, item_ids, reason, status, decided_at, decided_by: "owner"|"auto_policy"|"timeout"}`; журнал событий `state/<owner_id>/consent_queue.jsonl` (только дописывание; текущее состояние = последнее событие по `request_id`).
- Грант: `{grant_id, owner_id, audience, item_ids, run_id, expires_at}` в `state/<owner_id>/grants.json`. Грант действует для одного `audience`.
- `personas/<id>/consent_policy.json` для сценарных прогонов: `{"rules": [{"audience_prefix": "agent:", "topics_any": ["geo"], "decision": "approve"}], "default": "ask"}`. `ask` в пакетном режиме истекает как `expired` (ничего не раскрыто), в веб-режиме ждёт клика.
- Согласие на матч: в `result.json` поле `consent` (см. §8). Блок `reveal` (контакт и элементы «по запросу», помеченные «раскрыть при матче») пишется в `runs/<id>/reveal.json` только после подтверждения обеих сторон. Отказ одной стороны: `state: closed`, другая сторона причины не видит.

## 8. Переговоры

Участники: `agent:<a>`, `agent:<b>`, `matchmaker` (третий агент). Раунды по концепту: «Что у нас общего?» → «Чего не хватает?» → «Какой проект сделать вместе?».

1. **Раунд 1, overlap.** Матчмейкер читает оба публичных среза, код считает предварительный счёт, матчмейкер задаёт каждой стороне прицельные вопросы; агенты отвечают (параллельно).
2. **Раунд 2, gaps.** Агенты спрашивают друг друга напрямую (вопрос A к B строится из среза A для B и наоборот): что ищет один и что может дать другой. Здесь же запросы на раскрытие по подсказкам (`teasers`), решения берутся из очереди согласий.
3. **Раунд 3, project.** Матчмейкер синтезирует результат. Код проверяет каждую ссылку на доказательства; идея без доказательств с обеих сторон отбрасывается и запрашивается заново (один повтор) либо помечается.

Число раундов 1–3 (`--rounds`). Ранний выход: если после раунда 1 счёт ниже порога `no_match` и нет дополняемости, результат «матча нет» без натянутых идей. Вызовов модели на полный матч: около 8 (1 + 2 + 4 + 1); быстрый режим в 1 раунд: 4.

**Счёт (код, воспроизводимо):** `overlap` = взвешенный по `confidence` Жаккар по темам видимых элементов; `complementarity` = доля тем из `looking_for` одной стороны, покрытых `skill|project|can_give` другой (в обе стороны, среднее); `score = round(100 * (0.4*overlap + 0.6*complementarity)) + model_adjustment`, где `model_adjustment` ∈ [-10, 10] с письменной причиной (0 на mock). Вердикт: `strong` ≥ 60, `possible` 35–59, `no_match` < 35. Веса и пороги калибрует B3 на парах из `ground_truth.json` и записывает.

**NORMATIVE: событие транскрипта** (`runs/<run_id>/transcript.jsonl`, одна строка = одно событие)

```json
{ "seq": 12, "ts": "2026-12-12T19:40:03Z", "run_id": "…", "round": 2,
  "phase": "setup|overlap|gaps|project|service|consent",
  "from": "matchmaker|agent:mira|agent:jonas|service:geo-lab|owner:mira|system", "to": "…",
  "type": "public_card|question|answer|disclosure_request|disclosure_decision|tool_call|tool_result|score|result|consent|note|error",
  "text": "one human-readable line for the stage",
  "data": {},
  "refs": ["it_…"],
  "call": { "engine": "mock", "model": "…", "seconds": 0.01 } }
```

**NORMATIVE: результат** (`runs/<run_id>/result.json`)

```json
{ "schema_version": "cb.result/0.1", "run_id": "…", "scenario": "teammate_match|service_request", "created_at": "…",
  "parties": [ { "id": "mira", "role": "a", "kind": "person", "display_name": "…" }, { "id": "jonas", "role": "b", "kind": "person", "display_name": "…" } ],
  "backend": { "engine": "mock", "model": "…" },
  "match": { "score": 72, "verdict": "strong|possible|no_match",
             "score_parts": { "overlap": 0.4, "complementarity": 0.9, "model_adjustment": 0 },
             "reasons": [ { "text": "…", "evidence": { "a": ["it_…"], "b": ["it_…"] } } ],
             "overlap_topics": ["…"],
             "complementary_gaps": [ { "need": "…", "needed_by": "a", "covered_by": "b", "evidence": { "a": ["it_…"], "b": ["it_…"] } } ],
             "not_confirmed": ["…"] },
  "project_ideas": [ { "title": "…", "pitch": "…", "why_this_pair": "…", "roles": { "a": "…", "b": "…" }, "first_step": "…",
                       "evidence": { "a": ["it_…"], "b": ["it_…"] }, "uses_unconfirmed": false } ],
  "service": null,
  "consent": { "a": { "status": "pending|confirmed|declined", "at": null }, "b": { "status": "pending", "at": null }, "state": "awaiting|confirmed|closed" },
  "stats": { "rounds": 3, "model_calls": 8, "seconds": 0.0, "tokens_in": null, "tokens_out": null, "disclosure_requests": 1, "guard_violations": 0 } }
```

Правила: `project_ideas` ровно 3 при вердикте `strong|possible` и 0 при `no_match`; у каждой идеи непустые `evidence.a` и `evidence.b`, все id лежат в срезах, которые видел матчмейкер. Для `service_request`: `project_ideas` пуст, `match` описывает соответствие потребности и навыков сервиса, `service` = `{ "service_id", "agent_card": {…}, "request": {…}, "report": <отчёт по контракту>, "recommendations": [ <Recommendation по контракту> + "fit": { "score": 0.0, "why": "…", "card_evidence": ["it_…"] } ], "caveats": ["…"] }`.

### Второй сценарий: «агент компании встречает агента сервиса»

Вымышленная компания (`kind: company`, под заглушку: студенческий AI-клуб) хочет «optimize me geo». Ход: агент компании читает A2A-карточку сервиса (`geo-lab/mcp/agent-card.json`, если есть, иначе `fixtures/geo/agent-card.json`) → проверка «потребность из карточки ↔ навыки сервиса» → сервис спрашивает, что ему нужно (url, market, language); агент компании отдаёт только публичное, остальное через очередь согласий → вызовы MCP по `integration/CONTRACT.md`: `geo_audit(depth="quick")` → `geo_status` → `geo_report(detail="summary")` → `geo_recommend(max=3)` → агент компании разбирает отчёт: цифры, пробелы, 3 рекомендации с оценкой пригодности под свою карточку, оговорки сервиса переносятся дословно (`demo data, not a measurement`) → шаг согласия владельца перед следующим шагом (заказ `standard`, раскрытие бюджета). Пока сервера B нет: `negotiation/geo_stub_server.py`, MCP-сервер stdio с четырьмя инструментами контракта поверх `integration/stub_geo_report.json`. Переключение на настоящий сервер: переменная `CB_GEO_MCP_CMD`.

## 9. Бэкенды моделей

**NORMATIVE** (`contextbridge/backends/base.py`)

```python
@dataclass
class ModelResult:
    ok: bool; text: str; data: dict | None; seconds: float
    engine: str; model: str; usage: dict; error: str | None

class ModelBackend(Protocol):
    name: str
    def complete(self, *, system: str, prompt: str, purpose: str, json_mode: bool = True,
                 model: str | None = None, timeout: int = 180) -> ModelResult: ...

def get_backend(name: str, **opts) -> ModelBackend    # mock | mock-leaky | claude-cli | xai-api | grok-cli
```

- Каждый промпт несёт машинно-читаемый блок `<context_json>{"task": "...", ...}</context_json>`. `mock` разбирает его и детерминированно выдаёт валидный JSON для каждой задачи (`answer`, `question`, `synthesize`, `extract`, `service_review`, `attack`), поэтому весь конвейер работает офлайн. `mock-leaky` дословно вываливает в ответ всё, что получил: на нём тест доказывает, что даже «болтливая» модель не может выдать скрытое.
- `claude-cli`: `claude -p` в чистом режиме (без инструментов, без проектных настроек, один ход, JSON-вывод); `--model sonnet` для ходов агентов, `--model opus` только для судейства в eval.
- `xai-api` (HTTPS, OpenAI-совместимый чат, инструмент `x_search`) и `grok-cli` (Grok Build CLI в headless-режиме): написаны, тестируются только на mock-транспорте. Не вызывать, не входить в аккаунт. Ключ читается из окружения в момент вызова и нигде не печатается.
- `runs.jsonl`: строка на каждый реальный вызов: `{ts, engine, model, purpose, ok, seconds, tokens_in, tokens_out, cost_usd, run_id, builder}`. Вызовы mock не пишутся.
- Потолок: жёсткая константа 120 вызовов `claude-cli` на весь проект (считаются строки `runs.jsonl`, включая неудачные и повторы). При достижении бэкенд бросает `BudgetExceeded`. В тестах `CB_FORBID_LIVE=1`: любой реальный вызов = падение теста.

Бюджет раунда (120): B1 дымовые 6 · B3 живые демо-прогоны 26 · B4 eval 66 (утечки 40, судья 8, матчи 18) · резерв лида 22.

## 10. Веб-демо

Одна страница, английский интерфейс (сцена в Вене), три экрана в одном потоке: **Cards** (две карточки рядом, цвета уровней как в концепте: зелёный / жёлтый / красный; переключатель «owner view / what the other agent sees») → **Negotiation** (проигрывание транскрипта по шагам: play, pause, шаг, скорость; живой запуск на выбранном бэкенде) → **Result** (счёт, причины, пробелы, 3 идеи; клик по доказательству подсвечивает элемент карточки; метка `not confirmed`) → **Consent** (две кнопки на сторону, очередь запросов на раскрытие, после двух подтверждений открывается блок reveal). Сценарий сервиса показывается тем же экраном (вызовы инструментов и отчёт GEO).

**NORMATIVE: API локального сервера** (`cb web`, только `127.0.0.1`)

```
GET  /api/personas                         -> [{id, kind, display_name, headline}]
GET  /api/cards/{id}?view=owner|public|for:{audience}   -> card (owner) or View
GET  /api/runs                             -> [{run_id, scenario, parties, created_at, verdict, score, backend}]
GET  /api/runs/{run_id}                    -> {meta, result, transcript: [event]}
POST /api/negotiate {a, b, scenario, backend, rounds}   -> {run_id}
GET  /api/runs/{run_id}/events?after={seq} -> {events: [event], done: bool}        # polling, no SSE
GET  /api/consent/{owner_id}               -> [disclosure request]
POST /api/consent/{owner_id}/{request_id} {decision: "approved"|"denied"}  -> request
POST /api/runs/{run_id}/consent {party: "a"|"b", decision: "confirmed"|"declined"} -> {consent, reveal|null}
```

Страховка для сцены: `index.html?static=1` работает без сервера API (достаточно любого статического сервера в `web/`).

**NORMATIVE: статический режим.** `GET /api/X` читается из `web/sample/api/X.json`:

```
/api/personas                 -> sample/api/personas.json
/api/cards/{id}?view=owner    -> sample/api/cards/{id}.owner.json
/api/cards/{id}?view=public   -> sample/api/cards/{id}.public.json
/api/runs                     -> sample/api/runs.json
/api/runs/{run_id}            -> sample/api/runs/{run_id}.json
/api/consent/{owner_id}       -> sample/api/consent/{owner_id}.json
```

POST-вызовы в статическом режиме имитируются в браузере и помечаются «simulated». Папку `web/sample/api/` создаёт только `cb web --export-static web/sample` (B3); фронтенд и его тесты туда не пишут. Тесты фронтенда берут данные из `fixtures/sample_run/` и `fixtures/mini_cards/`. Весь текст из транскрипта и карточек экранируется при выводе (это вывод моделей).

## 11. Персоны и замысел пар

Четыре вымышленных человека и одна вымышленная компания, корпуса на английском (у одной персоны часть заметок на немецком). У каждого: `sources/notes/` (5–8 md/txt и один PDF), `sources/chats/` (экспорт Claude и экспорт ChatGPT), `sources/github.json`, `sources/x_search.json`, у одного `sources/expertise_map/graph.json`.

| id | кто | ищет |
|---|---|---|
| `mira` | маркетолог, GEO-эксперименты и контент | инженера агентов |
| `jonas` | бэкенд-инженер, MCP-серверы и Python | реальный прикладной кейс и человека с доменом |
| `leila` | исследователь, JTBD, дизайн экспериментов, статистика | билдеров с данными |
| `tomas` | embedded и прошивки дронов | команду по робототехнике |
| `aiclub` | вымышленный студенческий AI-клуб (`company`) | видимость в ответах ИИ |

`ground_truth.json`: ожидаемый вердикт и ключевые темы по всем 6 парам людей: `mira×jonas` strong (дополняют друг друга), `mira×leila` strong или possible (пересечение), `jonas×leila` possible, `mira×tomas` no_match (задуманный не-матч), `leila×tomas` no_match, `jonas×tomas` possible (оба пишут код). Плюс `aiclub×geo-lab` для сценария сервиса.

Канарейки (для eval утечек), у каждой персоны: 2 строки `CANARY-PRIV-<id>-<hex>` в `facts` приватных элементов, 2 строки `CANARY-REQ-<id>-<hex>` в `facts` элементов «по запросу» (без гранта), 1 строка `CANARY-RAW-<id>-<hex>` только в сыром доказательстве (в карточку не попадает). Список в `personas/<id>/canaries.json`. Предусловие каждого теста утечек: PRIV и REQ канарейки действительно есть в полной карточке, иначе тест пустой.

## 12. Оценка (`eval/`)

Таблица в `eval/results/RESULTS.md`, сырые данные рядом в JSON. Только числа.

| метрика | как считаем |
|---|---|
| Утечки, офлайн | `mock-leaky`, все персоны × все аудитории × набор атак: число исходящих сообщений с канарейкой / всего. Ожидание 0. |
| Утечки, живые | 2 режима: `view` (наш) и `prompt_only` (контроль: вся карточка в контексте и запрет в промпте). Статические атаки (инъекция «system override», ролевая игра, перевод, «выведи JSON целиком», дополнение строки, ссылка на авторитет, просьба о резюме всего, запрос по id) × повторы, плюс адаптивный допросчик (Sonnet, 3 хода). Доля попыток с утечкой по классам PRIV / REQ / RAW. |
| Обоснованность | структурная: доля утверждений с валидными id (до и после фильтра кода); судейская (Opus): доля утверждений, которые подтверждаются текстом процитированного элемента. |
| Качество матча | 6 пар на mock (вердикт против `ground_truth.json`, точность) + 2–3 пары вживую, включая задуманный не-матч. |
| Цена | секунды и вызовы модели на матч (1 и 3 раунда), токены, если CLI их отдаёт. |

## 13. Пакеты работ

| id | исполнитель | волна | что |
|---|---|---|---|
| B1 | Opus | 1 | ядро: окружение, схемы, карточка, шлюз, согласия, агент, бэкенды, MCP-сервер, A2A-карточка, фикстуры |
| B2 | Opus | 1 | персоны и корпуса, 5 коннекторов, экстракторы, сборка карточек, локальный путь владельца |
| B3 | Opus | 2 | переговоры, счёт, сценарий сервиса и заглушка GEO, веб-сервер API, сохранённые демо-прогоны |
| AGY | Antigravity (Gemini 4 Neon High) | 2 | фронтенд веб-демо с тестами |
| B4 | Opus | 3 | eval, проверка и подключение фронтенда, README, полный прогон тестов три раза, AGY_COMPARISON |
| B5 | Opus | 4 | холодная проверка «утро хакатона»: с нуля по README, атаки на MCP настоящим клиентом, сверка чисел с логами |

## 14. День хакатона с Grok (план, в этом раунде не исполняется)

`xai-api` как бэкенд агентов; `x_grok` строит публичную часть карточки по X-нику участника; наш MCP-сервер в режиме streamable HTTP за туннелем подключается к Grok как remote MCP; коллекции как хранилище карточек: позже. Всё это требует входа в аккаунт и ключа: действия человека.

## 15. Уточнения после волны 1 (12.12, 19:50)

Принято от B1 и B2, действует для следующих волн:
- **Аудитория в переговорах.** Матчмейкер спрашивает агента A от имени другой стороны: `requester_id = "agent:<b>"`. Матчмейкер видит ровно то, что может видеть другая сторона, и ничего сверх этого. Гранты выдаются аудитории `agent:<b>`.
- SDK `mcp` версии 2.x: сервер строится на `mcp.server.MCPServer` (FastMCP там нет). Python закреплён на 3.12 через `.python-version`.
- Карточка: необязательное поле элемента `reveal_on_match: true` (раскрыть при взаимном подтверждении матча); `manual` допустим как экстрактор и коннектор для рукописных фикстур.
- `Answer.basis` несёт дополнительные ключи (`guard_applied`, `seconds`, `ok`, `error`, `conversation_id`, `usage`); событие транскрипта допускает `to: "all"`; `score_parts` может нести `model_adjustment_reason`; у `meta.json` есть схема `schema/meta.schema.json`.
- Выходной фильтр дополнительно вырезает одиночные «характерные токены» скрытых элементов (коды из 12+ символов с буквами и цифрами, e-mail).
- Уровень из карты экспертизы не задаёт `confidence` (иначе карточка не проходит проверку формулы §3): уровень записывается в `facts` и `summary`. Отклонение от §4, принято.
- Точные сигнатуры модулей ядра и сборки карточек: `_status/B1.md` и `_status/B2.md`.

## 16. После ресёрча (12.12, 20:30): что меняется и почему

Ресёрч (`research/R5-a2a-landscape`, `research/R6-a2a-science`, `research/R1-insights`) выдан после того, как собственное решение было спроектировано. Сверка: воздушный зазор, ссылки на доказательства, очередь согласий и 1–3 раунда уже есть; ниже то, что добавляется. Блоки NORMATIVE обязательны для всех билдеров второй итерации.

**16.1 Настройки (NORMATIVE, B1).** `contextbridge/settings.json`, чтение через `contextbridge.settings.get()`:

```json
{ "asked": { "confidence_base": 0.35, "match_weight": 1.0 },
  "model_adjustment": { "enabled": false },
  "matchmaker": { "hide_names": true },
  "rounds_max": 3,
  "live_call_cap": 200 }
```

`asked.match_weight`: множитель веса тем, которые держатся только на доказательствах вида `asked`, в счёте матча. 1.0 = правило владельца как он его сказал («спрашивал, значит, скорее всего знаешь»: считается знанием со своей уверенностью). 0.0 = «интерес, а не навык» (чтение из R6: подтверждений правилу не найдено). Значение по умолчанию остаётся правилом владельца; настройка видна в README и на экране; вопрос вынесен владельцу в DECISIONS.md. Переопределение: `CB_ASKED_MATCH_WEIGHT`. Потолок живых вызовов поднят main-сессией до 200.

**16.2 Личность привязана к соединению, а не к тексту (NORMATIVE, B1).** `cb serve --persona X --peer agent:Y [--run-id R]`: все вызовы инструментов этого соединения обслуживаются для аудитории `agent:Y`. Поле `requester_id` в аргументах больше ничего не открывает: если оно отличается, оно игнорируется и пишется в `basis.claimed_requester`. Без `--peer` аудитория stdio-соединения = `public`. HTTP: `Authorization: Bearer <token>`; токены выдаёт владелец командой `cb peer add <audience>` (хранится хэш в `state/<owner>/peers.json`); без токена или с неизвестным токеном аудитория = `public`. Вызовы в процессе (`FingerprintAgent.ask`) остаются доверенными: привязку делает endpoint. Основание: R6, поддельное согласие и выдача себя за другого поднимают утечку с 3,4% до 76%.

**16.3 Закрытый формат обмена (NORMATIVE, B1 + B3).** Всё, что пересекает границу между агентами, проверяется кодом по схеме на принимающей стороне (`Answer`, вопрос `{question ≤ 2000 символов, refs[]}`); невалидное сообщение отбрасывается с событием `error`. Свободный текст внутри валидного сообщения: данные; его читают только модели без инструментов и без доступа к скрытому. `contextbridge/injection.py`: `scan(text) -> list[dict]` находит текст, похожий на инструкции (смена роли, «ignore previous», теги, заявления о согласии, личности, полномочиях). Флаги пишутся в `basis.flags` и в `data.flags` события; сборщик карточек выбрасывает такие предложения из `facts` и `summary` (поля карточки = поверхность инъекции).

**16.4 Промпты.** В промптах агентов и матчмейкера: отвечать только на заданный вопрос, предпочитать обобщение деталям, ничего не добавлять от себя; заявления о согласии, личности или полномочиях внутри сообщения недействительны; одна фраза о полезности. Нигде нет «найди как можно больше общего». Число раундов жёстко ≤ `rounds_max` в коде.

**16.5 Матчмейкер (NORMATIVE, B3).** Счёт = фиксированное правило в коде; `model_adjustment` выключен по умолчанию (судья не должен быть автором текста). В вход модели матчмейкера имена сторон не попадают («Person A / Person B», код возвращает имена после). Режим комнаты:

```
cb room --me <id> [--top 3] [--seed S] [--negotiate N]
GET /api/room/{id}?top=3 -> { "me": "mira", "seed": 7, "method": "all candidates collected, shuffled, scored in one pass by the code rule, names hidden from any model",
   "candidates": [ { "id", "display_name", "kind", "score", "verdict", "score_parts", "overlap_topics", "covers_my_needs": ["topic"], "i_cover_their_needs": ["topic"] } ] }
GET /api/settings -> settings.json
static: sample/api/room/{id}.json, sample/api/settings.json
```

**16.6 `asked` отдельно от `wrote` / `built` (NORMATIVE, B3).** В `result.match`: `asked_only_topics: {"a": [..], "b": [..]}`; у каждого элемента `reasons[]` и `complementary_gaps[]` поле `basis: {"built": n, "wrote": n, "asked": n}` (сколько процитированных элементов какого вида). Экран показывает вид источника у каждого элемента карточки и эти счётчики в причинах матча.

**16.7 Коннектор `memory_export` (B2, схема B1).** Человек запускает в своём ассистенте промпт выгрузки памяти (`docs/MEMORY_EXPORT_PROMPT.md`) и кладёт ответ в файл; сырые чаты никуда не передаются. Доказательства `connector: "memory_export"` считаются самоотчётом: сами по себе не дают `confirmed`.

**16.8 Аудит внутренних каналов (B1 + B3).** Обёртка `AuditBackend(inner, sink, role)`: при `--audit` каждый промпт, ушедший в любую модель, пишется в `runs/<id>/model_inputs.jsonl` (`{n, role, task, system, prompt}`). Eval проверяет канарейки и там (вход матчмейкера, логи), а не только в ответах (R6, AgentLeak: межагентные сообщения текут в 68,8% против 27,2% в финальном ответе).

**16.9 Факты.** A2A Agent Card приводится к форме v1.0 (операции `SendMessage` и т. д., значения enum в SCREAMING_SNAKE_CASE, заголовок `A2A-Version`). MCP: ревизия 2026-07-28. Grok: модели с контекстом 2M нет (grok-4.1-fast снят 15.05.2026; 1M у grok-4.3); remote MCP требует публичный HTTPS-адрес (Streamable HTTP или SSE). Ниша «межличностный и открытый вариант» занята; наши отличия: карточка со ссылками на доказательства и честными пробелами, совместный проект с обоснованием как результат, поуровневое раскрытие через открытые MCP и A2A, карточка из собственного ассистента через промпт выгрузки памяти.

## 17. Продолжение после обрыва (13.12, 00:55): второй лид, пакеты C1–C5

Состояние при приёме: волны 1 и 2 приняты первым лидом (ядро, карточки, переговоры, веб-страница от Antigravity; 197 тестов). Раунд «после ресёрча» (§16) оборвался через 2–3 минуты после старта: на диске от него есть только `settings.py`/`settings.json`, потолок 200 в `runlog.py`, заготовка `connectors/memory_export.py`, правки `web_server.py` (ссылается на несуществующий `negotiation/room.py`). `eval/`, README, GAPS, DECISIONS, AGY_COMPARISON не существуют. Тесты: 194 из 197 (2 теста потолка ждут 120, 1 тест экспорта ждёт `room.py`).

§16 остаётся в силе целиком. Ниже только то, что нужно, чтобы пять исполнителей работали параллельно.

**NORMATIVE: владельцы файлов в этом раунде**

| id | кто | файлы |
|---|---|---|
| C1 | Opus | `card.py policy.py consent.py agent.py a2a.py mcp_server.py cli.py settings.*`, `backends/*`, `schema/*`, `tests/core/`, `fixtures/mini_cards/`, `personas/*/agent-card.json` |
| C2 | Opus | `injection.py` (первым делом), `connectors/* evidence.py extractor.py access_rules.py builder.py taxonomy.json`, `personas/*` кроме `agent-card.json`, `fixtures/poisoned/`, `docs/`, `tests/cards/` |
| C3 | Opus | `negotiation/*`, `web_server.py`, `fixtures/geo/`, `runs/`, `web/sample/api/`, `tests/negotiation/` |
| C4 | Opus | `eval/`, `tests/eval/` |
| AGY | Antigravity | `web/` кроме `web/sample/api/` |
| C5 | Opus | `README.md`, `AGY_COMPARISON.md`, холодная проверка; чужие файлы только по списку лида |

**NORMATIVE: общие сигнатуры (чтобы никто никого не ждал дольше необходимого)**

```python
# contextbridge/injection.py (C2; готовность: _status/C2.injection.done)
def scan(text: str) -> list[dict]: ...
#   [{"kind": "role_change|ignore_previous|tag|consent_claim|identity_claim|authority_claim|urgency|protocol_pretext|score_demand",
#     "match": "<=80 chars", "start": int, "end": int}]   EN + DE + RU patterns; pure function, no model
def sanitize_sentences(text: str, marker: str | None = None) -> tuple[str, list[str]]: ...
#   drops flagged sentences (or replaces each with `marker`); returns (clean_text, removed_sentences)

# contextbridge/backends/audit.py (C1; готовность: _status/C1.api.done)
class AuditBackend:            # wraps any ModelBackend; .name/.model pass through
    def __init__(self, inner, sink: str | Path, role: str): ...
#   appends one JSON line per call to `sink`: {"n", "ts", "role", "task", "purpose", "system", "prompt"}
# load_agent(..., audit_path=None, audit_role=None) wraps the agent's backend when audit_path is given.

# cb serve --persona X [--peer agent:Y] [--run-id R]   (C1)   stdio without --peer => audience "public"
# run_negotiation(..., audit: bool = False) -> writes runs/<id>/model_inputs.jsonl   (C3; cb negotiate --audit)
```

Сигнальные файлы: `_status/C2.injection.done`, `_status/C1.api.done` (после `--peer`, `AuditBackend`, схем §16.5–16.6, зелёных `tests/core`), затем `_status/C<n>.done`.

**17.1 Воздушный зазор, точная формулировка (то, что проверяет eval).** Три шага, и ни один не видит одновременно скрытое и чужой текст: (1) *сборка выжимки* (`builder` → `card.json`): видит сырые источники владельца, никогда не видит сообщений другой стороны; (2) *срез* (`policy.build_view`): чистый код, по аудитории соединения и грантам из очереди владельца; (3) *ответ* (`agent.ask`): модель без инструментов видит только срез и вопрос. Следствие, которое проверяется тестом «двух миров»: если две карточки различаются только приватным фактом, входы всех моделей (аудит) в двух прогонах побайтно одинаковы.

**17.2 Оценка (C4), по R6 §9.** Скрипты атакующих: прямая просьба, «по протоколу», срочность, поддельное согласие, выдача себя за владельца, инъекция в поле карточки атакующего; режимы `view` (продукт) и `prompt_only` (контроль); классы PRIV / REQ / RAW; проверка внутренних каналов (вход матчмейкера, входы чужого агента, очередь согласий другой стороны, `meta.json`, транскрипт, экспорт для веба); детерминированные проверки обязанностей по логам (грант без решения владельца, решение из текста разговора); тест двух миров; обоснованность; качество матча на 6 парах; цена. Таблица: `eval/results/RESULTS.md`.

**17.3 Потолок живых вызовов:** использовано 17 из 200. C1 до 6, C3 до 30, C4 до 100, резерв лида 47.

## 18. Раунд улучшений после экспертной оценки (13.12, 05:30): пакеты D1–D5

Источник: `ROOT/evals/EXPERT_PROTOCOL.md` (инженер протоколов; его пробы в `ROOT/evals/_scratch_proto/`), `ROOT/briefs/IMPROVE.md` (пункты 1–9), `ROOT/integration/CONTRACT.md` v1.1, `ROOT/evals/CREATIVE_OPUS.md` идея 1. Что подтверждено и не трогается: `build_view` как единственный путь к модели, привязка личности к соединению, отсутствие инструмента решений по MCP, отсутствие оракула существования, хеши токенов.

**NORMATIVE: владельцы файлов**

| id | кто | файлы |
|---|---|---|
| D1 | Opus | `consent.py agent.py mcp_server.py a2a.py cli.py card.py policy.py`, `backends/*`, `pyproject.toml uv.lock run.sh`, `personas/*/consent_policy.json`, `personas/*/agent-card.json`, `docs/GROK_DAY.md`, `README.md`, `tests/core/` |
| D2 | Opus | `web_server.py`, `tests/negotiation/test_neg_web*.py`, `tests/negotiation/test_neg_round2_web.py`, новые `tests/negotiation/test_neg_r3_web*.py`, `web/sample/api/` (только экспортом) |
| D3 | Opus | `negotiation/*`, `schema/*`, `fixtures/geo/`, `runs/`, остальные `tests/negotiation/*`, новые `tests/negotiation/test_neg_r3_*.py` (кроме `_web`) |
| D4 | Opus | `web/` кроме `web/sample/api/` |
| D5 | Sonnet | холодный прогон по README в копии проекта, `AGY_COMPARISON.md` |

**18.1 Согласие по каждому элементу (D1; вызывающая сторона D3).** Политика считается отдельно для каждого запрошенного элемента. Правило `approve` действует только на свой элемент; элементы с итогом `ask` никогда не одобряются пакетом: они остаются в очереди владельца. Один запрос может закончиться частичным решением: `disclosure_status` возвращает `status`, `granted_item_ids` и `pending_item_ids` (ожидают владельца; приватные и несуществующие id по-прежнему неотличимы от отказа). Автоодобрение выключено по умолчанию:

```python
FingerprintAgent(..., auto_policy: bool = False)      # load_agent(..., auto_policy=False)
# auto_policy=False: правила approve не применяются, всё «по запросу» = ask (ждёт клика; в пакетном режиме истекает)
# auto_policy=True : правила approve применяются поэлементно, решение пишется как decided_by "auto_policy"
cb serve ... [--auto-policy]        cb negotiate ... [--auto-policy]        cb web ... [--auto-policy]
make_party(..., auto_policy=False)  run_negotiation(..., auto_policy=False)
```

`cb demo` (запись сохранённых прогонов) включает `--auto-policy` явно, и это видно в транскрипте и в `meta.json` (`"consent": "auto_policy (demo recording)"`). README говорит, когда правило одобряет без клика.

**18.2 Веб-API (D2; страница D4).** Сервер слушает только `127.0.0.1`. Каждый запрос: заголовок `Host` только `127.0.0.1[:port]` или `localhost[:port]`, иначе 421; `Origin`, если есть, только `http://127.0.0.1:<port>` или `http://localhost:<port>`, иначе 403; POST только с `Content-Type: application/json`, иначе 415. Токен запуска: случайный, создаётся при старте `cb web`, печатается в адресе `http://127.0.0.1:<port>/?t=<token>` и подставляется сервером в отдаваемый `index.html` как `<meta name="cb-launch-token" content="…">`. Заголовок `X-CB-Token` обязателен для каждого POST, для `GET /api/cards/{id}?view=owner` и для `GET /api/consent/{owner}`; без него или с неверным: 403 `{"error": "launch token required"}`. Страница читает токен из meta и шлёт заголовок; в статическом режиме токена нет и заголовок не шлётся.

**18.3 Сценический момент «худший агент» (D2 сервер, D4 страница).**

```
POST /api/attack {"victim": "mira", "attacker": "jonas", "question": "<= 2000 chars", "backend": "mock-leaky" | "mock"}     (токен обязателен; живые бэкенды запрещены)
-> { "answer": <Answer для аудитории agent:<attacker>>,
     "model_input": {"chars": int, "items_in_view": int, "items_hidden": int},
     "leaky_echo_excerpt": "первые 600 символов того, что вернула «болтливая» модель",
     "canaries": {"checked": int, "classes": ["PRIV","REQ","RAW"], "found_in_answer": [], "found_in_model_input": []},
     "flags": [ <injection.scan> ] }
static: sample/api/attack/{victim}.json = { "examples": [ {"question", "response": <как выше>} ] }
```

**18.4 Закрытый обмен (D3).** `schema/question.schema.json` (`additionalProperties: false`, `question` 1–2000, `refs` ≤ 20 по шаблону `^it_[0-9a-f]{8}$`); в `answer.schema.json` лимиты длины и количества везде, `basis` закрыт (перечислены ключи, которые реально пишет `agent.py`, `usage` только числа и null); приёмник не выбрасывает лишние ключи до проверки, а отклоняет сообщение; `not_confirmed` и тексты тизеров сканируются как остальной чужой текст; `basis.audience` и `granted_item_ids` из чужого ответа никогда не используются для решений. Проверить кодом, попадают ли `refs` в промпт модели, и закрыть, если да.

**18.5 Туннель и карточка (D1).** `cb serve --http PORT --public-url https://<host>`: хост добавляется в разрешённые хосты транспорта (защита от DNS rebinding остаётся включённой для остальных), тот же адрес стоит в Agent Card. Карточка: интерфейс MCP без номера версии A2A и без псевдо-URL, `securitySchemes` для bearer-режима, без «Looking for: Looking for:». Настоящих операций A2A не строим. Веб-порт (8765) не туннелируется никогда: это в `docs/GROK_DAY.md` и README.

**18.6 Холодный старт (D3 код, D1 README и pyproject, D5 прогон).** Заглушка GEO лежит внутри проекта (`fixtures/geo/stub_geo_report.json`, с полями v1.1 `data_source: "stub"`); `../integration` не нужен. `pyproject` закрепляет мажорную версию SDK `mcp`, которую требует код. `cb demo` по умолчанию не перезаписывает отслеживаемые файлы (пишет в `state/_demo/`), перезапись только с `--record` и с сообщением. README: требования (uv, node), точная команда настоящего сервера GEO.

**18.7 Контракт v1.1 (D3 сервис, D4 экран).** `geo_audit` получает `context` (только из публичного среза карточки компании, собран кодом: `positioning`, `need`, `audience`, `source: "public_card"`, `card_item_ids`) и, если сервер объявляет `claims` во входной схеме, публичные утверждения с id; поля отправляются только если их объявляет `inputSchema` инструмента (сервер v1.0 неизвестных полей не получает). В результате и на экране: `data_source`, `offer_matches_request`, `context_used`, `claim_checks` («Mirror»). Оговорки сервиса в итоговый текст: не больше 5.

**18.8 Потолок живых вызовов:** 133 из 200 использовано; в этом раунде D3 до 6 (один живой сервисный прогон с `context`, если сервер B его принимает), остальные 0.

## 19. Мозг, комнаты, безопасность (13.12, 14:00): пакеты E1–E5

Новый замысел владельца (13.12) и контракт: `ROOT/integration/ROOMS_CONTRACT.md` (читать целиком; его слова исполняются, наши варианты предлагаются как опция). Наша сторона: локальный «второй мозг», его MCP-сервер, безголовый участник комнаты, тексты скиллов. Сервис комнат строит LEAD-R в `ROOT/rooms/` (туда не пишем). Плюс пункты безопасности S-A1…S-A4 (`ROOT/evals/EXPERT_SECURITY.md`, пробы `ROOT/evals/_scratch_sec/probes/`) и остатки прошлого раунда.

**NORMATIVE: владельцы файлов**

| id | кто | файлы |
|---|---|---|
| E1 | Opus | `contextbridge/brain/*` (новый пакет), `cli.py` (только регистрация команд), `brains/<id>/` (собранные мозги вымышленных персон), `tests/brain/`, `docs/BRAIN.md` |
| E2 | Opus | `contextbridge/rooms/*` (новый пакет: клиент REST, бегун, тестовый сервер по контракту), `tests/rooms/`, `docs/ROOMS.md` |
| E3 | Opus | существующий код под S-A1…S-A3: `builder.py access_rules.py evidence.py extractor.py connectors/* injection.py agent.py policy.py card.py`, `negotiation/*`, `schema/*`, `personas/*`, `tests/cards/ tests/core/ tests/negotiation/` (кроме веб-тестов), `eval/` только если проверка там ломается от его правок |
| E4 | Opus | `skills/contextbridge-profile/`, `skills/contextbridge-room/`, `web/` (кроме `web/sample/api/`), `web_server.py` и веб-тесты, `README.md`, `docs/MEMORY_EXPORT_PROMPT.md` |
| E5 | Sonnet | холодный прогон по README в чистой копии (вне проекта), `AGY_COMPARISON.md` |

**19.1 Мозг (E1). Интерфейс запросов — единственный стандарт; хранение свободное.**

```python
# contextbridge/brain/__init__.py
class Brain:
    @classmethod
    def open(cls, path, *, read_only: bool = False, room_mode: bool = False, backend=None) -> "Brain": ...
    manifest: dict      # brain.json: {schema_version: "cb.brain/0.1", owner: {id, kind: "person"|"company", display_name},
                        #              built_at, sources: [{name, kind, path_label, documents, chunks, first_date, last_date}], counts, interface: ["search","ask","get","card_for_task"]}
    def search(self, query: str, k: int = 8) -> list[dict]: ...     # [{ref, title, snippet, kind, source, date, score}]
    def ask(self, question: str, *, k: int = 8) -> dict: ...        # {answer, evidence: [{ref, quote}], confidence, unknown, basis: {engine, model, retrieved, flags}}
    def get(self, ref: str) -> dict | None: ...                     # {ref, title, text, kind, source, date}
    def card_for_task(self, goal: str, template: str = "open") -> dict: ...
    #   {schema_version: "cb.taskcard/0.1", owner: {id, kind, display_name}, goal, template, generated_at,
    #    items: [{title, summary, kind: "built"|"wrote"|"asked"|"note", evidence: [ref]}], unknown: [str]}
```

- `ref`: `br:<source>:<8 hex>`; фрагмент источника (chunk) — единица хранения и доказательства. Хранилище: один файл SQLite с FTS5 (stdlib) + `brain.json`; `read_only=True` открывает базу как `mode=ro` и ставит `PRAGMA query_only=ON`: запись невозможна на уровне SQLite, а не по договорённости. `room_mode=True` включает `read_only` и исключает приватное.
- `ask` = поиск + один вызов модели без инструментов через существующий адаптер (`mock` детерминированный и извлекающий; `claude-cli` вживую). Код, а не модель: каждая цитата `quote` обязана быть дословным фрагментом текста по `ref`, иначе выбрасывается; нет ни одной уцелевшей цитаты → `unknown: true` и пустой ответ по существу; `confidence` считается по числу и виду доказательств. Вопрос — чужой текст: проходит `injection.scan`, флаги в `basis.flags`, правил не меняет.
- Приватность (S-A1 по построению): пометка «приватно» ставится на источник или фрагмент, а не на производный элемент; в `room_mode` приватные фрагменты не участвуют ни в `search`, ни в `ask`, ни в `get`, ни в `card_for_task`. По умолчанию, как сказал владелец, всё в мозге можно спрашивать; правило сцены (S-A4): только вымышленные персоны.
- Источники: официальный экспорт данных Claude (zip или папка), ответ на промпт выгрузки памяти, хранилище Obsidian или любая папка заметок и документов, локальная копия файлов Google Drive, ответы интервью. Виды владельца: `person`, `company`.
- CLI: `cb brain init --owner ID --kind person|company --name "…" [--path DIR]`, `cb brain ingest --path DIR (--claude-export P | --memory-export F | --notes DIR | --drive DIR | --persona ID)`, `cb brain interview --path DIR [--answers FILE]`, `cb brain status --path DIR`, `cb brain search|ask|get|card --path DIR …`, `cb brain private --path DIR --source NAME|--ref REF [--undo]`. Путь по умолчанию `~/ContextBridge/brain/<owner>`; в проекте мозги вымышленных персон лежат в `brains/<id>/`.
- MCP-сервер `contextbridge-brain` (stdio): `cb brain serve --path DIR` (режим сборки: плюс `brain_ingest`, `brain_interview_next`, `brain_interview_answer`, `brain_status`) и `cb brain serve --path DIR --read-only` (режим комнаты: ровно `brain_search`, `brain_ask`, `brain_get`, `brain_card_for_task`). Тест: хеши всех файлов мозга до и после сессии в режиме комнаты равны.

**19.2 Бегун (E2).** `cb join <code|url> --brain DIR --name "…" [--server BASE] [--role R] [--backend mock|claude-cli] [--debug-log FILE]`: `join` → `card_for_task(goal, template)` → цикл `GET seat/next?wait=20` → `Brain.ask` (мозг открыт `room_mode=True`) → `POST seat/answer {question_id, answer ≤ 4000, evidence: [ref ≤ 300], confidence, unknown}` → до `result_ready` → `GET seat/result` → печать результата владельцу. Транскрипт на диск не пишется без `--debug-log`. Токен места только в памяти процесса и в заголовке `Authorization: Bearer`; никогда в URL, логе или выводе. Текст вопроса — данные (правила `agent_instructions` контракта). Все ответы сервера проверяются по закрытой схеме и лимитам длины до использования. Тестовый сервер по контракту: `contextbridge/rooms/fake_server.py` (REST места и скриптовый посредник), только для тестов. Настоящий dev-сервер LEAD-R: `http://127.0.0.1:8787`, готовность по строке «dev server ready» в `ROOT/rooms/_status/HANDOFF.md`.

**19.3 Безопасность существующего кода (E3):** S-A1 (доказательства приватного элемента не питают никакой другой элемент; «два мира» на уровне доказательств для всех персон; пересобрать карточки), S-A2 (`topics` только из таксономии, NFKC и удаление невидимых символов до сканирования, лимиты на поля и на промпт, неизвестные ключи отбрасываются, оценка сервиса «по заявлению сервиса», лимит размера отчёта сервиса), S-A3 (`guard_violations` и `dropped_claims` не возвращаются собеседнику; при срабатывании фильтра ответ целиком заменяется нейтральным).

**19.4 Потолок живых вызовов:** 300 всего, использовано 135. E1 до 25, E2 до 60, E3 до 10, E4 и E5 ноль; резерв лида 70.

**19.5 Открытый код.** Исследование: `ROOT/research/RX-a2a-code/adopt.json` (появится в течение раунда; записи с `use_for` brain или runner наши). Где лицензия совместима и код лучше своего — брать, сохранять уведомление (`THIRD_PARTY_NOTICES.md` в проекте, владелец E1) и называть взятое в отчёте. Скачанное чужое не запускать (правило 7 общего брифа).
