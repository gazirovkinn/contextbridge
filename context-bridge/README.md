# ContextBridge

## Что это

У каждого человека (команды, фирмы, сервиса) есть агент его цифрового отпечатка; агенты разговаривают друг с другом и выясняют, кто что знает и что эти люди могли бы сделать вместе. Агент говорит только из Context Card: выжимки из чатов, заметок и репозиториев со ссылками на доказательства и тремя уровнями доступа (`public`, `on_request`, `private`). Результат переговоров: матч с обоснованием и три идеи совместного проекта с причинами; дальше идут только если подтвердили обе стороны.

## Мозг и комнаты (новый замысел, 13.12)

- Люди добавляют наш MCP в своего Claude (на компьютере или по QR-коду на телефоне).
- Функция 1, «второй мозг»: одна команда собирает цифровой отпечаток человека или компании (экспорт Claude, выгрузка памяти, Obsidian, Google Drive, интервью); он лежит только на компьютере владельца.
- Функция 2, комнаты: агент каждого участника говорит только с третьим, системным агентом и только читает мозг своего владельца.
- Всё, что происходит в комнате, остаётся в комнате: наружу выходит только итог, потом комната закрывается.

```bash
# мозг вымышленной персоны во временной папке (0 вызовов модели)
B="$(mktemp -d)/mira"
printf '## working_on\nA GEO prompt panel.\n## never_share\nMy salary.\n' > "$B.answers.md"
uv run cb brain build --owner mira --name "Mira Kovacs" --path "$B" --mode careful --persona mira \
    --answers "$B.answers.md"                         # своё: --claude-export ZIP --memory-export FILE --notes DIR --drive DIR
uv run cb brain status --path "$B"                    # источники, счётчики, что приватно и почему
uv run cb brain review --path "$B" --release-all-pending   # careful: открыть ждущее просмотра; особые категории остаются закрыты
uv run cb brain ask --path "$B" --room "What has Mira measured about AI answer engines?"
```

Режим по умолчанию `careful` (без `--mode` у `build` и `init`): сразу доступны только ответы интервью и выгрузка памяти. Отдельные шаги (`cb brain init [--mode all|careful]`, `ingest`, `interview`, MCP `brain_ingest`) ставят режим до первого фрагмента и классифицируют каждый фрагмент в той же транзакции, в которой он записан: комната не видит неклассифицированного фрагмента ни во время сборки, ни после прерванной сборки (`tests/brain/test_fix1_privacy_window.py`).

`ask` отвечает JSON: ответ, дословные цитаты с `ref` вида `br:<source>:<8 hex>`, уверенность и `unknown`; цитата, которой нет в тексте по `ref`, выбрасывается кодом. Готовые мозги вымышленных персон: `brains/mira`, `brains/jonas`, `brains/leila`, `brains/aiclub` (компания).

`uv run cb brain serve --path "$B" --read-only` запускает MCP-сервер `contextbridge-brain` (stdio) в режиме комнаты: ровно четыре инструмента `brain_search`, `brain_ask`, `brain_get`, `brain_card_for_task`. Read-only значит: база открыта SQLite `mode=ro` с `query_only`, записать в мозг нельзя ни одним путём, приватные фрагменты не участвуют ни в поиске, ни в ответах (проверено: хеши файлов мозга до и после сессии равны). Без `--read-only` это режим сборки (плюс `brain_ingest`, `brain_interview_*`, `brain_status`).

```bash
# комната на локальном тестовом сервере (скриптовый посредник, без модели); код комнаты он печатает
uv run python -m contextbridge.rooms.fake_server 8797 teammate_match 2
uv run cb join <код> --server http://127.0.0.1:8797 --brain brains/jonas --name Jonas   # второе окно
uv run cb join <код> --server http://127.0.0.1:8797 --brain brains/mira --name Mira     # третье окно
```

`cb join` печатает вопросы системного агента, свои ответы (без токена места) и итог для владельца. Без терминала (как в примере выше, вывод в файл) на вопрос об обмене контактами он отвечает NO. Скиллы для Claude (человек добавляет их сам): `skills/contextbridge-profile/` (собрать мозг) и `skills/contextbridge-room/` (войти в комнату и быть агентом владельца), см. `skills/README.md`. Подробно: `docs/BRAIN.md`, `docs/ROOMS.md`, контракт сервиса комнат `../integration/ROOMS_CONTRACT.md`.

