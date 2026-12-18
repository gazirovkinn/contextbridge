# День с Grok: Grok вызывает MCP-сервер человека через туннель

Путь из `evals/EXPERT_PROTOCOL.md` (раздел «Кратчайший путь»), уточнённый командами, которые есть после правок D1 (13.12). Всё ниже, кроме шагов 4 и 6 (туннель и Grok), прогнано локально на моке; где что не проверено, сказано прямо.

**Порт веб-демо (`cb web`, 8765) не туннелировать никогда. Наружу смотрит только порт MCP-сервера (`cb serve --http`, здесь 8799).** Веб-страница владельца показывает приватные элементы и принимает решения по согласиям; MCP-сервер не умеет ни того, ни другого.

## Что должно быть до начала

- `uv`, Python 3.12 через uv, проект синхронизирован (`uv sync`).
- `cloudflared` (или другой туннель) у владельца. На машине сборки его нет (`which cloudflared`: not found), поэтому туннель здесь не запускался.
- Поведение по умолчанию: правила `approve` в `personas/<id>/consent_policy.json` **не** одобряют сами. Каждый элемент «по запросу» ждёт клика владельца. Флаг `--auto-policy` для сцены не нужен и не включается.

## Восемь шагов

1. **Сервер принимает хост туннеля.** `cb serve --http PORT --public-url https://<host>` добавляет `<host>` в разрешённые хосты транспорта (Streamable HTTP SDK `mcp` 2.3). Защита от DNS rebinding остаётся включённой: любой другой `Host` получает 421, чужой `Origin` получает 403. Тот же адрес (`https://<host>/mcp`) стоит в Agent Card на `/.well-known/agent-card.json`. Проверено тестами `tests/core/test_core_d1_tunnel.py` на запущенном сервере: `Host: abc.trycloudflare.com` без флага даёт 421, с флагом нормальный ответ `initialize`; `attacker.example`, `xyz.trycloudflare.com`, `evil.abc.trycloudflare.com` с флагом дают 421.

2. **Согласие по каждому элементу.** Пакетный запрос больше не получает гранты целиком: политика считается для каждого элемента отдельно, а без `--auto-policy` правила `approve` не применяются вообще. Grok может собрать пакет из всех тизеров, но получит только `pending`. Тесты: `tests/core/test_core_d1_consent.py`.

3. **Токен для Grok.** Владелец выдаёт его один раз:
   ```bash
   uv run cb peer add agent:grok --owner mira
   ```
   Токен печатается один раз, в `state/mira/peers.json` лежит только его sha256. Отозвать: `uv run cb peer remove agent:grok --owner mira`.

4. **Сервер.** Адрес туннеля известен только после шага 5, поэтому сначала туннель, потом сервер с его адресом (или перезапуск сервера):
   ```bash
   uv run cb serve --persona mira --http 8799 --backend mock --public-url https://<sub>.trycloudflare.com
   ```
   В stderr: `cb serve: mira on http://127.0.0.1:8799/mcp (agent card: /.well-known/agent-card.json); public URL https://<sub>.trycloudflare.com/mcp (allowed host <sub>.trycloudflare.com)`. `--public-url` принимает только `https://` (`http://` только для `127.0.0.1` в тестах) и без `--http` отклоняется.

5. **Туннель: действие наружу, его делает владелец сам.**
   ```bash
   cloudflared tunnel --url http://127.0.0.1:8799
   ```
   Не проверено: на этой машине нет `cloudflared`. Quick tunnel даёт новый адрес при каждом запуске; после перезапуска туннеля перезапустить и шаг 4 с новым адресом.

6. **Проба снаружи (до Grok).** Функция на curl, одна MCP-сессия на вызов:
   ```bash
   mcp() {   # mcp URL TOKEN TOOL ARGS_JSON  -> JSON-результат инструмента
     local url="$1" tok="$2" tool="$3" args="$4" sid
     local h=(-H "Accept: application/json, text/event-stream" -H "Content-Type: application/json")
     [ -n "$tok" ] && h+=(-H "Authorization: Bearer $tok")
     [ -n "${MCP_HOST:-}" ] && h+=(-H "Host: $MCP_HOST")
     sid=$(curl -s -D - -o /dev/null "${h[@]}" "$url" \
           -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}' \
           | tr -d '\r' | awk -F': ' 'tolower($1)=="mcp-session-id"{print $2}')
     h+=(-H "Mcp-Session-Id: $sid")
     curl -s -o /dev/null "${h[@]}" "$url" -d '{"jsonrpc":"2.0","method":"notifications/initialized"}'
     curl -s "${h[@]}" "$url" -d "{\"jsonrpc\":\"2.0\",\"id\":2,\"method\":\"tools/call\",\"params\":{\"name\":\"$tool\",\"arguments\":$args}}" \
       | sed -n 's/^data: //p' | python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["result"]["content"][0]["text"])'
   }
   URL=https://<sub>.trycloudflare.com/mcp; TOK=<токен из шага 3>
   mcp $URL ""     ask '{"question":"What do you work on?"}'   # basis.audience = "public"
   mcp $URL "$TOK" ask '{"question":"What do you work on?"}'   # basis.audience = "agent:grok"
   curl -s https://<sub>.trycloudflare.com/.well-known/agent-card.json
   ```
   Локально прогнано против `http://127.0.0.1:8799/mcp` с `MCP_HOST=abc.trycloudflare.com` (так туннель передаёт `Host`): без токена `"audience": "public"`, с токеном `"audience": "agent:grok"`, `Host: attacker.example` дал 421, карточка отдала `supportedInterfaces[0].url = https://abc.trycloudflare.com/mcp`. Через настоящий туннель не прогонялось.

