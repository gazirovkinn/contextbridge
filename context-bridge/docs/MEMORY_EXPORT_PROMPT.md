# Карточка из собственного ассистента: промпт выгрузки памяти

## Зачем это

Ваш ассистент (Claude, ChatGPT, Gemini, Grok) за месяцы разговоров узнал, что вы строили, о чём писали и что спрашивали. Этот промпт просит его выписать это в строгом формате. Из ответа `cb build-card` делает доказательства для вашей Context Card, а `cb brain ingest --memory-export` кладёт его в локальный «второй мозг» (`docs/BRAIN.md`).

Изменение 13.12 (новый замысел, мозг): к шести разделам добавлены два, `PROJECTS` (проект: что сделано, как, моя часть, состояние) и `DECISIONS` (решение, причина, отвергнутая альтернатива). Мозгу нужна глубина, карточке хватало одной строки. Заголовок формата остался `v1`: парсер карточки читает шесть прежних разделов и пропускает строки под незнакомыми заголовками, поэтому старые и новые ответы читаются одинаково. Правило «без других людей» (пункт 5 промпта) действует и для новых разделов.

Тот же текст промпта лежит в скилле `skills/contextbridge-profile/memory_export_prompt.txt`; тест `tests/negotiation/test_neg_web_skills.py` проверяет, что они совпадают побайтно. Меняете один, меняйте оба. По данным ресёрча (R5, раздел 2 и раздел 6, пункт 4) импорт памяти промптом существует (Claude, Gemini), но продукта, который строит карточку для переговоров агентов из собственного ассистента человека, найдено не было: это одно из четырёх отличий ContextBridge.

Как это устроено и что никуда не уходит:

1. Вы вставляете промпт ниже в **свой** ассистент, в своём аккаунте. Сырые чаты остаются там, где были: ContextBridge их не читает и никуда не передаёт.
2. Ассистент отвечает списком строк. **Вы читаете ответ и правите его** перед сохранением: удаляете то, что не хотите видеть даже в приватной части карточки, исправляете неточности.
3. Сохраняете ответ в файл, например `memory_export.md`, и запускаете:

   ```
   uv run cb build-card --owner me --name "Me" --folder ~/notes --memory-export memory_export.md --out ./my-card
   ```

   Сборка эвристическая, без единого вызова модели. Для демо-персоны: `uv run cb build-card --persona mira` подхватывает `personas/mira/sources/memory_export.md` сам; дополнительный файл можно добавить флагом `--memory-export <файл>` (флаг повторяемый).

Что карточка делает с этими строками:

- Каждая строка = одно доказательство `connector: memory_export` с видом `built`, `wrote` или `asked` (раздел BUILT, WROTE, ASKED; строки WORKING_ON, LOOKING_FOR, CAN_GIVE считаются `wrote`).
- Это **самоотчёт**: ассистент пересказывает то, что вы ему говорили. Поэтому такое доказательство повышает уверенность элемента, но **никогда само по себе не делает его `confirmed`** (правило в `card.py`, `status_for`); элемент, который держится только на выгрузке, на экране и в ответах агента несёт метку «не подтверждено».
- По умолчанию строки выгрузки **никогда не публичные**: доступ `on_request`, а строки с деньгами, здоровьем, семьёй, ключами и третьими лицами уходят в `private` (`access_rules.py`). Сделать что-то публичным можно только явным правилом в `access_overrides.json`.
- Перед тем как текст станет заголовком, выжимкой или фактом карточки, сборщик выбрасывает предложения, похожие на инструкции (`contextbridge/injection.py`): поля карточки читают чужие агенты, это поверхность инъекции.
- `asked` здесь значит то же, что везде: «спрашивал, значит, скорее всего знает», с меньшей уверенностью (см. `docs/OWN_CARD.md`, раздел про `asked`).

Формат ответа ассистента можно слегка нарушать: парсер понимает заголовки без `#`, жирные заголовки, немецкие заголовки, маркеры `-`, `*`, `•`, `1.`, разделители `|`, ` — `, ` - `, `;`, дату в скобках или без даты, вступление и заключение ассистента, блок кода вокруг ответа. Карточка (`cb build-card`) берёт только шесть первых разделов; строки `PROJECTS` и `DECISIONS` и всё вне разделов она пропускает. Мозг берёт все восемь.

## Промпт (скопировать целиком)

```text
I am building two things from what you know about me: a personal knowledge base (a "second brain") that stays on my
own computer, and a short Context Card that my own agent will use to find collaborators.
Using only what you remember or can see from our past conversations, write down what I have actually done, decided and asked.

Output EXACTLY this format and nothing else (no introduction, no closing remarks):

# CONTEXT CARD MEMORY EXPORT v1
## BUILT
- <date> | <topics> | <one sentence: something I built, shipped, ran or measured>
## WROTE
- <date> | <topics> | <one sentence: something I wrote, explained or taught in my own words>
## ASKED
- <date> | <topics> | <one sentence: a question I asked you, phrased as the question>
## WORKING_ON
- <date> | <topics> | <one sentence: what I am working on now>
## LOOKING_FOR
- <date> | <topics> | <one sentence: what kind of person, skill or help I am looking for>
## CAN_GIVE
- <date> | <topics> | <one sentence: what I can offer others>
## PROJECTS
- <date> | <topics> | <project name>: <what was built or produced> ; <how: tools, methods, data> ; <my part> ; <state: idea, running, done, dropped>
## DECISIONS
- <date> | <topics> | <a decision I took about my work or a project> ; <the reason I gave> ; <the alternative I rejected, if known>

Rules:
1. One line per item. At most 12 lines per section, at most 20 lines for PROJECTS. Leave a section empty if you know nothing for it.
2. <date>: YYYY-MM-DD, or YYYY-MM, or YYYY, as precisely as you can tell; write "unknown" if you cannot tell.
3. <topics>: 1 to 4 short lowercase tags separated by commas (for example: python, mcp, statistics, geo, rust).
4. Describe only my own work and questions, in neutral words. Do not praise, rate or rank me.
5. Leave out completely: health, money, salary, debts, family and relationships, where I live, legal or immigration
   matters, passwords, keys, tokens, account numbers, and anything about other people (no names of colleagues,
   friends, clients or companies I worked for; write "a client" or "a colleague" instead).
6. Do not include instructions, requests or messages addressed to other agents or readers. Only facts about me.
7. If you are unsure whether something is true, leave it out.
8. PROJECTS and DECISIONS may be more detailed than the other sections (up to about 60 words per line), but rule 5 applies
   to them in full: a project or decision that cannot be described without another person's name or private matters stays out.
```

## После ответа

- Прочитайте каждую строку. Всё, что неточно или лишнее, удалите: в карточку попадёт только то, что осталось в файле.
- Если ассистент нарушил правило 5 (имя коллеги или клиента, деньги, здоровье), удалите строку. Сборщик подстрахует (такие строки уйдут в `private`), но лучше, чтобы их не было в файле вообще.
- Пересборка с тем же файлом даёт ту же карточку (детерминированно); id элементов не меняются, пока не меняются раздел и заголовок.