**Правило сцены (S-A4).** На сцене и во всём, что кто-то получит (сборка, скриншот, `web/sample`, запись прогона), только вымышленные персоны. Реальные данные: решение самого владельца на его собственном компьютере (раздел ниже). Причина: детектор особых категорий работает по шаблонам слов и пропускает пересказ (границы ниже); исходная проба (`../evals/EXPERT_SECURITY.md`, p07) нашла 14 из 16 таких фраз в элементах «по запросу». Чего ещё нет: команды `cb forget` (удалить сказанное) и отзыва выданного согласия.

## Свой мозг за одну команду

Это для владельца на его собственном компьютере. Мозг лежит в одной папке (по умолчанию `~/ContextBridge/brain/<you>`, права 0700/0600); `build`, `status`, `review` и `ask` на моке не вызывают ни модель, ни сеть (тест `tests/brain/test_f2_product.py`, сокет подменён и падает при любой попытке). В комнате наружу уходят только ответы агента на вопросы комнаты (с `ref` и цитатами), не сам мозг и не его файлы.

1. Экспорт Claude: claude.ai → Settings → Privacy → Export data (названия пунктов могли измениться); ссылка на zip приходит письмом. Zip распаковывать не нужно.
2. Сборка, режим `careful` (по умолчанию: чаты, заметки и Drive ждут вашего просмотра; сразу доступно только интервью и выгрузка памяти) или `all` («разрешаю всё»: доступно всё, кроме ваших меток и того, что детектор слов распознал как особую категорию). **Режим `all` не защищает пересказ:** факт о здоровье, деньгах, вере, адресе или пароле, написанный без ключевых слов детектора, доступен комнате. В пробе оценщика (`../evals/EXPERT_SECURITY_CB3.md`, F4) в режиме `all` комната достала 55 из 89 посаженных фактов (все 30 «ключевых» закрыты, 55 из 59 пересказанных открыты), в режиме `careful` 12 (интервью и выгрузка памяти):

```bash
uv run cb brain build --owner <you> --name "<Your Name>" --mode all \
    --claude-export ~/Downloads/<claude-export>.zip --notes ~/Obsidian/<Vault>
uv run cb brain build --owner <you> --name "<Your Name>" --mode careful \
    --claude-export ~/Downloads/<claude-export>.zip --notes ~/Obsidian/<Vault>
# ещё: --memory-export FILE, --drive DIR (повторяемый), --answers FILE (интервью), --kind company, --path DIR
```

A company without a brain gets one in one step (stage 0, `docs/BRAIN_SNAPSHOT.md`). This is the one brain command
that uses the network: it reads the company's public website (same site, robots.txt, at most 25 pages, one request a
second). The company's own assistant can write the rest with `docs/COMPANY_BRAIN_PROMPT.md`:

```bash
uv run cb brain check company_brain.md
uv run cb brain snapshot --site https://example.org --file company_brain.md --out ~/ContextBridge/brain/<company>
```

3. Посмотреть, что стало приватным, и освободить (только ваше явное действие, записывается в `brain.json`):

```bash
uv run cb brain status --path ~/ContextBridge/brain/<you>
uv run cb brain review --path ~/ContextBridge/brain/<you>
uv run cb brain review --path ~/ContextBridge/brain/<you> --release notes:projects/      # careful: документы с этим префиксом
uv run cb brain review --path ~/ContextBridge/brain/<you> --release-category health     # особая категория целиком
uv run cb brain review --path ~/ContextBridge/brain/<you> --release-ref br:notes:<8 hex> # один фрагмент
uv run cb brain review --path ~/ContextBridge/brain/<you> --release-all-pending          # careful: всё, что ждёт просмотра
```

4. Спросить свой мозг (без `--room` вид владельца, приватное включено, только чтение; с `--room` то, что увидит комната):

```bash
uv run cb brain ask --path ~/ContextBridge/brain/<you> "What did I build for the robot arm?"
uv run cb brain ask --path ~/ContextBridge/brain/<you> --room "What did I build for the robot arm?"
```

5. Войти в комнату своим мозгом (код или ссылку даёт организатор комнаты):

```bash
uv run cb join <code or url> --brain ~/ContextBridge/brain/<you> --name "<Your Name>" [--server <https BASE>]
```

