# <img src="https://raw.githubusercontent.com/akai-ito/.github/main/profile/mark.svg" width="34" alt=""> Ito

**A companion for your whole life that you run on your own machine, with a native iPhone app.**

[![CI](https://github.com/akai-ito/ito-core/actions/workflows/ci.yml/badge.svg)](https://github.com/akai-ito/ito-core/actions/workflows/ci.yml)

> [!NOTE]
> This branch is rebuilding the server in Python, a slice at a time, and the rest of this README
> still describes the TypeScript server on `main`, which is what runs today. [Tests](#tests) says
> how to work on it.

Life is scattered across mail, calendars, places and your own head, and it needs following up
long after any one conversation ends. Ito is an agent that lives with it. Kumo, the agent, reads
your mail as it arrives, keeps your calendar and plans, remembers what you tell it in a git
repository you own, and comes back to things on its own when they need you. Each night it dreams
over the day: it tidies its memory, plans tomorrow and writes your journal. If you let it, it
learns your places from your phone's trail and links the people in your life to your contacts.
You talk to it in one continuous conversation in the iPhone app, which also has a Desk for what's
waiting on you and Life, for your days, places, people and what's going on. Kumo drafts, files and
schedules, and records each action with an undo. It never sends mail, and the bigger steps wait
for your go-ahead.

This repository, **ito-core**, is the server: the agent loop, a durable event log, the client API,
memory and the dream, mail and calendar, places and people, capabilities and the voice sidecar. The
iPhone app is [ari-ios](https://github.com/akai-ito/ari-ios); Ari is its name in the code.

<p align="center">
  <img width="200" alt="The Desk at 07:40: Kumo, the moon from last night's dream, and 2 for you"
    src="docs/images/desk.jpg">
  <img width="200" alt="The chat: a reply with Kumo's trail, two side threads and a table"
    src="docs/images/chat.jpg">
  <img width="200" alt="The moon's page: last night's dream, replayed as a weave, line by line"
    src="docs/images/last-night.jpg">
  <img width="200" alt="Life, Going on: matters, projects and goals as threads beside time"
    src="docs/images/going-on.jpg">
</p>
<p align="center"><sub>The Desk, a reply with Kumo's trail and side threads, the record of last
night's dream, and Life's Going on. Every name and detail is fictional: the app's own samples and
the server's demo engine.</sub></p>

> [!NOTE]
> Ito is a personal project, in use by its author on his own home server. It's single-user by
> design and not packaged for others yet: you run the server from a clone, and build the app in
> Xcode. Nothing here has had an outside security review.

## What works today

- **One live conversation, with side threads.** Replies stream as they're written, with a trail
  of what Kumo is doing, a Stop that works at once, and messages sent while it's busy steering the
  turn or waiting their turn. A subject of its own goes in a side thread, a conversation of its own
  that runs beside the main chat. Where an answer has shape, it shows: tables with verdicts, picks
  with pictures, cards to act on, and pages Kumo made and keeps current. Photos, files and long
  recordings go in with a message; recordings are transcribed on the server.
- **Sharing.** What you send from the phone's share sheet (a link, text, photos or files, with your
  thought) is on disk at once. The server reads the link's page, and Kumo puts the share in the
  open thread it belongs to, or starts one, and answers there.
- **Mail.** iCloud, Outlook or Gmail over IMAP. Kumo reads each new mail as it arrives, puts
  bookings on your calendar, and drafts replies in your voice into your Drafts folder. It never
  sends mail.
- **Calendar and contacts.** iCloud over CalDAV and CardDAV: events, holds and invite answers,
  Kumo's own calendar for its plan of your day and its guesses, and contact details kept current.
- **Places.** Off until you turn them on in the app. Then the phone's trail (iOS's visits, its
  significant changes, and GPS only while you're moving) comes to the box in batches, and your
  photos' dates and places can seed the past. The box gathers visits into places ranked by true
  hours, finds home and your trips, and keeps each day's hours as heat on a map grid, so a week or
  a year is a cheap sum. Arriving and leaving wake Kumo as a new mail does; mostly it keeps a note
  for the dream, and a place it can't name becomes a question. It all stays on your machine, and
  you can forget a day, a range or everything.
- **People.** Kumo's People pages linked to their iCloud Contacts cards (on sure evidence, or after
  asking "Is this Omar from your contacts?"), listed by circle in your order with when you last
  saw them and what's coming up, all from evidence, never from tracking anyone.
- **Life.** One search over everything, with Kumo's answer first; your days by day, week, month
  and year, each day a thread of places, with Kumo's line on each range and the chapters of your
  life as spans; your places and trips; Going on, where what's in motion, your projects and your
  goals run as threads beside time, with what Kumo is working on right now; and the pages Kumo
  made. Things in motion (roles you're pursuing, training blocks, trips) are structured documents
  that Kumo changes a part at a time as you talk, and ends with an honest outcome.
- **Memory.** The Thread, a git repository of Markdown pages and a journal that you can read
  without Ito, with search over it and past conversations, and an optional backup to a private
  GitHub repository. Kumo keeps the chapters of your life there, and shows what it knows about you
  in short: your portrait, how to help you, your tastes and what it learnt lately.
- **Understanding you.** Kumo's learning tracks, with a few quiet questions on them: what it
  already understands, the missing piece and why it would help, answered with a tap, your words or
  your voice. Nothing about them is due or loud, and what you correct becomes evidence there too.
- **Follow-through.** Kumo sets itself wake-ups, wakes on new mail, calendar changes and your
  comings and goings, and messages you when something is worth saying. Every turn and wake-up
  starts from Today so far, one short account of the day across every conversation, so nothing is
  asked twice. Every action it takes is recorded, with an undo where there can be one.
- **The dream.** Once a day, at a time you set, Kumo looks back over the whole day and puts it in
  order: it tends memory, plans tomorrow, and writes your journal as your own diary, then leaves a
  record of what it planned, tidied, noticed and saved for you that you can take back line by line.
  Dream now runs an extra one.
- **Kumo's browser.** A Chromium on the server, headful on a virtual display, that Kumo browses
  for you. A login, a code, a CAPTCHA or a payment streams to the phone for you to take over, and
  money and logins always take your own tap.
- **Full access.** Kumo's commands run in a sandbox. Turned on in the app, after Face ID, full
  access lifts it from Kumo's next turn, in the chat, in the background and in the dream, until you
  turn it off.
- **Voice.** Calls with Kumo through CallKit, with speech recognition and synthesis on the server's
  own GPU.
- **Notifications.** Every message notifies, encrypted so that Apple's push service only carries
  ciphertext.

Not built yet: model-behaviour evals and tracing, local models, a light mode and iPad layout,
TestFlight builds, and clients beyond the iPhone.

## Try it in five minutes

The demo engine answers from scripts instead of a model, so you can see the server work, and the
app against it, with no accounts. You need Node 24.

```sh
git clone https://github.com/akai-ito/ito-core.git
cd ito-core
npm ci
export ITO_HOME="$HOME/.ito-demo"     # keeps the demo apart from a real install in ~/.ito
node bin/ito.ts serve --engine demo   # the first run, in a terminal, prints a token once
```

In a second terminal, with that token, watch the event stream:

```sh
export TOKEN=ito_...
curl -N -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8787/v0/events
```

And in a third, send a message. The stream shows the message accepted, the turn starting, Kumo's
steps, the reply arriving piece by piece, and `turn.ended` with `completed`:

```sh
curl -H "Authorization: Bearer $TOKEN" -H "content-type: application/json" \
  -d "{\"id\":\"$(node -p 'crypto.randomUUID()')\",\"text\":\"Plan the Florence trip, I'm busy\"}" \
  http://127.0.0.1:8787/v0/messages
```

A message with *trip* in it starts a sample trip, which shows in the app's Going on, *busy* walks
a trail of steps, *mail* puts a sample draft on the Desk, *plan* lays out a sample day, *menu*
answers with a table and picks, *guide* makes a page, *approve* asks for an approval, and *fail*
and *long* try a failure and Stop. To see it in the app, build
[ari-ios](https://github.com/akai-ito/ari-ios#build-and-run) for the Simulator and connect it to
`http://127.0.0.1:8787` with the same token. The demo engine doesn't dream, and it has no places or
people; the app's own samples show those without a server.

## How it fits together

```mermaid
flowchart TB
  subgraph phone["iPhone"]
    app["Ito app<br/>ari-ios: SwiftUI and AriKit"]
  end
  subgraph box["Your machine: ito-core on Node 24"]
    api["Client API<br/>commands · event stream · calls"]
    turns["Turns<br/>one conversation"]
    store[("SQLite<br/>event log · projections · wake-ups")]
    kumo["Kumo in the background<br/>wake-ups · mail · calendar · places · the dream"]
    engine["Engine seam"]
    codex["codex app-server<br/>child process, sandboxed"]
    tools["Ito's tools<br/>MCP server · ito commands"]
    thread[("Thread<br/>git repo of Markdown")]
    caps["Capabilities<br/>one process each"]
    voice["Voice sidecar<br/>Python on the GPU"]
  end
  models["OpenAI models<br/>through your Codex sign-in"]
  accounts["Your mail, calendars<br/>and contacts"]
  apns["Apple Push"]
  github["GitHub<br/>memory backup · reports"]

  app <-->|"HTTPS over Tailscale"| api
  api --> turns --> engine
  api --> store
  turns --> store
  kumo --> engine
  engine -->|"JSON-RPC on stdio"| codex --> models
  codex -->|"MCP over HTTP"| tools
  tools --> thread
  tools --> caps
  tools --> accounts
  accounts -->|"IMAP IDLE · CalDAV"| kumo
  api --> voice
  store -->|"encrypted pushes"| apns --> app
  thread -.->|"optional push"| github
  caps --> github
```

The app is a thin client: it renders what the server says and keeps its own copy only of what you
haven't sent yet. The server is one Node process that owns the conversation, and it runs Codex,
each capability and the voice as child processes, each speaking JSON-RPC over its pipes.

| Where | What's there |
| --- | --- |
| [protocol][protocol] | The client API: OpenAPI for commands, JSON Schema for events, the guarantees and the golden transcripts |
| [src/http][src/http], [src/store][src/store] | The routes, the event stream and the SQLite event log with its projections |
| [src/turns][src/turns], [src/threads][src/threads] | One turn at a time in each conversation, the main chat and every side thread: routing, Stop, steering, asks, approvals, crash recovery, and the backstop for background work |
| [src/shares][src/shares] | What you share from the phone's share sheet: the link's page read on the box, and Kumo's call on which thread it belongs in |
| [src/engine][src/engine] | The engine seam, the Codex adapter and the scripted engine for tests and the demo |
| [src/tools][src/tools], [src/capabilities][src/capabilities] | The MCP server, the `ito` commands and skills, and the capability host |
| [src/memory][src/memory] | The Thread, recall and backup |
| [src/dream][src/dream], [src/day][src/day] | The night's dream and its record, Today so far, and the picture of your day |
| [src/recordings][src/recordings], [src/files][src/files], [src/made][src/made] | Recordings transcribed on the box, files Kumo shows at one version, and pages Kumo makes |
| [src/mail][src/mail], [src/calendar][src/calendar], [src/contacts][src/contacts] | IMAP, CalDAV and CardDAV, drafts and Kumo's calendar |
| [src/location][src/location] | The phone's trail: visits gathered into places, home, trips, the heat by map cell, comings and goings, and Kumo's read-only tools over them |
| [src/people][src/people] | People pages linked to Contacts cards, circles in your order, and the evidence behind last seen and time together |
| [src/life][src/life], [src/motion][src/motion] | Life's search, days, Going on and what Kumo knows about you, and the things in motion |
| [src/wakeups][src/wakeups], [src/desk][src/desk], [src/work][src/work] | Wake-ups, the Desk, and Kumo's work log, learning tracks and Understanding you |
| [src/hands][src/hands], [src/access][src/access] | Kumo's browser beyond its tools (the live view on the phone, takeover, commit cards), and Full access |
| [capabilities][capabilities] | The capability SDK, the Browser, Reports and a sample |
| [agent](agent) | Kumo's instructions and the skill files it reads on demand |
| [voice](voice) | The voice sidecar: turn detection, speech recognition and synthesis |

## Engineering decisions

### A protocol first, tested from both sides

Commands go in over HTTP and one resumable event stream comes out. The [protocol][protocol] is
written down before the code: OpenAPI 3.1 for the commands, JSON Schema for the events, numbered
[guarantees][protocol/guarantees.md] the server keeps, and a golden transcript for each scenario.
The transcripts are generated from scenario code ([scenarios.ts][protocol/tools/scenarios.ts]), so
a changed field changes every transcript it touches, and CI fails if they're stale or don't match
the spec. The server replays every transcript through its real HTTP API, and the app replays the
same files, pinned to an ito-core commit, into its own store. That contract is what let the server
and the app be built side by side.

### Durable events and a resumable stream

Every change is an event, appended in the same SQLite transaction (Node's built-in `node:sqlite`)
that updates the tables the API reads from ([store.ts][src/store/store.ts]). The server confirms a
command only once it's on disk. Each message carries an id the app chose, checked in the accepting
transaction, so a retry can never make a second copy. The app reconnects with `Last-Event-ID` and
gets every later event once; when the server can't continue from that cursor (too far behind, or
restored from a backup) it sends a fresh snapshot and says why, rather than resuming from the wrong
place ([events.ts][src/http/events.ts]). Turns outlive connections, and on startup a turn a crash
left open is ended as interrupted, keeping the text it had.

### Codex as the engine, behind a small seam

The agent runs on OpenAI's Codex, driven as `codex app-server` over JSON-RPC, with TypeScript
bindings generated from the pinned Codex version (CI checks they're current). Everything else
talks to an `Engine` of twelve functions ([engine.ts][src/engine/engine.ts]): start a turn, steer it,
interrupt it, answer an approval, a structured completion, and a piece of background work. Codex's
own protocol stops at the adapter ([codex-engine.ts][src/engine/codex/codex-engine.ts]), the words
on Kumo's trail come from Ito's own tables rather than from Codex, and a scripted engine stands in
for tests and the demo. The main chat and each side thread are long-lived Codex threads in a
`workspace-write` sandbox, or none while you've given Kumo full access, set afresh on every turn;
background work and quick judgements run in short-lived threads of their own.

### Side threads, each a conversation of its own

The main chat is your life with Kumo; a subject of its own goes in a side thread beside it. Each
thread is a conversation of its own on Codex, with its own turns, so talking in one never steers
another aside, and threads run at the same time ([lanes.ts][src/threads/lanes.ts]). A thread sees
the in-mind pages plus a short digest of the main chat and the other open threads, written from the
store, never by a model ([threads.ts][src/threads/threads.ts]). Kumo branches one with a tool when a
message is a clear one-off, a new subject or long work, moving the message in; replying to a message
in the main chat starts one under it, and the app can start one too. Kumo marks a thread done when
it's settled, and its background work comes back to an open one by posting there. Threads replace
the old topic labels; earlier messages stay in the main chat as they were.

### Tools: a small MCP surface, the rest as commands and skills

Ito runs its own MCP server, which Codex calls back into. A test keeps the tools in front of the
model on every turn to at most 20 ([installed.test.ts][test/installed.test.ts]). Larger areas, such
as mail and contacts, are `ito mail ...` and `ito contacts ...` commands the agent runs in its
shell, described in a skill file it reads only when it needs it ([groups.ts][src/tools/groups.ts],
[agent/mail.md](agent/mail.md)), so they cost a line of context until then. A capability is one
typed definition with Zod schemas ([capabilities/sdk][capabilities/sdk]), and from it the server
makes a command, an MCP tool where it's needed, a setup sheet in the app and a step on the trail.
Each capability runs as its own process with only its own setup values, and the host restarts one
that crashes with backoff, giving up after five crashes in ten minutes
([restarts.ts][src/capabilities/restarts.ts]).

### Actions that wait for you

<img align="right" width="200" alt="Kumo asking before it acts: Go ahead or Not now"
  src="docs/images/approval.jpg">

- **Approvals pause the turn.** An action that needs your approval, such as a capability filing a
  public report, or a Codex app asking through an MCP elicitation, waits inside the running turn
  with what it would do; your answer resumes it, and Stop cancels it. An approval can only send out
  pictures you sent ([approvals.ts][src/capabilities/approvals.ts]).
- **Questions end the turn.** When Kumo asks you something, its turn ends and the question waits,
  across restarts, until you answer.
- **Mail is drafts only.** There's no code path that sends mail: replies go into your Drafts folder
  with a card on the Desk, for you to send from Mail. Moving more than 25 mails at once waits for one
  Apply on the Desk ([mail.ts][src/mail/mail.ts]), and merging or deleting a contact waits for a
  question there.
- **Everything is recorded.** Each action Kumo takes goes into its work log with its reason and an
  undo where there can be one. "That was wrong" undoes it, keeps what to do differently on a memory
  page, and steps back how much Kumo does in that area on its own.

### Memory you can read without Ito

<img align="right" width="200" alt="What I know about you: portrait, how to help you, tastes"
  src="docs/images/what-i-know.jpg">

The Thread is a git repository of Markdown pages with YAML front matter: people, groups, goals,
projects, places, topics and a journal, plus a portrait of you, what's going on now and how you like
to be helped. Each write is a commit, made one at a time through a queue, so history and diffs come
free and the app shows what changed ([memory.ts][src/memory/memory.ts],
[thread.ts][src/memory/thread.ts]). Recall is hybrid: SQLite FTS5 and a small embedding model run on
the CPU, merged by reciprocal rank fusion ([recall.ts][src/memory/recall.ts]). Memory stays out of
the event log: a step names the pages Kumo used, never what they say. The backup pushes to a private
GitHub repository through a GitHub App installed on that one repository, and it only ever
fast-forwards, refusing rather than merging when both sides changed. What Kumo knows about you
comes back in short, for the app: the portrait, how to help you, your tastes and what it learnt
lately, written on the quick model and kept until the pages they come from change
([about-you.ts][src/life/about-you.ts]).

### Follow-through from four building blocks

There are no cron jobs, fixed check-in times or rules about when to speak. Kumo decides, from four
building blocks the server holds it to ([guarantees][protocol/guarantees.md#how-kumo-decides-to-speak]):

1. **It messages you**, one message per thing, and every message notifies.
2. **It sets itself wake-ups**, stored in SQLite: a concrete time, what it's for and why, how it
   repeats in your time zone, and where it came from. When one comes due, Kumo looks first, then
   messages you, moves it or drops it ([wakeups.ts][src/wakeups/wakeups.ts]).
3. **It wakes on what happens:** a new mail over IMAP IDLE, a change on your calendars (polled over
   CalDAV), arriving at a place or leaving it, or a move to another time zone.
4. **It acts and records**, as above. The Desk's cards are the same in the chat: once you settle
   one there, Kumo answers, changes or clears it, and a card that only mattered until a moment
   leaves by itself then.

When Kumo's model can't act, nothing templated goes out in its place: what was due waits, the
problem shows in the app, and Kumo catches up once the model answers.

### A dream each night, and the day joined up

<img align="right" width="200" alt="Kumo dreaming at 04:06, a name drifting up as dots"
  src="docs/images/dreaming.jpg">

Each conversation sees only its own slice, so on its own nothing joins the day up: a check-in
comes twice, or a question already answered in another thread is asked again. Two things join it:

- **Today so far.** Every turn and every piece of background work gets one short account of the
  day across the main chat and every side thread, with what Kumo did and what's next. It's written
  from the store as it is, newest first and bounded, so it never goes stale and costs no model call
  ([today.ts][src/day/today.ts]).
- **The dream.** Once a day, at a fixed local time, Kumo looks back over everything since its last
  dream, each source digested to a few lines ([digest.ts][src/dream/digest.ts]): the conversations,
  the day's notes, mail you read or sent, your calendars and what it did in the background. It
  tends memory to a style guide, reconciles tomorrow (its blocks, its guesses and its wake-ups),
  writes each day's journal entry in your voice, and folds lasting lessons into how to help you
  ([dream.ts][src/dream/dream.ts]). It leaves a record of what it planned, tidied, noticed and
  saved for you, each line pointing at what it changed, with an undo in Done. One dream runs at a
  time, a dream the server was off for runs once it's back, and Dream now never stands in for the
  night's.

### Places, worked out on the box

The phone sends its trail in batches; the box does the rest
([location.ts][src/location/location.ts]). Visits within about 75 m gather into places, ranked by
true hours. Home is where you slept most at 03:00 over the last two months, a day mostly 50 km or
more from home is a day away, and two or more in a row make a trip. Each day's hours are kept by
geohash cell of about 150 m, home included; any coarser cell is a prefix of it, so a week, a month
or a year is a cheap sum, and the map glows on a curve that saturates, so home and the office are
simply full. Arriving and leaving wake Kumo as a mail does, after the moment settles and at most
every 15 minutes, and short stops never do. Kumo reads all this only through read-only tools and
the dream, and you can forget a day, a range or everything. The details are in
[docs/running.md](docs/running.md#places).

### Reliability tests

- **Transcript replay.** Every golden transcript runs through the real HTTP API, with the scripted
  engine and a virtual clock, and responses and events must match exactly
  ([transcripts.test.ts][test/transcripts.test.ts]).
- **A real crash.** The server runs as a child process and is killed with `SIGKILL` after
  confirming a message; on restart the message is there, the reply ends as interrupted with its
  text, and no capability process is left behind ([crash.test.ts][test/crash.test.ts]).
- **The real Codex.** The pinned `codex app-server` runs against a mock model: streaming, steering,
  interrupting, tool calls, asks, failures mapped to typed errors, and resuming after a restart
  ([codex-engine.test.ts][test/codex-engine.test.ts]).
- **Mail against an IMAP server** running in the test ([mail-source.test.ts][test/mail-source.test.ts]).
- **CI** also lints the spec, validates every transcript against it, checks generated files are
  current, and runs strict `tsc`, ESLint with functional rules (no `let`, classes or mutation) and
  Prettier.

What isn't tested: the model's judgement. There's no eval suite for Kumo's behaviour yet, and the
app's UI tests run locally against the demo engine, not in CI.

## Privacy and security

- **Where your data goes.** Everything is stored on your machine, in `~/.ito`, including where
  you've been if you turn places on. What Kumo reads to do its work (your messages, the memory
  pages it uses, the mail it handles, a day or a place it looks at) goes to OpenAI's models through
  your Codex sign-in. Push notifications pass through Apple as ciphertext, sealed
  with AES-256-GCM under a key each phone makes. The server also reaches the weather service with
  a location rounded to about 10 km, if you allow it, GitHub if you turn on backup or Reports,
  Hugging Face once, for model downloads, and the web when Kumo searches or reads a page.
- **Reaching the server.** It listens on `127.0.0.1` only; you reach it over your tailnet with
  `tailscale serve`. API tokens are stored as SHA-256 hashes, a pairing code works once for five
  minutes, and wrong tokens or codes are rate-limited.
- **The agent's sandbox.** Codex runs the agent's commands in its `workspace-write` sandbox, in a
  workspace of their own, with network access. Full access, which you turn on in the app's Settings,
  lifts the sandbox from Kumo's next turn until you turn it off: its commands can then do anything
  your user can on the machine, Ito's own checkout included, with nothing asked first.
- **Secrets at rest.** Mail app passwords, tokens and the APNs key are stored unencrypted in
  `~/.ito/ito.db`, protected only by file permissions. Capability secrets go to the server once and
  never come back to the app. The log stays on the machine and can hold mail subjects.

## Run the server

Ito runs on a Linux machine you own, with Node 24, [Tailscale](https://tailscale.com) to reach it
from your phone, and an NVIDIA GPU if you want voice:

```sh
git clone https://github.com/akai-ito/ito-core.git ~/ito-core
cd ~/ito-core
npm ci --omit=dev
node bin/ito.ts login    # signs Codex in, in Ito's own home
node bin/ito.ts serve    # the first run prints your token, once
node bin/ito.ts pair     # in another terminal: a QR code for the app
```

[docs/running.md](docs/running.md) has the rest: reaching it over Tailscale, the systemd unit,
updating, mail and calendar, voice, memory backup, logs and where Ito keeps its data.

### Notifications

Ari notifies you of every reply, failure, question and message from Kumo, at once and whatever the
hour; your phone's Focus decides what makes a sound. To switch notifications on, create
an APNs key in your Apple Developer account (Certificates, Identifiers & Profiles, then Keys, with
Apple Push Notifications service), download its `.p8` file once, and run:

```sh
node bin/ito.ts push setup --key AuthKey_ABC123DEFG.p8 --key-id ABC123DEFG \
  --team-id <your team id> --bundle-id <Ari's bundle id>
```

The box needs to reach `api.push.apple.com` on port 443. Notifications travel encrypted with a key
each phone makes, so Apple only ever carries ciphertext.

## Tests

You need [uv](https://docs.astral.sh/uv/). It installs Python 3.14 and the locked dependencies.

```sh
uv sync                                  # once, and after pulling
uv run pytest                            # scenarios, transcripts, spec, Schemathesis, tests
uv run ruff check . && uv run ruff format --check . && uv run pyright
uv run pytest --update-transcripts       # accept what scenarios recorded, then review the diff
uv run tools/spec.py                     # regenerate protocol/openapi.json after an API change
uv run tools/migration.py "what changed" # write the next migration after a table change
uv run ito token new && uv run ito serve # a token for an app, then the server (ITO_HOME, ITO_PORT)
```

Scenarios record what crosses the wire as pretty JSON, checked against the spec the server
generates, and fail when it changes.

## Licence

Source-available under your choice of the
[PolyForm Noncommercial](LICENSES/PolyForm-Noncommercial-1.0.0.md) or
[PolyForm Small Business](LICENSES/PolyForm-Small-Business-1.0.0.md) licence; see
[LICENSE.md](LICENSE.md).

[capabilities]: https://github.com/akai-ito/ito-core/tree/main/capabilities
[capabilities/sdk]: https://github.com/akai-ito/ito-core/tree/main/capabilities/sdk
[protocol/tools/scenarios.ts]: https://github.com/akai-ito/ito-core/blob/main/protocol/tools/scenarios.ts
[src/access]: https://github.com/akai-ito/ito-core/tree/main/src/access
[src/calendar]: https://github.com/akai-ito/ito-core/tree/main/src/calendar
[src/capabilities]: https://github.com/akai-ito/ito-core/tree/main/src/capabilities
[src/capabilities/approvals.ts]: https://github.com/akai-ito/ito-core/blob/main/src/capabilities/approvals.ts
[src/capabilities/restarts.ts]: https://github.com/akai-ito/ito-core/blob/main/src/capabilities/restarts.ts
[src/contacts]: https://github.com/akai-ito/ito-core/tree/main/src/contacts
[src/day]: https://github.com/akai-ito/ito-core/tree/main/src/day
[src/day/today.ts]: https://github.com/akai-ito/ito-core/blob/main/src/day/today.ts
[src/desk]: https://github.com/akai-ito/ito-core/tree/main/src/desk
[src/dream]: https://github.com/akai-ito/ito-core/tree/main/src/dream
[src/dream/digest.ts]: https://github.com/akai-ito/ito-core/blob/main/src/dream/digest.ts
[src/dream/dream.ts]: https://github.com/akai-ito/ito-core/blob/main/src/dream/dream.ts
[src/engine]: https://github.com/akai-ito/ito-core/tree/main/src/engine
[src/engine/codex/codex-engine.ts]: https://github.com/akai-ito/ito-core/blob/main/src/engine/codex/codex-engine.ts
[src/engine/engine.ts]: https://github.com/akai-ito/ito-core/blob/main/src/engine/engine.ts
[src/files]: https://github.com/akai-ito/ito-core/tree/main/src/files
[src/hands]: https://github.com/akai-ito/ito-core/tree/main/src/hands
[src/http]: https://github.com/akai-ito/ito-core/tree/main/src/http
[src/http/events.ts]: https://github.com/akai-ito/ito-core/blob/main/src/http/events.ts
[src/life]: https://github.com/akai-ito/ito-core/tree/main/src/life
[src/life/about-you.ts]: https://github.com/akai-ito/ito-core/blob/main/src/life/about-you.ts
[src/location]: https://github.com/akai-ito/ito-core/tree/main/src/location
[src/location/location.ts]: https://github.com/akai-ito/ito-core/blob/main/src/location/location.ts
[src/made]: https://github.com/akai-ito/ito-core/tree/main/src/made
[src/mail]: https://github.com/akai-ito/ito-core/tree/main/src/mail
[src/mail/mail.ts]: https://github.com/akai-ito/ito-core/blob/main/src/mail/mail.ts
[src/memory]: https://github.com/akai-ito/ito-core/tree/main/src/memory
[src/memory/memory.ts]: https://github.com/akai-ito/ito-core/blob/main/src/memory/memory.ts
[src/memory/recall.ts]: https://github.com/akai-ito/ito-core/blob/main/src/memory/recall.ts
[src/memory/thread.ts]: https://github.com/akai-ito/ito-core/blob/main/src/memory/thread.ts
[src/motion]: https://github.com/akai-ito/ito-core/tree/main/src/motion
[src/people]: https://github.com/akai-ito/ito-core/tree/main/src/people
[src/recordings]: https://github.com/akai-ito/ito-core/tree/main/src/recordings
[src/shares]: https://github.com/akai-ito/ito-core/tree/main/src/shares
[src/store]: https://github.com/akai-ito/ito-core/tree/main/src/store
[src/store/store.ts]: https://github.com/akai-ito/ito-core/blob/main/src/store/store.ts
[src/threads]: https://github.com/akai-ito/ito-core/tree/main/src/threads
[src/threads/lanes.ts]: https://github.com/akai-ito/ito-core/blob/main/src/threads/lanes.ts
[src/threads/threads.ts]: https://github.com/akai-ito/ito-core/blob/main/src/threads/threads.ts
[src/tools]: https://github.com/akai-ito/ito-core/tree/main/src/tools
[src/tools/groups.ts]: https://github.com/akai-ito/ito-core/blob/main/src/tools/groups.ts
[src/turns]: https://github.com/akai-ito/ito-core/tree/main/src/turns
[src/wakeups]: https://github.com/akai-ito/ito-core/tree/main/src/wakeups
[src/wakeups/wakeups.ts]: https://github.com/akai-ito/ito-core/blob/main/src/wakeups/wakeups.ts
[src/work]: https://github.com/akai-ito/ito-core/tree/main/src/work
[test/codex-engine.test.ts]: https://github.com/akai-ito/ito-core/blob/main/test/codex-engine.test.ts
[test/crash.test.ts]: https://github.com/akai-ito/ito-core/blob/main/test/crash.test.ts
[test/installed.test.ts]: https://github.com/akai-ito/ito-core/blob/main/test/installed.test.ts
[test/mail-source.test.ts]: https://github.com/akai-ito/ito-core/blob/main/test/mail-source.test.ts
[test/transcripts.test.ts]: https://github.com/akai-ito/ito-core/blob/main/test/transcripts.test.ts
[protocol]: https://github.com/akai-ito/ito-core/tree/main/protocol
[protocol/guarantees.md]: https://github.com/akai-ito/ito-core/blob/main/protocol/guarantees.md
[protocol/guarantees.md#how-kumo-decides-to-speak]: https://github.com/akai-ito/ito-core/blob/main/protocol/guarantees.md#how-kumo-decides-to-speak
