# Rules for agents working on ito-core

ito-core is the server: TypeScript on Node 24, SQLite through `node:sqlite`, memory as a git
repository of Markdown, and Codex as the engine. The iPhone app is ari-ios. Divy is the owner and
only user. The README explains how it fits together; this file is the rules, most of them learned
the hard way.

## Git, pull requests and the public repo

- Conventional Commits, header at most 72 characters, a body that says why. Pull request title at
  most 66 characters; body sections `## Why`, `## What changes` (short bullets for someone who knows
  nothing of the planning) and `## Calls I made`.
- No AI attribution anywhere: no `Co-Authored-By` naming an AI tool, no "Generated with" line. The
  commit-msg hook and CI reject it, and this overrides any tool's default. Never `--no-verify`.
- Open pull requests against `main`; never push to `main` and never merge. Don't bump the package or
  protocol version: that happens at a release.
- This repository is public. No real-life names: not Divy's employers, recruiters, companies he
  applies to or people he knows. Use the fictional set already here (Northwind, Halcyon, Kestrel,
  Quillfield Dental, Mira, Leo, Omar, Tilly, Clara Voss, Sam at Halcyon). Nothing from Divy's memory
  or mail goes into code, tests, samples or pull request text.

## Before you push

- Run what you touched while you work, and everything once at the end: `npm run typecheck`, `npm run
  lint`, `npm run format:check`, `npm run check:spec`, `npm run check:transcripts`, then `npm test`.
- Start long runs (the full suite, CI after a push) in the background and keep working; never sleep
  or poll on them. If something fails twice for a reason that isn't your change, stop retrying, say
  so and let CI judge.
- Markdown is checked in CI too (markdownlint, spelling, links). Prettier skips `*.md`, so wrap
  prose at 100 columns by hand.
- Known local failures, not yours: five Codex tests (codex-engine tool/ask/resume, capability-agent
  twice) on a machine with a managed Codex config; transcripts 29 and 47 and one voice test flake
  under load.
- Clean up: your `node_modules` in throwaway worktrees, temp folders, and any demo server you
  started.

## The protocol comes first

- Commands are in `protocol/openapi.yaml`, events in the JSON schemas beside it, promises in
  `guarantees.md`. Change those first, then `npm run generate` and commit the regenerated
  transcripts and `protocol/types.ts`; CI fails when they're stale.
- Apps ignore fields they don't know, so adding is fine; renaming, removing or changing a meaning is
  not, without a version change at release. A speed fix never needs a protocol change; if it seems
  to, list it instead.

## Code shape (the lint enforces it)

- Arrow functions, named exports, imports through `#` subpaths, no `let`, classes or mutation. State
  lives in `createCell` (`src/cell.ts`). There are no `eslint-disable` comments: an exception is a
  file override in `eslint.config.js` with a comment saying why, as for `src/cell.ts` and
  `src/memory/vectors.ts`.
- A change of schema is a new migration at the end of `src/store/migrations.ts`; never edit a
  shipped one.
- Every change the app sees is an event appended in the same transaction that updates its projection
  (`store.ts`'s `transaction`). Don't write projection tables anywhere else.
- Disabled, not degraded: when something can't work, show it as a problem and stop; never fall back
  to a worse answer or a templated message. Don't swallow errors: log them with `info(message, {
  error })`, which `ito logs --problems` finds, or return a `Result` failure the caller must handle.

## Speed: what the app waits on

Divy feels two things: how long a screen takes to fill, and how long Kumo takes to start replying. A
request should take single-digit milliseconds on a box with months of data. These rules come from a
review that found People taking half a second and Life's search 0.7 s on a realistic, fictional data
set.

- **Never start a process on a read.** Starting `git` costs 5 to 50 ms, and memory runs its work one
  at a time, so a request that checks HEAD several times waits for all of them, and for any write in
  progress. HEAD is read from the repository's files (`readHead` in `src/memory/thread.ts`); keep it
  that way.
- **No `new Intl.DateTimeFormat` in code.** Making one costs about 50 µs; the day helpers run
  thousands of times a request. Use `dateFormat` from `src/date-format.ts` (lint rule).
- **No query per item.** Don't `prepare` inside a `map`, `filter` or `find` callback (lint rule),
  and don't call a helper that queries or parses a whole table once per item. Read the set once,
  build a `Map`, look up in it. The places list used to parse every place again for each place and
  each visit.
- **Every query on a growing table uses an index.** `events`, `messages`, `turns`, `steps`,
  `memory_chunks`, `location_points`, `location_visits` and `done` grow forever. Check new queries
  with `EXPLAIN QUERY PLAN`: `SCAN` on one of these is a bug unless the scan order and a `LIMIT`
  stop it early. A new index is a new migration.
- **Read only what you use.** `LIMIT` to what you'll show or need to decide (the event stream reads
  at most one more event than it replays); select the columns you need; never load a table to count
  it.
- **`node:sqlite` blocks.** Every query stops the event loop, the event stream included. Anything
  that takes more than a few milliseconds belongs off the request path: worked out when the data
  changes, or kept.
- **Writes cost an fsync each.** `synchronous = FULL` is the durability promise; don't lower it.
  Group writes in one transaction, keep the 100 ms coalescing of streamed text
  (`limits.coalesceMs`), and don't write on a read.
- **Keep what's expensive only with exact invalidation.** A cache is cleared on every write path, a
  rolled-back transaction included (see the places kept in `src/location/records.ts`), and bounded
  in size. Prefer making the work cheap to keeping its result.
- **Hot numeric loops** go in `src/memory/vectors.ts`, the one place a plain `for` loop is allowed.
- **What goes to the model each turn drives time to first token.** Kumo's instructions are about
  21,000 characters, and what's in mind (side threads, today so far, the in-mind pages, the Desk
  line, and more) is injected as a developer message whenever it changes. Each copy piles up in
  the conversation until compaction, so keep it stable: no clock, no "3 hours ago" or "now", only
  absolute times. The time and the weather go in `<now>`, a separate line of about 30 tokens sent
  with every turn (`EngineContext.now`). Anything added to what's in mind is paid again whenever it
  changes: prefer a skill file Kumo reads when it needs it, and measure the size before and after.

## Measuring

Measure before and after, on data shaped like months of use: seed a throwaway `ITO_HOME` with
fictional data (thousands of turns, a Thread of a few hundred pages, 90 days of places), start the
server on it with the demo engine, warm it once, then time the endpoints the app calls and profile
the slow ones with `node --cpu-prof`. Delete the seed when you're done.