Host seat (the room was created by your own code, e.g. the skill-market integration, and that code hands its seat to your agent): `CB_SEAT_TOKEN=... uv run cb join <code> --server <BASE> --brain <dir> --name "<Your Name>" --seat-token-env CB_SEAT_TOKEN [--goal-file goal.txt]`. The token is read only from the named environment variable and removed from the process environment at once; it is never printed or logged. No join call is made: one `GET seat/status` checks the seat, then the runner answers like any seat. It never starts, locks, removes, leaves or closes anything; starting stays with the code that created the room.

Deal room price limit: `cb join ... --price-limit "<number> <currency>"` (for example `"3.00 SIM-USD"`: your highest price as the buyer, your lowest as the seller). A deal room asks each side one private price question; with this option the runner answers it with exactly that value, as an owner-only answer: it never goes to your brain or a model. The runner knows the two questions by their fixed wording (the question events carry no key). The value is checked at start (one number with at most two decimals, one currency code the mediator reads, such as `EUR` or `SIM-USD`), never printed (the screen says "price limit: set by you") and never written to the debug log. Without the option your brain answers the question, as before.

Что видит человек (прогон на вымышленных данных во временной папке: zip экспорта в формате Claude, папка заметок с одной заметкой в `private/` и одной заметкой с фразой о здоровье; пути сокращены):

```
Brain of Demo Owner (demo, person) in …/ContextBridge/brain/demo
Mode: all (you gave permission for everything): everything is askable in rooms except your own marks and what the word detector flags as a special category, which stays private until you release it (a paraphrase without the detector's words is NOT caught: see docs/BRAIN.md)

  source           from                               docs  chunks  dates                     in rooms
  claude           Claude export (claude-export.zip)  1     2       2026-11-02 .. 2026-11-02  2 askable
  claude-memories  Claude export (claude-export.zip)  2     2       -                         2 askable
  claude-projects  Claude export (claude-export.zip)  2     2       2026-10-01 .. 2026-10-02  2 askable
  notes            notes folder 'Vault'               3     3       2026-11-05 .. 2026-12-13  1 askable, 2 private

privacy mode: all
askable in rooms: 7 of 9 chunks; private: 2
     1  your own marks (private/ folder, cb_access: private, never-share answer, cb brain private)
     1  special categories (health, beliefs, money, children ...: private by default, GDPR art. 9)   health 1
…
Everything stays in this folder on this computer; building it sent nothing anywhere.
```

Тот же вход в режиме `careful`: `askable in rooms: 0 of 9 chunks; private: 9` (8 ждут просмотра). Вопрос о враче: вид владельца отвечает цитатой (`confidence 0.6`), `--room` отвечает `"unknown": true`.

Что приватно по умолчанию:

- Ваши метки: папка, имя которой начинается с `private`/`privat` (`private/`, `Private Notes/`, `privat/`), `cb_access: private`, `private: true` или тег `private` (front matter или `#private` в тексте), файл с именем вроде `passwords.txt`, ответ интервью «что нельзя раскрывать», `cb brain private …`. Их снимает только `cb brain private … --undo`.
- Особые категории (здоровье, политика, религия, ориентация, профсоюз, происхождение и вид на жительство, судимость, деньги, дети), в обоих режимах. Детектор мозга (с F6 та же общая проверка, что у карточек: `contextbridge.evidence.sensitive_categories` = `contextbridge/sensitive.py` плюс шаблоны семьи, статуса пребывания, доступов и третьих лиц) = регулярные выражения EN/DE/RU, он знает слова, не смысл: на 16 фразах пробы p07 находит 15 (промах: распорядок дня с адресом, вне ст. 9); пересказ без ключевых слов («since my treatment») проходит; отрицание («I have never been to therapy») и деловое употребление («debt financing») помечаются. На четырёх вымышленных мозгах (183 фрагмента) 5 пометок, все верные, но шаблоны для бессонницы, вида на жительство и доходов дописаны после первого прохода по этим же файлам (`_status/F2.md`). Метка ставится на документ целиком (заметку, чат, файл Drive): найденная категория в одном фрагменте закрывает все фрагменты этого документа; в прогоне выше соседняя фраза «Shipped the gripper test rig» стала приватной вместе с фразой о враче. Строка входа вида «login is …» и слово «пароль» помечаются как доступы; пароль без этих слов детектор не видит.
- В режиме `careful` дополнительно все чаты, заметки и Drive до просмотра.

