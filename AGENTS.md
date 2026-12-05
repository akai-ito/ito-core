# Rules for agents working on ito-core

The server: Python 3.14 with uv, FastAPI, SQLite, memory as a git repository of Markdown, and Codex
as the engine. The app is ari-ios. During the rebuild, work happens on `feat/python`, one pull
request per slice into it; `main` holds the TypeScript server that runs today.

## Commands

- Before pushing: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright`,
  `uv run pytest`.
- After changing a route or a model the app sees: `uv run tools/spec.py`, and commit
  `protocol/openapi.json`. After changing a table: `uv run tools/migration.py "what changed"`,
  then read the migration it wrote.

## Git and the public repo

- Conventional Commits (header at most 72 characters, a body that says why). Pull request title at
  most 66 characters; body `## Why`, `## What changes`, `## Calls I made`.
- No AI attribution anywhere, and never `--no-verify`. Never push to or merge `main` or
  `feat/python`, and don't bump versions.
- The repository is public: no real-life names (use Northwind, Halcyon, Kestrel, Quillfield Dental,
  Mira, Leo, Omar, Tilly, Clara Voss, Sam at Halcyon), and nothing from Divy's memory or mail.

## Protocol and transcripts

- The API is defined in code: FastAPI routes and Pydantic models are the source, and the OpenAPI
  document is generated from them. A change to what the app sees is agreed with Divy and listed in
  the pull request.
- Never run `--update-transcripts` to make a test pass. Say which transcripts changed and why.

## Code

- Code is grouped by domain (`settings/`, later `conversation/`, `mail/`…): each has `routes.py`,
  `models.py`, `tables.py` and its logic. Shared pieces are in `core/`, `store/` and `http/`.
- Services are classes that get their dependencies in `__init__`; data is frozen, strict Pydantic;
  failures raise an `ItoError`, answered as Problem Details; asyncio with `TaskGroup`, and a
  deadline on every wait for another process or the network.
- An enum or integer field in a request body takes `Field(strict=False)`: FastAPI validates a
  body after parsing its JSON, where strict mode refuses the enum's string and a number like `2.0`;
  for the same reason, a request body has lists, never tuples.
- A write is a plain function `def f(tx, ...)` run by `await store.write(f, ...)` on the writer
  thread; what the app should hear is recorded with `tx.change(...)` in the same transaction. Reads
  are `await store.read(f, ...)`. SQL is SQLAlchemy Core.
- No `Any` in signatures, no `# noqa` or `# type: ignore`: ignore a rule for a file in
  `pyproject.toml`, with a reason.
- Comments give reasons or aren't there: in `src/`, every comment starts with `# Why:`, and
  docstrings appear only on protocol models and enums, routes, CLI commands and Kumo's tools,
  where they become the spec's descriptions, `--help` or what the model reads to choose a tool.
  Keep those short. `tests/test_comments.py` enforces it.
- Tests go through real boundaries (HTTP, fake servers, a scripted Codex), never mocks of internals.
- Disabled, not degraded: when something can't work, show it and stop. Never fall back to a worse
  answer, and never swallow an error.

## Speed

- Small input, small work: no request does work proportional to all of history, and nothing blocks
  the event loop.
- Group writes in one transaction (`synchronous = FULL` stays); reads never write; no query per
  item; every query on a table that grows uses an index.
- Keep what goes to the model each turn stable: absolute times, never "now" or "3 hours ago".
