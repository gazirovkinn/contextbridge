# Working together in this repository

## Who works where
| Folder | Owner | Notes |
|---|---|---|
| `rooms/` | Artem | room service, mediator, website; deployed from here |
| `context-bridge/` | Artem | the second brain and `cb join` |
| `a2a/` | Dima | A2A action layer: room result → A2A tasks, agent cards |
| `services/geo-lab/` | Artem with Fedya, Sergey, Misha | GEO Lab as a service agent |
| `marketplace/` | Yan (external) | interface notes only |
| `docs/` | everyone | `MEGAPROJECT.md` is the map; landing and pitch material go here |
| `demo-kit/` | Artem | fictional personas and demo scripts |

Touch another owner's folder only through a pull request that this owner reviews.

## Flow
1. `git checkout -b <name>/<topic>`, for example `dima/a2a-bridge`.
2. Commit small steps. Run the tests of the folder you touched:
   - `cd rooms && deno task test`
   - `cd context-bridge && ./run.sh test`
   - your own folder's tests.
3. Push and open a pull request to `main`. Say what changed, how you tested it, and what is not done.
4. Artem's session reviews, runs the tests, merges and deploys. Nobody pushes to `main` directly.

## Never commit
- Keys, tokens or passwords.
- `.env` files, `.mediator_key`, seat or host tokens.
- Real personal data, including the team's own beyond first names. Use fictional personas (see `demo-kit/personas/`).
- `node_modules/`, `.venv/`, logs.

If a secret ever lands in a commit, tell Artem at once. Deleting the file is not enough: the key must be rotated.