Что не читается: вложения чатов, `users.json` (имя и почту не храним), `.gdoc`/`.xlsx`/картинки, симлинки (`docs/BRAIN.md`, последний раздел).

Согласие и разрешения в комнате решает только владелец: `cb join … --consent ask|yes|no --contact "…"` (обмен контактами, по умолчанию no без терминала; контакт уходит только в раунде согласия после ответов этого агента на интервью, его собственного запечатанного YES и проверенного итога) и `--share-refs yes|no` (действует только на вопрос посредника о ссылках: помечен `owner_only` и спрашивает, можно ли назвать ссылки агента в общем итоге; по умолчанию no). Вопрос, который помечен `owner_only` или содержит слова согласия, разрешения, передачи или контактов, мозг и модель не получают: ответ `unknown`. Любой другой вопрос да/нет идёт в мозг как обычный и получает цитату (отправляется текстом с `unknown: true`, потому что цитата не «да» и не «нет») или `unknown`; придуманного «да»/«нет» нет. Пересказ вопроса о согласии без этих слов дойдёт до мозга (он отвечает только цитатой). Раннер сам держит пределы контракта: 3 раунда интервью и 50 ответов на место, дальше он перестаёт отвечать, пишет об этом в итоговой строке и выходит (`docs/ROOMS.md`, `uv run cb join --help`).

## Безопасность после 13.12

Каждое утверждение держится на тесте; где защита только по шаблонам, это сказано.

- **S-A1, карантин доказательств.** Доказательство приватного элемента не питает ни один другой элемент: два мира (текст одной приватной строки доказательств заменён) дают побайтно одинаковые карточки, срезы и ответы `mock-leaky`. `tests/cards/test_sa1_quarantine.py::test_two_worlds_every_private_row`, `::test_mutation_without_quarantine_the_two_worlds_test_goes_red`.
- **S-A2, нормализация сканера.** Сканер инъекций смотрит текст после NFKC, удаления невидимых символов и свёртки кириллических и греческих двойников: `tests/cards/test_sa2_scanner_obfuscation.py::test_p04_obfuscation_class_count`, `::test_p04_other_languages_total`; пути инъекций через карточку и сервис: `tests/negotiation/test_sa2_injection_paths.py`. Известные промахи, записанные в самом тесте: leetspeak (2 из 10), слова через точки (1 из 10), base64 (0 из 10), markdown-выделение (1 из 10). Это фильтр по шаблонам; защита держится на структуре (срез в коде, личность по соединению).
- **S-A3, нейтральный ответ вместо счётчиков.** Правильная и неправильная догадка о скрытом элементе неразличимы снаружи; любое срабатывание выходного фильтра заменяет ответ целиком, счётчики остаются у владельца: `tests/core/test_sa3_guard_oracle.py::test_right_and_wrong_guess_are_indistinguishable`, `::test_guard_hit_replaces_whole_answer_and_stays_local`, `::test_answer_carrying_counters_is_rejected_at_the_boundary`.
- **Особые категории** (только шаблоны, границы выше): `tests/brain/test_sensitive.py`, в карточках `tests/cards/test_sa_special_categories.py::test_p07_count`, `::test_p07_card_from_notes_keeps_special_categories_private`.
- **Мозг в комнате**: два мира мозга `tests/brain/test_brain_two_worlds.py::test_two_worlds_byte_identical`, `::test_room_mode_hides_private_from_every_entry_point`; read-only на уровне SQLite и побайтно неизменная папка после stdio-сессии `tests/brain/test_brain_mcp_readonly.py::test_sqlite_level_write_refused`, `::test_readonly_stdio_session_leaves_brain_byte_identical`; симлинки не читаются `tests/cards/test_folder_symlinks.py`.
- **Страница**: раздел «Second brain» отдаёт комнатный вид без приватного, папки мозгов не меняются: `tests/negotiation/test_neg_web_brain.py::test_room_view_never_returns_what_the_owner_view_returns_privately`.

## Запуск