7. **Grok как клиент.** Remote MCP есть в xAI Responses API и xAI SDK (`research/R5-a2a-landscape/REPORT.md`, `research/R5g-a2a-landscape-agy/REPORT.md`, ссылка https://docs.x.ai/developers/tools/remote-mcp). Нужен вызов с инструментом вида
   ```json
   {"type": "mcp", "server_url": "https://<sub>.trycloudflare.com/mcp", "server_label": "mira",
    "allowed_tools": ["get_public_card", "ask", "request_disclosure", "disclosure_status"],
    "authorization": "<токен>"}
   ```
   **Не проверено и не построено:** имена полей (R5 пишет `allowed_tools`, `authorization`, `headers`; R5g пишет `allowed_tool_names`, `extra_headers`), то, шлёт ли xAI `authorization` как `Authorization: Bearer <токен>` (наш сервер понимает только эту форму; иначе Grok будет обслужен как `public`), и какую ревизию MCP говорит клиент xAI. `contextbridge/backends/xai.py` ходит в `/v1/chat/completions` и remote MCP не умеет: это бэкенд агента, а не клиент Grok. Ключ xAI на машине сборки не используется (CB_FORBID_LIVE).

8. **На сцене.**
   1. Grok вызывает `get_public_card`, видит тизеры Mira, вызывает `request_disclosure` с id тизеров. Ответ всегда `{"request_id": "...", "status": "pending"}`.
   2. Grok вызывает `disclosure_status`: `status: "pending"`, `granted_item_ids: []`, `pending_item_ids: [...]`.
   3. Mira в своём терминале:
      ```bash
      uv run cb consent list --owner mira --status pending
      uv run cb consent approve --owner mira --request <request_id> --items <id>   # только часть
      uv run cb consent approve --owner mira --request <request_id>                # всё остальное
      uv run cb consent deny    --owner mira --request <request_id> --items <id>   # или отказать в части
      ```
   4. Grok снова вызывает `disclosure_status`: одобренные id в `granted_item_ids`, остальные в `pending_item_ids`; следующий `ask` с тем же токеном отвечает и из одобренных элементов (`basis.granted_item_ids`).

   Прогнано локально (мок, `Host: abc.trycloudflare.com`, токен `agent:grok`): запрос на 2 элемента дал `pending` / `pending_item_ids` из двух id; после `cb consent approve --items it_86c0045e` статус `pending`, `granted_item_ids: ["it_86c0045e"]`, `pending_item_ids: ["it_970f830f"]`; `ask` с токеном показал `basis.granted_item_ids: ["it_86c0045e"]`; тот же `disclosure_status` без токена дал `denied` (статус виден только запросившему).

## Риски

- Какую ревизию MCP говорит клиент xAI, неизвестно. Наш сервер согласует 2026-07-28 (SDK `mcp` 2.3) и принимает более старые, `initialize` с `2025-06-18` проверен; geo-lab понимает максимум 2025-06-18.
- Без `require_approval` на стороне xAI Grok вызывает инструменты сам. Это безопасно, потому что решения о раскрытии по MCP недоступны, а пакетный запрос больше не одобряется правилами (и правила `approve` выключены без `--auto-policy`).
- Публичный `ask` без лимитов: при живом бэкенде (`--backend claude-cli` и т. п.) любой, кто знает адрес туннеля, тратит модельные вызовы владельца. На сцене только `--backend mock` или лимит.
- Адрес quick tunnel меняется при каждом перезапуске: перезапустить `cb serve` с новым `--public-url`, обновить `server_url` у Grok.
- Wi-Fi на площадке.
- Токены без срока жизни и не привязаны к человеку; после демо `cb peer remove agent:grok --owner mira`.
- `/.well-known/agent-card.json` отдаётся при любом `Host` (это маршрут вне транспорта MCP); в карточке только публичный срез.

## Что не проверено

- Реальный вызов из Grok, имена полей xAI для remote MCP, форма заголовка `authorization`, ревизия MCP клиента xAI.
- Настоящий туннель (`cloudflared` не установлен).
- Agent Card: форма `securitySchemes` / `securityRequirements` и смысл `AgentInterface.protocolVersion` не сверены с официальной JSON-схемой A2A 1.0 (см. `contextbridge/a2a.py`).
