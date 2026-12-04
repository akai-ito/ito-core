# Slice 0: the foundation

The first slice of the Python rebuild is tooling only: no server runs yet. It sets up how the code
is built, checked and tested, so every later slice lands on the same ground. This guide explains
each piece and why it was chosen. Later slices each get a guide like it.

## What's in the repository now

```text
ito-core/
├── pyproject.toml      the project: dependencies, entry point, and every tool's settings
├── uv.lock             the exact version of every package, for every platform
├── .python-version     3.14, the Python uv installs
├── src/ito/            the server's package (only the CLI and the protocol models so far)
│   ├── cli.py          the `ito` command
│   └── protocol/       models generated from protocol/
├── tests/
│   ├── protocol/       the spec is valid; the models accept what the transcripts carry
│   └── support/        shared test code: the spec as data, the golden-transcript recorder
├── protocol/           the contract with the app: openapi.yaml, schemas, transcripts
├── agent/              Kumo's instructions and skills (unchanged)
└── voice/              the voice sidecar, its own uv project on Python 3.12 (unchanged)
```

The TypeScript server was removed in the first commit, so this branch only ever holds the new
system. `main` still has it, and it's what the port reads from.

## uv: one tool for Python, packages and running things

uv replaces what used to take several tools (pyenv, pip, venv, pip-tools, pipx). Compared with Node:
`pyproject.toml` is `package.json`, `uv.lock` is `package-lock.json`, and `uv run` is `npx`.

- **It installs Python itself.** `.python-version` says 3.14, and uv downloads a standalone build
  if the machine doesn't have one. The box needs no Python from apt.
- **`pyproject.toml` says what's acceptable; `uv.lock` says what's used.** Dependencies are lower
  bounds (`pydantic>=2.14.4`); the lock records the exact version and file hashes of every package,
  for every platform. `uv sync` makes `.venv/` match the lock; `uv sync --frozen` (CI) refuses to
  change the lock, so CI tests exactly what was committed.
- **`uv run <command>`** runs inside that environment, syncing it first if needed.
- **Dependency groups** keep tools out of the server: `[dependency-groups] dev` holds pytest, ruff,
  pyright and the generators, which production never installs.

Voice stays a separate uv project because one lock file means one Python version, and voice needs
3.12 for PyTorch.

### The package

The code lives in `src/ito/`, not `ito/` at the top level. With this "src layout", tests import the
installed package, never a folder that happens to be in the working directory, so a file that's
missing from the package fails in tests too. `py.typed` is an empty marker that tells type checkers
the package ships its own type hints. `[project.scripts]` turns `ito.cli:main` into the `ito`
command; Typer builds its commands and help from type hints.

## Ruff and pyright: two kinds of checking