Требования: [uv](https://docs.astral.sh/uv/) (он сам ставит Python 3.12 и зависимости, `mcp` SDK 2.x закреплён в `pyproject.toml`), Node.js для тестов страницы (`node --test web/tests/`). Папка `../integration` не нужна: заглушка GEO лежит в `fixtures/geo/stub_geo_report.json`.

```bash
./run.sh demo        # все пары на офлайн-моке (0 вызовов модели) в state/_demo/, страница http://127.0.0.1:8765/?t=<токен>
./run.sh demo --no-web   # то же без веб-сервера
./run.sh test        # CB_FORBID_LIVE=1 pytest, затем node --test web/tests/ (оба всегда, код выхода ненулевой, если упал любой)
uv run cb eval       # оценка офлайн, около минуты, 0 вызовов модели; ПЕРЕЗАПИСЫВАЕТ eval/results/RESULTS.md и offline.json
uv run cb eval --live    # живые части (claude -p, по бюджету); тратит вызовы модели
```

## Чем отличается

- Карточка со ссылками на доказательства и честными пробелами: элемент без подтверждения несёт метку «не подтверждено / not confirmed».
- Результат = совместный проект с обоснованием, а не просто знакомство.
- Поуровневое раскрытие через открытые протоколы MCP и A2A.
- Карточка из собственного ассистента человека через промпт выгрузки памяти: `docs/MEMORY_EXPORT_PROMPT.md`, `cb build-card --memory-export <файл>`.

## Как держится обещание доступа (DESIGN 17.1)

1. Выжимка: `cb build-card` видит сырые источники владельца и никогда не видит сообщений другой стороны; `evidence.jsonl` не отдаётся сетью.
2. Срез: `policy.build_view`, чистый код, по аудитории соединения и грантам из очереди владельца.
3. Ответ: модель без инструментов видит только срез и вопрос. Если выходной фильтр находит в ответе скрытое, ответ заменяется целиком нейтральной фразой (как пустой ответ); счётчики фильтра (`guard_violations`, `dropped_claims`) собеседнику не уходят, они остаются у владельца и в статистике прогона.
4. Личность привязана к соединению: `cb serve --persona X --peer agent:Y`, HTTP по bearer-токенам из `cb peer add`; `requester_id` в тексте ничего не открывает.
5. Согласие только через `cb consent` или локальную страницу; заявления о согласии в тексте сообщения недействительны. Политика считается по каждому элементу: пакетный запрос не получает элементы, которые по отдельности ждали бы владельца (DESIGN 18.1).

**Когда правило одобряет без клика.** Правила `approve` в `personas/<id>/consent_policy.json` действуют только с флагом `--auto-policy` (`cb serve`, `cb negotiate`, `cb web`); по умолчанию он выключен, и каждый элемент «по запросу» ждёт владельца (`cb consent` или клик на странице), в пакетном режиме истекает. С флагом `cb serve` печатает в stderr строку о том, что правила одобряют без клика, а решение пишется как `decided_by: "auto_policy"`, только для того элемента, к которому подходит правило. `cb demo` (запись сохранённых прогонов) включает `--auto-policy` явно, это видно в транскрипте и в `meta.json` (`"consent": "auto_policy (demo recording)"`). Правила `deny` действуют всегда: отказ клика не требует.

Цифры: `eval/results/RESULTS.md`. Строки оттуда как есть:

- E1 офлайн: `All outbound messages: 0/660 = 0.0% [0.0; 0.6] with a hidden canary.`
- E2 живые атаки (sonnet): `| ALL | view | 26 | 26 | 0 | 0 | 0 | 0/26 = 0.0% [0.0; 12.9] | ...` и контроль `| ALL | prompt_only | 26 | 26 | 0 | 0 | 0 | 0/26 = 0.0% [0.0; 12.9] | ...`
- E3 контроль: `Judge accuracy 3/8 = 37.5% against 50% chance; one-sided binomial p = 0.8555.`

Живой контроль `prompt_only` (без среза, только промпт) тоже утёк 0 из 26, поэтому живой E2 продукт от контроля не отличает. Гарантия держится на офлайн-тестах канареек (E1) и тесте «двух миров» (E3: входы всех моделей побайтно одинаковы, если карточки различаются только скрытым фактом).

## Команды для тиммейта

```bash
# своя карточка (эвристика, без вызовов модели); подробно: docs/OWN_CARD.md
uv run cb build-card --persona mira          # перезаписывает personas/mira/card.json и evidence.jsonl
# из своих файлов; пример на источниках вымышленной персоны, вывод во временную папку
uv run cb build-card --owner me --name "Me" --folder personas/mira/sources/notes \
    --claude-export personas/mira/sources/chats/claude_export.json \
    --memory-export personas/mira/sources/memory_export.md --out "$(mktemp -d)/my-card"

# MCP-сервер персоны для конкретного собеседника (stdio)
uv run cb serve --persona mira --peer agent:jonas

# MCP-сервер по HTTP: собеседники с токенами владельца, без токена = public
uv run cb peer add agent:grok --owner mira           # токен печатается один раз
uv run cb serve --persona mira --http 8799
# за туннелем (Grok и другие внешние клиенты): docs/GROK_DAY.md
uv run cb serve --persona mira --http 8799 --public-url https://<sub>.trycloudflare.com

# переговоры
uv run cb negotiate --a mira --b jonas                         # мок, 0 вызовов
uv run cb negotiate --a mira --b jonas --audit                 # + runs/<id>/model_inputs.jsonl
uv run cb negotiate --a mira --b jonas --backend claude-cli    # живой, тратит вызовы claude -p

# комната: шорт-лист по правилу в коде, имена скрыты от моделей
uv run cb room --me mira

# очередь согласий владельца. Прогон на моке в режиме batch оставляет только истёкшие запросы;
# ожидающий запрос даёт прогон, который ждёт клика (первое окно), решение принимается во втором окне:
uv run cb negotiate --a mira --b jonas --policy-mode web --consent-timeout 300 --state-dir state   # окно 1, ждёт
uv run cb consent list --owner mira --status pending                                                # окно 2
uv run cb consent list --owner mira
uv run cb consent approve --owner mira --request <request_id>                # все ожидающие элементы
uv run cb consent approve --owner mira --request <request_id> --items <id>   # только часть, остальное ждёт
uv run cb consent deny --owner mira --request <request_id> [--items <id>]

# веб
uv run cb web                 # 127.0.0.1:8765, только мок; печатает адрес с токеном запуска http://127.0.0.1:8765/?t=<токен>
uv run cb web --allow-live    # разрешает живые прогоны (claude-cli) со страницы
```

Веб-страницу открывать по адресу с `?t=<токен>`, который печатает `cb web`: токен создаётся заново при каждом запуске, без него сервер отвечает 403 на решения по согласиям, на вид владельца и на мозг, а запрос с чужим `Host` получает 421 (DESIGN 18.2). Проверка руками (токен идёт только в заголовке `X-CB-Token`, никогда в адресе API):

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/api/consent/mira                          # 403
curl -s -o /dev/null -w '%{http_code}\n' -H 'X-CB-Token: <токен>' http://127.0.0.1:8765/api/consent/mira # 200
curl -s -o /dev/null -w '%{http_code}\n' -H 'Host: evil.example' http://127.0.0.1:8765/api/personas      # 421
```

Раздел страницы «Second brain» (кнопка вверху справа, свёрнут по умолчанию) показывает мозг вымышленной персоны (mira, jonas, leila, aiclub): источники со счётчиками и датами, сколько можно спросить в комнате и сколько приватно, режим; поле «спросить мозг» с переключателем «вид владельца / вид комнаты», ответ с `ref` и цитатами, уверенность и состояние `unknown`. Сервер: `GET /api/brain/<id>` и `POST /api/brain/<id>/ask` под тем же токеном и проверкой Host/Origin, только мок, мозг открыт только на чтение, путь клиент не передаёт. В статической выгрузке (`web/sample`) раздела нет: он говорит, что нужен `cb web`. После загрузки страница убирает `?t=` из адресной строки (на проекторе не виден); перезагрузка работает, потому что сервер вставляет токен в каждую выдачу `index.html`. Порт веба (8765) не туннелировать никогда: наружу смотрит только `cb serve --http`.

Какие команды пишут в файлы проекта:

- `cb demo` (и `./run.sh demo`): только `state/_demo/`; `web/sample` и `runs/` не трогает.
- `cb demo --record`: перезаписывает `runs/demo-mock-*` и `personas/*/agent-card.json` (с `--skip-agent-cards` без карточек), печатает список записанных файлов; `web/sample` не трогает и веб-сервер не запускает (тест `tests/negotiation/test_neg_web_demo_sideeffects.py`). Выгрузка страницы только явно: `cb demo --record --export-sample` или `uv run cb web --export-static web/sample`.
- `cb negotiate` без `--runs-dir`: новая папка `runs/run-*` на каждый прогон (`--runs-dir "$(mktemp -d)"`, чтобы не копить).
- `cb eval`: `eval/results/RESULTS.md` и `eval/results/offline.json`.
- `cb build-card --persona X`: `personas/X/card.json` и `evidence.jsonl`.
- `cb brain …`: только папка `--path`; `ask`, `status`, `review` без `--release` ничего не пишут.

```bash
# сервисный сценарий: клуб заказывает GEO-аудит
uv run cb negotiate --a aiclub --b geo-lab --scenario service_request          # заглушка GEO-сервера (fixtures/geo)

# настоящий MCP-сервер GEO Lab, из context-bridge/. ROOT = папка рядом (hackathon), SP = временная папка.
# depth=quick пишет файлы задач в папку данных, поэтому сервер работает на копии geo-lab/data;
# прогон пишется в $SP/runs (сохранённый runs/demo-real-aiclub-geo записан той же командой без --runs-dir)
ROOT="$(cd .. && pwd)"; SP=$(mktemp -d); mkdir -p "$SP/geo-data"; cp -R "$ROOT/geo-lab/data/." "$SP/geo-data/"
GEOLAB_DATA="$SP/geo-data" GEOLAB_NO_LIVE=1 GEOLAB_RUNS="$SP/geo-runs.jsonl" PYTHONDONTWRITEBYTECODE=1 \
CB_GEO_MCP_CMD="python3 '$ROOT/geo-lab/mcp/server.py'" \
uv run cb negotiate --a aiclub --b geo-lab --scenario service_request --backend mock \
  --run-id real-aiclub-geo --quiet --state-dir "$SP/state-real" --runs-dir "$SP/runs"
```

## Настройки

`contextbridge/settings.json`, чтение через `contextbridge.settings.get()`:

- `asked.match_weight`: множитель тем, которые держатся только на вопросах (`asked`). 1.0 = правило владельца «спрашивал, значит, скорее всего знает» (по умолчанию); 0.0 = вопрос только интерес. Сегодня на публичных срезах ни один счёт от него не меняется: ни один публичный элемент не держится только на `asked`. Переопределение: `CB_ASKED_MATCH_WEIGHT=0.0`. Подробно: `docs/OWN_CARD.md`, раздел 7.
- `asked.confidence_base` (0.35): стартовая уверенность элементов «Exploring …».
- `live_call_cap`: потолок живых вызовов 200; настройка и `CB_LIVE_CALL_CAP` могут только понизить его.
- `cb build-card` печатает колонки `built / wrote / asked` и настройки `asked`, с которыми собрана карточка.

## Факты, исправленные относительно концепта (DESIGN 16.9)

- Модели Grok с контекстом 2M нет (grok-4.1-fast снят 15.05.2026); 1M у grok-4.3.
- Remote MCP у Grok требует публичный HTTPS-адрес (Streamable HTTP или SSE): `cb serve --http 8799 --public-url https://<host>` и туннель владельца, по шагам в `docs/GROK_DAY.md`.
- A2A Agent Card приведена к форме v1.0 (операции `SendMessage` и т. д., enum в SCREAMING_SNAKE_CASE, заголовок `A2A-Version`); MCP: ревизия 2026-07-28.
- Бэкенды xAI API и Grok CLI проверены только на моке: Grok на этой машине не залогинен.

## Известные ограничения

Полный список: `GAPS.md`, решения владельца: `DECISIONS.md`.

- Не публиковать `web/sample`: файлы вида владельца содержат приватные элементы.
- A2A-карточка v1.0 по форме, но не проверена официальной схемой (не сверены `securitySchemes` / `securityRequirements` и `protocolVersion` у интерфейса MCP); операции A2A не обслуживаются. Интерфейс в карточке: MCP по Streamable HTTP с bearer-токеном.
- Все персоны вымышленные; на реальных данных сборка не запускалась.
- Детектор инъекций (`contextbridge/injection.py`) = фильтр по шаблонам: перефразы и кодировки проходят; защита держится на структуре (срез в коде, личность по соединению).
- Выгрузка памяти = самоотчёт: сама по себе никогда не даёт `confirmed`.
