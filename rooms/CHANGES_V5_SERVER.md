# v5 server and web changes (BUILD-A5, 18.12.2026)

- `deploy/functions/rooms/core.ts`: `Stance`, `STANCES`; `RoomDoc.stance`, `RoomDoc.auto_act`, `RoomDoc.views`; `SeatDoc.view_hash`; `ViewBox`; `viewTokenOf`, `viewKeyOf`, `sealView`, `openView`, `viewAad`; `findContact` skips tech names inside a fenced build-brief block.
- `deploy/functions/rooms/rooms.ts`: create takes `stance`, `auto_act` and returns them plus `my_view_url`; join returns them in `room`, room-specific `agent_instructions` (`instructionsFor`) and `my_view_url`; answer writes the view copy; status returns `stance`, `auto_act`, `my_view_url` and, for the host, `rounds`; result returns `auto_act` and `next` by auto_act; `myView`, `myViewBySeat`; remove and purge delete view copies and hashes; mediator snapshot has `stance`, `auto_act`.
- `deploy/functions/rooms/app.ts`: `GET /rooms/{code}/view` (bearer = view token).
- `deploy/functions/rooms/mcp.ts`: `room_create` schema has `stance`, `auto_act`; new tool `room_my_view` (read-only).
- `texts/stance.json` (new), `texts/next.json` (`result_ok` changed, `result_ok_auto`, `my_view`, `my_view_expired`), `texts/tools.json`; `server/gen_texts.ts` emits `STANCE_TEXTS`; `deploy/functions/rooms/texts.ts` regenerated.
- `web/index.html`, `web/js/page-index.js`, `web/js/core.js`, `web/js/api.js`, `web/js/i18n.js`, `web/styles.css`; new `web/my.html`, `web/js/page-my.js`.
- Tests: new `tests/server/v5_test.ts`; updated `tests/server/hostile_test.ts`, `limits_test.ts`, `mcp_wire_test.ts` (12 tools, room-specific instructions); `tests/web/web_test.ts` (my.html in the static checks, three new tests), `tests/web/limits_test.ts` (my.html).
- No migration: everything new lives in the room document. Deploy = function folder + web files.