- **Ruff** is a linter and formatter (written in Rust, so it checks the whole repository in
  milliseconds). Every rule is on; the few ignored in `pyproject.toml` each carry a comment saying
  why. Each rule has a page explaining itself, such as
  [D401](https://docs.astral.sh/ruff/rules/non-imperative-mood/), which is why docstrings here start
  with a verb ("Compare a recording…").
- **Pyright** checks types, in strict mode: every value must have a known type, so a library with
  incomplete hints shows up as "partially unknown". Python itself never checks hints at run time;
  pyright is what makes them mean something. Strict mode is the nearest match to the strict
  TypeScript it replaces.

There are no `# noqa` or `# type: ignore` comments. When a rule is wrong for a file, it's switched
off for that file in `pyproject.toml`, with a comment, so every exception is in one place.

## Protocol models, generated

`protocol/` stays the one source of truth for what crosses the wire. `uv run datamodel-codegen`
reads `openapi.yaml` and the schemas it points at, and writes `src/ito/protocol/models.py`: 331
Pydantic models, one per schema. CI generates them again and fails if the committed file differs, so
the server can't drift from the spec the app is built against.

```mermaid
flowchart LR
  spec["protocol/openapi.yaml + *.schema.json"] -->|datamodel-codegen| models["src/ito/protocol/models.py"]
  spec -->|copied into| app["ari-ios"]
  models --> server["the server's requests, answers and events"]
```

Every model inherits `ProtocolModel` (`src/ito/protocol/base.py`):

- **`frozen=True`**: a value can't be changed after it's made; you make a new one. Pydantic raises
  if anything assigns to a field.
- **`strict=True`**: no silent conversions. In Pydantic's default "lax" mode, `"12"` quietly becomes
  `12`; strict refuses it. Parsing JSON text still reads ISO times and UUIDs from strings, because
  that's how JSON carries them.
- **`extra="ignore"`**: unknown fields are dropped, as the protocol asks of both sides, so a newer
  app can still talk to an older server.
- **Aliases**: a field called `from` in JSON is `from_` in Python (`from` is a keyword), and is
  written back as `from`.

Measured on 3.14, building a validated Pydantic model costs about 470 ns against 350 ns for a plain
dataclass: Pydantic's core is written in Rust. That's why everything is Pydantic.

Two rough edges come from the spec, not the generator, and can be fixed as the protocol is
redesigned: anonymous inline objects get numbered names (`Event2`, `Ask2`), and `Event` is a plain
union, so Pydantic tries each member until one fits. A test checks every event lands on the member
its `type` names.

### The YAML 1.1 trap

YAML 1.1 reads `on`, `off`, `yes` and `no` as booleans; YAML 1.2 only reads `true` and `false`. The
spec is written as 1.2 and has states called `on` and `off`. PyYAML follows 1.1, so the tests read
the spec with `Yaml12Loader` (in `tests/support/spec.py`): a safe loader with 1.2's booleans.
Reading the spec with `yaml.safe_load` would quietly turn those states into `True` and `False`.

## Spec checks

Redocly, a Node tool, used to lint the spec. The same checks are now pytest tests
(`tests/protocol/test_spec.py`): `openapi.yaml` is valid OpenAPI 3.1, every schema file is valid
JSON Schema 2020-12, operation ids are unique, every operation has a summary and a success, path
parameters are declared, and every example validates against its schema. They found one example
Redocly had let through.

## Golden transcripts

The app and the server agree through transcripts: recorded exchanges the app's tests replay. They
used to be built by about 11,000 lines of hand-written TypeScript and checked in as long one-line
JSON steps, so nobody reviewed them, and a small change rewrote whole lines across many files.

Now a scenario records what the real server does (`tests/support/golden.py`):

1. A scenario is a small pytest test, one behaviour each, that drives the server through HTTP. Its
   docstring's first line is the title and the rest is the summary.
2. An httpx client with recording hooks notes every request the test sends and every answer it
   gets. Each step is checked against the spec as it's added: the request body against the
   operation's schema, the answer against the schema for its status, events against the events
   schema. An answer the spec doesn't allow fails at once, with where and why.
3. The recording is written as pretty JSON, one field per line, and compared with the committed file
   (`protocol/transcripts/<domain>/<name>.json`). A difference fails with a diff.
4. When the change is intended, `uv run pytest --update-transcripts` writes the new recording, and
   the diff is reviewed like code: a new field shows up as one added line.

```text
tests/scenarios/test_connect.py::test_wrong_token_then_right
        │  drives the server over HTTP; every step checked against the spec
        ▼
protocol/transcripts/connect/wrong-token-then-right.json   ← committed, reviewed, replayed by the app
```

Recordings come out the same every run because the server under test gets a fake clock (time moves
only when the test says so) and predictable ids, not because anything is scrubbed afterwards. The
one exception is versions: the protocol and server versions become `{protocol}` and `{version}`, so
a release no longer touches every transcript.

Snapshot tests have one well-known failure: whoever runs them can bless a broken change by updating
the snapshot. That matters more when agents write code. So CI never updates transcripts, the rules
for agents forbid updating one without saying why, every changed transcript is listed in its pull
request, and the schema checks can't be updated away.

The old JSONL transcripts stay in `protocol/transcripts/` until each domain's scenarios record their
replacements; the model tests still read them.

Not done yet, and coming with the server in slice 1: recording the event stream (server-sent
events), noticing a transcript no scenario records any more, and Schemathesis, which generates
thousands of requests from the spec and checks every answer conforms.

## CI

Each pull request runs, besides the shared checks for commit messages, Markdown and workflows:

| Job | Runs |
| --- | --- |
| Ruff lints | `ruff check` |
| Ruff formatting | `ruff format --check` |
| Pyright (strict) | `pyright` |
| Tests pass | `pytest`: spec checks, models, the recorder |
| Generated models are current | `datamodel-codegen`, then a diff against the committed file |

A small composite action (`.github/actions/python`) installs uv, Python and the locked dependencies
for each job. Dependabot keeps `uv.lock` and the workflows' actions up to date.

## Next

Slice 1 is the store and the event stream: SQLite, migrations on the same schema so the box keeps
its data, the event log and what's built from it, the live stream and its replay, and the first
running server. That's where the question of what runs on the request path, and what doesn't, gets
decided.
