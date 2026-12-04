# Rules for agents working on ito-core

The server: Python 3.14 with uv, FastAPI, SQLite, memory as a git repository of Markdown, and Codex
as the engine. The app is ari-ios. During the rebuild, work happens on `feat/python`, one pull
request per slice into it; `main` holds the TypeScript server that runs today.

## Commands

- Before pushing: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`,
  `uv run pytest`.
- After changing `protocol/`: `uv run datamodel-codegen`. Never edit `src/ito/protocol/models.py`.

## Git and the public repo

- Conventional Commits (header at most 72 characters, a body that says why). Pull request title at
  most 66 characters; body `## Why`, `## What changes`, `## Calls I made`.
- No AI attribution anywhere, and never `--no-verify`. Never push to or merge `main` or
  `feat/python`, and don't bump versions.
- The repository is public: no real-life names (use Northwind, Halcyon, Kestrel, Quillfield Dental,
  Mira, Leo, Omar, Tilly, Clara Voss, Sam at Halcyon), and nothing from Divy's memory or mail.

## Protocol and transcripts

- Change `protocol/` first. A change to what the app sees is agreed with Divy and listed in the pull
  request.
- Read the spec with `support.spec` (YAML 1.2), never `yaml.safe_load`, which turns `on` and `off`
  into booleans.
- Never run `--update-transcripts` to make a test pass. Say which transcripts changed and why.

## Code

- Services are classes that get their dependencies in `__init__`; data is frozen, strict Pydantic;
  failures raise; asyncio with `TaskGroup`, and a deadline on every wait for another process or the
  network.
- No `Any` in signatures, no `# noqa` or `# type: ignore`: ignore a rule for a file in
  `pyproject.toml`, with a reason.
- Tests go through real boundaries (HTTP, fake servers, a scripted Codex), never mocks of internals.
- Disabled, not degraded: when something can't work, show it and stop. Never fall back to a worse
  answer, and never swallow an error.

## Speed

- Small input, small work: no request does work proportional to all of history, and nothing blocks
  the event loop.
- Group writes in one transaction (`synchronous = FULL` stays); reads never write; no query per
  item; every query on a table that grows uses an index.
- Keep what goes to the model each turn stable: absolute times, never "now" or "3 hours ago".
