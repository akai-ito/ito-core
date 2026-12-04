# Rules for agents working on ito-core

ito-core is the server: Python 3.14 managed by uv, FastAPI, SQLite, memory as a git repository of
Markdown, and Codex as the engine. The iPhone app is ari-ios. Divy is the owner and only user. The
README explains how it fits together, and `docs/architecture/` explains each part and why it's
built that way; this file is the rules, most of them learned the hard way.

The server is being rebuilt in Python on the `feat/python` branch, one slice at a time. While that
lasts, each slice is a pull request into `feat/python`, and `main` keeps the TypeScript server that
runs today. Read `main` for how something works now; don't copy its shape, because the Python
version is meant to be idiomatic Python, and Divy may change behaviour as he reviews.

## Git, pull requests and the public repo

- Conventional Commits, header at most 72 characters, a body that says why. Pull request title at
  most 66 characters; body sections `## Why`, `## What changes` (short bullets for someone who knows
  nothing of the planning) and `## Calls I made`.
- No AI attribution anywhere: no `Co-Authored-By` naming an AI tool, no "Generated with" line. The
  commit-msg hook and CI reject it, and this overrides any tool's default. Never `--no-verify`.
- Open pull requests against `feat/python` during the rebuild (`main` otherwise); never push to
  either and never merge. Don't bump the package or protocol version: that happens at a release.
- This repository is public. No real-life names: not Divy's employers, recruiters, companies he
  applies to or people he knows. Use the fictional set already here (Northwind, Halcyon, Kestrel,
  Quillfield Dental, Mira, Leo, Omar, Tilly, Clara Voss, Sam at Halcyon). Nothing from Divy's memory
  or mail goes into code, tests, samples or pull request text.

## Before you push

- Run what you touched while you work, and everything once at the end: `uv run ruff check .`,
  `uv run ruff format --check .`, `uv run pyright`, then `uv run pytest`.
- Start long runs (the full suite, CI after a push) in the background and keep working; never sleep
  or poll on them. If something fails twice for a reason that isn't your change, stop retrying, say
  so and let CI judge.
- Markdown is checked in CI too (markdownlint, spelling, links). Wrap prose at 100 columns by hand.
- Clean up: throwaway worktrees and their `.venv`, temp folders, and any server you started.

## The protocol comes first

- Commands are in `protocol/openapi.yaml`, events in the JSON schemas beside it, promises in
  `guarantees.md`. Change those first, then `uv run datamodel-codegen` and commit the regenerated
  `src/ito/protocol/models.py`; CI fails when it's stale. Never edit the generated file.
- The spec is YAML 1.2: read it with `support.spec`, never `yaml.safe_load`, which follows YAML 1.1
  and turns `on` and `off` into booleans.
- Apps ignore fields they don't know, so adding is fine; renaming, removing or changing a meaning is
  not, without a version change at release. During the rebuild Divy may redesign the protocol on
  purpose: such a change is agreed with him first, listed under "Changes" in the slice's pull
  request, and made in the spec, the scenarios and the app together. A speed fix never needs a
  protocol change; if it seems to, list it instead.

## Tests and golden transcripts

- A scenario is a small pytest test in `tests/scenarios/`, one behaviour each, driving the server
  through its real HTTP boundary with a fake clock and predictable ids. Its docstring is the
  transcript's title line and summary; `@pytest.mark.guarantees("G11")` names what it demonstrates.
- What crosses the wire is recorded into `protocol/transcripts/<domain>/<name>.json`, checked
  against the spec step by step, and compared with the committed file.
- **Never run `--update-transcripts` to make a test pass.** Update a transcript only when the
  behaviour change is intended, and say in the commit, and in the pull request, which transcripts
  changed and why. CI never updates them. A schema failure can't be updated away: fix the server or
  the spec.
- Other tests go through real boundaries too: HTTP, a fake IMAP, CalDAV or iCloud server, a
  scripted Codex. Don't test private methods or mirror the code's structure in mocks.

## Code shape

- Services are classes whose collaborators come in through `__init__`; members that aren't the
  service's interface start with `_` (pyright strict flags outside use). Interfaces are
  `typing.Protocol`, so a test's fake only needs the methods it uses. Composition, not inheritance;
  inheritance only for exception hierarchies.
- All data is frozen, strict Pydantic: protocol models inherit `ProtocolModel`, internal ones set
  `frozen=True, strict=True`. Collections in signatures are `Sequence`, `Mapping` and tuples.
- Failures raise exceptions from the `ItoError` hierarchy, turned into protocol errors in one place.
  Return a typed union (`Event | None`, `Placed | OneOf`) only for an outcome callers meet often,
  and handle it with `match` and `assert_never`.
- Concurrency is asyncio with `TaskGroup` and `asyncio.timeout`: no task outlives what started it,
  and every wait on another process or the network has a deadline.
- No `Any` in a signature, no `# noqa`, no `# type: ignore`. A rule that's wrong for a file is
  ignored for that file in `pyproject.toml`, with a comment saying why.
- A change of schema is a new migration at the end of the list; never edit a shipped one.
- Every change the app sees is an event appended in the same transaction that updates what's built
  from it. Don't write those tables anywhere else.
- Disabled, not degraded: when something can't work, show it as a problem and stop; never fall back
  to a worse answer or a templated message. Don't swallow errors: log them, or raise.

## Speed: what the app waits on

Divy feels two things: how long a screen takes to fill, and how long Kumo takes to start replying. A
request should take single-digit milliseconds on a box with months of data, and nothing may stop
the server answering everyone else. These rules come from reviews of the TypeScript server and from
the December 2026 blackouts, where a location upload rebuilt every past day, one fsync per day.

- **Small input, small work.** A request never does work proportional to all of history. When
  something must be recomputed from scratch, it happens once, off the request path, in one
  transaction.
- **Writes cost an fsync each** (`synchronous = FULL` is the durability promise; don't lower it).
  Group writes in one transaction, and don't write on a read, not even a "last used" time.
- **Never start a process on a read.** Starting `git` costs 5 to 50 ms; read what you need from
  files.
- **No query per item.** Read the set once, build a dict, look up in it.
- **Every query on a growing table uses an index.** Check new queries with `EXPLAIN QUERY PLAN`:
  `SCAN` on a table that grows forever is a bug unless the order and a `LIMIT` stop it early.
- **Read only what you use**: `LIMIT` to what you'll show, select the columns you need, never load
  a table to count it.
- **Keep what's expensive only with exact invalidation**: cleared on every write path (a
  rolled-back transaction included) and bounded in size. Prefer making the work cheap.
- **Nothing made per thing is kept forever**: per side thread, page or request, let it go when idle,
  or bound it.
- **What goes to the model each turn drives time to first token.** Keep what's in mind stable: no
  clock, no "3 hours ago" or "now", only absolute times; the time and weather go in their own short
  line each turn. Prefer a skill file Kumo reads when it needs it, and measure before and after.

## Measuring

Measure before and after, on data shaped like months of use: seed a throwaway `ITO_HOME` with
fictional data (thousands of turns, a few hundred memory pages, 90 days of places), start the server
on it with the demo engine, warm it once, then time the endpoints the app calls and profile the slow
ones (`py-spy record`, or `python -m cProfile`). Run before and after side by side, alternating, as
other load on the machine moves the numbers more than most changes do. Delete the seed when done.
