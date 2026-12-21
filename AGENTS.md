# Liner Notes

Plain Python 3.11+ (zero external dependencies) game library history and metadata reader and web app.

## Commands

- `make run`: `python3 -m linernotes`.
- `make test`: `python3 -m unittest discover -s tests`.
- `make check`: runs tests, `python3 -m compileall -q linernotes`, `node --check linernotes/web/static/app.js`, and `python3 scripts/check_js.py linernotes/web/static/app.js`.
- `make hero`: regenerates `docs/assets/hero.svg` from `docs/assets/hero.py`.

## Python 3.11 compatibility and hooks

- `.githooks/pre-push` runs `make check` and the hero check on Python 3.11 via `uv` (and skips docs-only pushes).
- Keep code compatible with Python 3.11: avoid 3.12+ syntax such as backslashes inside f-string braces.

## Switchyard and `lowprio`

- `.yard.toml` configures `[remote]` runs for `yard exec` and `lowprio` on Switchyard places (`hoarfrost`, `rime`, `here`).
- Commands that need the desktop (broker credentials, deploys to rime, git pushes) run bare when lightweight, or through `LOWPRIO_HERE=1 lowprio ...` when heavy (which queues locally on Switchyard via `yard exec --here`).

## Headless Chrome captures

- Any script or ad-hoc run that launches headless Chrome for screenshots or UI checks must clean up its entire process group and temp `--user-data-dir` (via `trap ... EXIT` or `systemd-run --user --scope --collect`) so aborted or timed-out turns never orphan Chrome processes in `/tmp/ln-ui`.
