import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, statSync, utimesSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { setImmediate as yieldToIo } from "node:timers/promises";
import { afterAll, describe, expect, it } from "vitest";
import { writeOwnSkills } from "#capabilities/skills.ts";
import { createCell } from "#cell.ts";
import { toEventId, toMessageId, toThreadId, type MessageId, type TurnId } from "#conversation/ids.ts";
import { dateFormat } from "#date-format.ts";
import type { EngineEvent } from "#engine/engine.ts";
import { createScriptEngine } from "#engine/scripted/script-engine.ts";
import { hashToken, tokenSetting } from "#http/auth.ts";
import { createValidatorCompiler, toRouteSchemas } from "#http/validation.ts";
import { randomIdentifiers } from "#identifiers.ts";
import { createLines } from "#life/lines.ts";
import { freshenMs } from "#location/location.ts";
import { createRecords, type KeptPlace } from "#location/records.ts";
import { wordEmbedder } from "#memory/embedder.ts";
import { openThread, readHead } from "#memory/thread.ts";
import { createVectorIndex, dot } from "#memory/vectors.ts";
import { createKinds, kindNames, legacyKindNames } from "#motion/kinds.ts";
import { mentionOf, mentionsOf } from "#people/evidence.ts";
import { loadSchemas } from "#protocol/schemas.ts";
import { ok } from "#result.ts";
import { createServer } from "#server.ts";
import { openDatabase } from "#store/database.ts";
import { createMemoryStore, unindexedMessages } from "#store/memory.ts";
import { createStore } from "#store/store.ts";
import { createLanes } from "#threads/lanes.ts";
import { createTurns } from "#turns/turns.ts";
import { createVirtualClock } from "./support/virtual-clock.ts";

// The speed-ups give the same answers as what they replaced: see AGENTS.md.

const home = mkdtempSync(path.join(os.tmpdir(), "ito-speed-"));

afterAll(() => {
  rmSync(home, { recursive: true, force: true });
});

const git = (directory: string, ...arguments_: readonly string[]): string =>
  execFileSync("git", ["-C", directory, ...arguments_], { encoding: "utf8" }).trim();

describe("reading HEAD without starting git", () => {
  it("gives what git rev-parse HEAD gives, from a loose ref, packed refs and a detached HEAD", async () => {
    const directory = path.join(home, "thread");
    const thread = await openThread(directory);
    const written = await thread.write("topics/climbing.md", "# Climbing\n", "Add climbing");
    expect(written.ok && written.value).toBe(git(directory, "rev-parse", "HEAD"));
    expect(readHead(directory)).toBe(git(directory, "rev-parse", "HEAD"));

    git(directory, "pack-refs", "--all");
    expect(readHead(directory)).toBe(git(directory, "rev-parse", "HEAD"));
    expect(await thread.head()).toBe(git(directory, "rev-parse", "HEAD"));

    const first = git(directory, "rev-list", "--max-parents=0", "HEAD");
    git(directory, "checkout", "--quiet", "--detach", first);
    expect(readHead(directory)).toBe(first);
    git(directory, "checkout", "--quiet", "main");
  });

  it("leaves anything less plain to git", () => {
    const directory = path.join(home, "linked");
    mkdirSync(directory, { recursive: true });
    writeFileSync(path.join(directory, ".git"), "gitdir: /elsewhere\n");
    expect(readHead(directory)).toBeUndefined();
    expect(readHead(path.join(home, "missing"))).toBeUndefined();
  });
});

describe("kept date formats", () => {
  it("format exactly as a new formatter does, and are made once", () => {
    const options = { year: "numeric", month: "2-digit", day: "2-digit", timeZone: "Europe/London" } as const;
    const at = Date.parse("2026-03-29T00:30:00.000Z");
    expect(dateFormat("en-CA", options).format(at)).toBe("2026-03-29");
    expect(dateFormat("en-GB", { timeZone: "Europe/London", hour: "2-digit", minute: "2-digit" }).format(at)).toBe(
      "00:30",
    );
    expect(dateFormat("en-CA", { ...options })).toBe(dateFormat("en-CA", options));
    expect(dateFormat("en-CA", { ...options, timeZone: "Asia/Tokyo" })).not.toBe(dateFormat("en-CA", options));
    expect(() => dateFormat("en-GB", { timeZone: "Nowhere/Atlantis" })).toThrow(RangeError);
    expect(dateFormat("en-GB", { weekday: "short" })).not.toBe(dateFormat("en-GB", { weekday: "short" }));
  });
});

describe("memory search's dot product", () => {
  it("is the sum of products, and nothing for vectors of different lengths", () => {
    expect(dot(Float32Array.of(1, 2, 3), Float32Array.of(4, 5, 6))).toBe(32);
    expect(dot(Float32Array.of(1, 2), Float32Array.of(1, 2, 3))).toBe(0);
  });
});

const place = (id: string, name: string): KeptPlace =>
  ({ id, name, kind: "unknown", latitude: 55.94, longitude: -3.2, hours: 1, visits: 1 }) as unknown as KeptPlace;

describe("kept places", () => {
  it("follow saves and removals, and forget a save a failed transaction took back", () => {
    const records = createRecords(openDatabase(":memory:"));
    records.savePlace(place("p_1", "Kestrel Coffee"));
    expect(records.places().map(({ name }) => name)).toEqual(["Kestrel Coffee"]);
    records.savePlace(place("p_1", "Kestrel Coffee, Bruntsfield"));
    expect(records.places().map(({ name }) => name)).toEqual(["Kestrel Coffee, Bruntsfield"]);
    expect(() =>
      records.transaction(() => {
        records.savePlace(place("p_2", "Halcyon office"));
        expect(records.places()).toHaveLength(2);
        throw new Error("taken back");
      }),
    ).toThrow("taken back");
    expect(records.places().map(({ id }) => id)).toEqual(["p_1"]);
    records.removePlace("p_1");
    expect(records.places()).toEqual([]);
  });
});

describe("replaying the event log", () => {
  it("reads no more than it's asked for", () => {
    const store = createStore(openDatabase(":memory:"), createVirtualClock(0), randomIdentifiers);
    const seen = createCell<readonly string[]>([]);
    store.subscribe(({ event }) => {
      seen.update((ids) => [...ids, event.id]);
    });
    for (const text of ["First", "Second", "Third", "Fourth"]) store.postMessage(text);
    const [first = ""] = seen.get();
    const all = store.eventsAfter(toEventId(first));
    const some = store.eventsAfter(toEventId(first), 2);
    expect(all.ok && all.value.map(({ event }) => event.id)).toEqual(seen.get().slice(1));
    expect(some.ok && some.value).toEqual(all.ok && all.value.slice(0, 2));
  });
});

const ignore = (): void => {
  // Nothing to log.
};

// A repeatable stream of numbers between -1 and 1.
const numbers = (seed: number): (() => number) => {
  const state = createCell(seed);
  return () => {
    state.update((value) => (value * 1_103_515_245 + 12_345) % 2_147_483_648);
    return (state.get() / 2_147_483_648) * 2 - 1;
  };
};

const vectorOf = (next: () => number, length: number): Float32Array => Float32Array.from({ length }, () => next());

// What search did before: every chunk read in id order, scored, sorted stably, the best taken.
const reference = (
  rows: readonly { readonly id: number; readonly vector: Float32Array }[],
  query: Float32Array,
  limit: number,
): readonly number[] =>
  rows
    .toSorted((left, right) => left.id - right.id)
    .map(({ id, vector }) => ({ id, score: dot(query, vector) }))
    .toSorted((left, right) => right.score - left.score)
    .slice(0, limit)
    .map(({ id }) => id);

describe("memory search's kept vectors", () => {
  it("rank chunks exactly as scoring every chunk did, ties, other lengths and removals included", () => {
    const next = numbers(7);
    const index = createVectorIndex();
    const same = vectorOf(next, 16);
    const rows = Array.from({ length: 600 }, (_, row) => ({
      id: row + 1,
      // Repeated texts give equal vectors, and a new model vectors of another length, which score 0.
      vector: row % 50 === 0 ? same : vectorOf(next, row % 97 === 0 ? 8 : 16),
    }));
    index.add(rows.toReversed());
    const query = vectorOf(next, 16);
    for (const limit of [0, 1, 18, 90, 700]) expect(index.nearest(query, limit)).toEqual(reference(rows, query, limit));
    expect(index.nearest(same, 18)).toEqual(reference(rows, same, 18));
    const removed = new Set(rows.filter(({ id }) => id % 3 === 0).map(({ id }) => id));
    index.remove([...removed]);
    const added = Array.from({ length: 40 }, (_, row) => ({ id: 1000 + row, vector: vectorOf(next, 16) }));
    index.add(added);
    const left = [...rows.filter(({ id }) => !removed.has(id)), ...added];
    expect(index.size()).toBe(left.length);
    expect(index.nearest(query, 18)).toEqual(reference(left, query, 18));
    expect(index.nearest(new Float32Array(), 5)).toEqual(reference(left, new Float32Array(), 5));
  });

  it("follow every write that commits, and none that rolls back", () => {
    const database = openDatabase(":memory:");
    const store = createMemoryStore(database);
    const next = numbers(11);
    const chunk = (address: string, text: string) => ({
      address,
      title: address,
      text,
      at: "2026-11-01T09:00:00.000Z",
      vector: vectorOf(next, 8),
    });
    store.replaceChunks("memory:topics/climbing", [chunk("memory:topics/climbing", "Bouldering at Kestrel")]);
    const query = vectorOf(next, 8);
    const texts = (): readonly string[] => store.chunksOf(store.nearest(query, 10)).map(({ text }) => text);
    expect(texts()).toEqual(["Bouldering at Kestrel"]);
    store.replaceChunks("memory:topics/climbing", [
      chunk("memory:topics/climbing", "Leading at Kestrel"),
      chunk("memory:topics/climbing", "A new rope"),
    ]);
    store.addChunks([chunk("memory:topics/pottery", "Glazing with Mira")]);
    expect(texts().toSorted((left, right) => left.localeCompare(right))).toEqual([
      "A new rope",
      "Glazing with Mira",
      "Leading at Kestrel",
    ]);
    expect(() => {
      store.replaceChunks("memory:topics/climbing", [
        chunk("memory:topics/climbing", "Taken back"),
        { ...chunk("memory:topics/climbing", ""), text: undefined as unknown as string },
      ]);
    }).toThrow();
    expect(texts().toSorted((left, right) => left.localeCompare(right))).toEqual([
      "A new rope",
      "Glazing with Mira",
      "Leading at Kestrel",
    ]);
    store.clearChunks();
    expect(texts()).toEqual([]);
  });
});

// What the check read before: every message, against every chunk.
const unindexedBefore = (database: DatabaseSync): readonly string[] =>
  (
    database
      .prepare(
        `SELECT id FROM messages
         WHERE text != '' AND (role = 'user' OR (kind = 'reply' AND outcome = 'completed'))
         AND id NOT IN (SELECT message FROM memory_chunks WHERE message IS NOT NULL)
         ORDER BY position`,
      )
      .all() as unknown as readonly { readonly id: string }[]
  ).map(({ id }) => id);

describe("the check after every turn for messages not yet in search", () => {
  it("finds what reading every message found, through its partial index", () => {
    const database = openDatabase(":memory:");
    const store = createStore(database, createVirtualClock(Date.parse("2026-11-01T09:00:00.000Z")), randomIdentifiers);
    const memory = createMemoryStore(database);
    const thread = toThreadId(store.startThread("you", "Climbing").id);
    for (const [index, text] of ["Morning", "", "Climbing tonight?", "Mira's birthday"].entries()) {
      store.acceptMessage(
        toMessageId(crypto.randomUUID()),
        text,
        [],
        undefined,
        undefined,
        index === 2 ? { thread } : {},
      );
    }
    const turn = randomIdentifiers.turn();
    store.startTurn(turn, []);
    const reply = store.startMessage(turn, "reply");
    store.appendText(reply, "Seven at Kestrel.");
    expect(unindexedMessages(database).map(({ id }) => id)).toEqual(unindexedBefore(database));
    store.endMessage(reply, "completed", 17);
    store.endTurn(turn, "completed");
    const ids = (): readonly string[] => unindexedMessages(database).map(({ id }) => id);
    expect(ids()).toEqual(unindexedBefore(database));
    expect(ids()).toHaveLength(4);
    const [first = "", second = ""] = ids();
    memory.addChunks(
      [first, second].map((message) => ({ address: "conversation:past", title: "", message, text: "-", at: "" })),
    );
    expect(ids()).toEqual(unindexedBefore(database));
    expect(ids()).toHaveLength(2);
    memory.clearChunks();
    expect(ids()).toEqual(unindexedBefore(database));
    expect(ids()).toHaveLength(4);
    const plan = (
      database
        .prepare(
          `EXPLAIN QUERY PLAN SELECT id, role, text, at FROM messages
           WHERE in_search = 0 AND text != '' AND (role = 'user' OR (kind = 'reply' AND outcome = 'completed'))
           ORDER BY position`,
        )
        .all() as unknown as readonly { readonly detail: string }[]
    ).map(({ detail }) => detail);
    expect(plan.join("\n")).toContain("messages_to_search");
  });
});

describe("pages kept from the Thread", () => {
  it("are read again after an edit made outside Ito, by hand or by a pull", async () => {
    const directory = path.join(home, "kept-pages");
    const thread = await openThread(directory);
    await thread.write("people/mira.md", "---\ntitle: Mira\ngist: Climbs\n---\n\nClimbs.\n", "Add Mira");
    expect(thread.page("people/mira.md")?.gist).toBe("Climbs");
    const file = path.join(directory, "people/mira.md");
    writeFileSync(file, "---\ntitle: Mira\ngist: Paints\n---\n\nPaints.\n");
    expect(thread.page("people/mira.md")?.gist).toBe("Paints");
    await new Promise((resolve) => setImmediate(resolve));
    // The same size and time as before, as a pull can leave a file: HEAD moved.
    const { mtime } = statSync(file);
    writeFileSync(file, "---\ntitle: Mira\ngist: Sculpt\n---\n\nSculpt.\n");
    utimesSync(file, mtime, mtime);
    git(directory, "commit", "--quiet", "--all", "--message", "From elsewhere");
    await new Promise((resolve) => setImmediate(resolve));
    expect(thread.page("people/mira.md")?.gist).toBe("Sculpt");
    expect(thread.read("people/mira.md")).toContain("Sculpt.");
    rmSync(file);
    expect(thread.page("people/mira.md")).toBeUndefined();
    expect(thread.read("people/mira.md")).toBeUndefined();
  });
});

describe("kept Life lines", () => {
  const dayMs = 24 * 60 * 60 * 1000;

  it("write nothing when read, and keep a line asked for in the last 60 days", async () => {
    const database = openDatabase(":memory:");
    const clock = createVirtualClock(Date.parse("2026-09-01T09:00:00.000Z"));
    const lines = createLines({
      database,
      complete: () => Promise.resolve(ok({ line: "Kept." })),
      quickChoice: () => Promise.resolve(undefined),
      clock,
      info: ignore,
    });
    const ask = (key: string) =>
      lines.write({ key, basis: key, prompt: key, schema: {}, toValue: (answer) => answer as { line: string } });
    const at = (key: string) =>
      (database.prepare("SELECT at FROM life_lines WHERE key = ?").get(key) as { at: string } | undefined)?.at;
    await ask("a");
    const written = at("a");
    clock.moveTo(clock.now() + 50 * dayMs);
    expect(await ask("a")).toEqual({ line: "Kept." });
    expect(at("a")).toBe(written);
    clock.moveTo(clock.now() + 20 * dayMs);
    await ask("b");
    expect(at("a")).toBe("2026-10-21T09:00:00.000Z");
    clock.moveTo(clock.now() + 70 * dayMs);
    await ask("c");
    expect(at("a")).toBeUndefined();
    clock.moveTo(clock.now() + dayMs);
    await ask("c");
    expect(at("c")).toBe("2027-01-19T09:00:00.000Z");
    lines.close();
    expect(at("c")).toBe("2027-01-20T09:00:00.000Z");
  });
});

describe("reading places and heat", () => {
  it("writes nothing, and today's heat keeps up with an open stay on its own", async () => {
    const start = Date.parse("2026-11-14T12:00:00.000Z");
    const clock = createVirtualClock(start);
    const dataDirectory = mkdtempSync(path.join(home, "heat-"));
    const server = createServer({
      embedder: wordEmbedder,
      dataDirectory,
      name: "speed",
      clock,
      timeZone: "Europe/London",
      createEngine: () =>
        createScriptEngine(clock, () => {
          throw new Error("This test starts no turns.");
        }),
    });
    const token = "ito_speed_test_not_a_real_token_00000000000000000000000000";
    server.store.setSetting(tokenSetting, hashToken(token));
    const headers = { authorization: `Bearer ${token}` };
    await server.memory.ready;
    const uploaded = await server.app.inject({
      method: "POST",
      url: "/v0/location/batches",
      headers,
      payload: {
        batch: "heat-1",
        time_zone: "Europe/London",
        visits: [
          { arrived_at: new Date(start - 2 * 3_600_000).toISOString(), latitude: 55.94, longitude: -3.2, accuracy: 20 },
        ],
      },
    });
    expect(uploaded.statusCode).toBe(200);
    const hours = async (): Promise<number> => {
      const response = await server.app.inject({
        method: "GET",
        url: "/v0/location/heat?from=2026-11-14&to=2026-11-14&precision=7",
        headers,
      });
      return response.json<{ readonly cells: readonly { readonly hours: number }[] }>().cells[0]?.hours ?? 0;
    };
    await yieldToIo();
    const watcher = new DatabaseSync(path.join(dataDirectory, "ito.db"), { readOnly: true });
    const version = (): unknown => watcher.prepare("PRAGMA data_version").get();
    const before = version();
    expect(await hours()).toBe(2);
    const places = await server.app.inject({ method: "GET", url: "/v0/places", headers });
    expect(places.statusCode).toBe(200);
    expect(version()).toEqual(before);
    const runTo = (until: number): void => {
      if (clock.runNext(until)) runTo(until);
    };
    runTo(start + 6 * freshenMs);
    clock.moveTo(start + 6 * freshenMs);
    expect(await hours()).toBe(2.5);
    watcher.close();
    await server.close();
  });
});

describe("finding people in what's written", () => {
  it("finds everyone a text names in one pass, exactly as looking for each person did", () => {
    const people = [
      ["Sam"],
      ["Sam Halcyon", "Sammy"],
      ["Leo", "Mira Leo"],
      ["Mira"],
      ["Κέστρελς"],
      ["Clara Voss", "Clara"],
      ["Kestrel"],
      ["Quillfieldstraße"],
      ["İnorthwind"],
      ["Halcyon"],
      [" ", "x"],
      [],
    ];
    const pieces = [
      "Sam",
      "sam",
      "Sam  Halcyon",
      "Sam\nHalcyon",
      "Sammy",
      "Mira Leo",
      "LEO",
      "Leo-Mira",
      "Miracle",
      "leo's",
      "ΚΈΣΤΡΕΛΣ",
      "κέστρελσ",
      "clara\tvoss",
      "\u{212A}estrel",
      "QUILLFIELDSTRASSE",
      "quillfieldstraẞe",
      "inorthwind",
      "İNORTHWIND",
      "Samples",
      "the",
      "a walk",
      ",",
      "4Leo",
      "Leo4",
    ];
    const next = numbers(5);
    const upTo = (count: number): number => Math.floor(Math.abs(next()) * count);
    const pick = (): string => pieces[upTo(pieces.length)] ?? "";
    const textOf = (): string => Array.from({ length: 1 + upTo(8) }, pick).join(upTo(2) === 1 ? " " : "");
    const texts = Array.from({ length: 400 }, textOf);
    const naming = mentionsOf(people);
    const each = people.map((names) => mentionOf(names));
    for (const text of texts) {
      const found = naming(text);
      expect(people.map((_, person) => found.has(person))).toEqual(each.map((mentions) => mentions(text)));
    }
  });
});

describe("skill files", () => {
  it("are written only when what they say changed", () => {
    const directory = path.join(home, "skills");
    const skill = { id: "climbing", summary: "Climbing plans", text: "# Climbing\n" };
    writeOwnSkills(directory, [skill]);
    const file = path.join(directory, "climbing", "SKILL.md");
    const long = new Date("2026-01-01T00:00:00.000Z");
    utimesSync(file, long, long);
    writeOwnSkills(directory, [skill]);
    expect(statSync(file).mtime).toEqual(long);
    writeOwnSkills(directory, [{ ...skill, text: "# Climbing, again\n" }]);
    expect(statSync(file).mtime).not.toEqual(long);
  });
});

describe("schemas compiled when first used", () => {
  const schemas = loadSchemas();

  it("all compile, and give Fastify their errors", () => {
    const compile = createValidatorCompiler(schemas);
    const parts = ["body", "querystring", "params"] as const;
    for (const [url, route] of toRouteSchemas(schemas)) {
      for (const httpPart of parts) {
        const schema = route[httpPart];
        if (schema === undefined) continue;
        const validate = compile({ schema, httpPart, method: "GET", url });
        expect(() => validate({})).not.toThrow();
      }
    }
    const pair = toRouteSchemas(schemas).get("pair")?.body;
    const validate = compile({ schema: pair ?? {}, httpPart: "body", method: "POST", url: "/v0/pair" });
    expect(validate({ wrong: true })).toBe(false);
    expect((validate as unknown as { readonly errors: readonly unknown[] }).errors.length).toBeGreaterThan(0);
  });

  it("include every motion kind's", () => {
    const kinds = createKinds(schemas);
    for (const kind of [...kindNames, ...legacyKindNames]) {
      expect(() => kinds.checkContent(kind, {})).not.toThrow();
      expect(() => kinds.checkState(kind, {})).not.toThrow();
    }
  });
});

const answering = (now: number): readonly { readonly at: number; readonly event: EngineEvent }[] => [
  { at: now + 100, event: { type: "text.started", kind: "reply" } },
  { at: now + 200, event: { type: "text", text: "On it." } },
  { at: now + 300, event: { type: "text.ended" } },
  { at: now + 400, event: { type: "ended" } },
];

// A store and a scripted engine that answers every turn, and a way to run the clock until it's done.
const rig = () => {
  const clock = createVirtualClock(Date.parse("2026-11-01T09:00:00.000Z"));
  const store = createStore(openDatabase(":memory:"), clock, randomIdentifiers);
  const engine = createScriptEngine(clock, (_turn: TurnId, _inputs, now) => ({
    events: answering(now),
    steer: () => ({ outcome: "refused" }),
    stoppedAt: (at) => at,
  }));
  const run = async (rounds = 40): Promise<void> => {
    if (rounds === 0) return;
    clock.runNext(clock.now() + 1000);
    await yieldToIo();
    await run(rounds - 1);
  };
  const replies = (): readonly string[] =>
    store
      .messagesSince("2026-01-01T00:00:00.000Z", 20)
      .filter(({ role }) => role === "agent")
      .map(({ text }) => text);
  return { clock, store, engine, run, replies };
};

describe("turns let go when idle", () => {
  it("say so once a turn is over and nothing waits", async () => {
    const { clock, store, engine, run } = rig();
    const idle = createCell(0);
    const turns = createTurns(store, engine, clock, randomIdentifiers, ignore, {
      onIdle: () => {
        idle.update((count) => count + 1);
      },
    });
    const message: MessageId = toMessageId(crypto.randomUUID());
    store.acceptMessage(message, "Book the wall for seven");
    turns.route(message, "Book the wall for seven");
    await yieldToIo();
    expect(store.runningTurn()).toBeDefined();
    expect(idle.get()).toBe(0);
    await run();
    expect(store.runningTurn()).toBeUndefined();
    expect(idle.get()).toBeGreaterThan(0);
  });

  it("and a side thread answers again when it's next spoken to", async () => {
    const { clock, store, engine, run, replies } = rig();
    const lanes = createLanes({ store, engine, clock, identifiers: randomIdentifiers, log: ignore });
    const thread = toThreadId(store.startThread("you", "Climbing").id);
    for (const text of ["Book the wall for seven", "And Saturday?"]) {
      const message = toMessageId(crypto.randomUUID());
      store.acceptMessage(message, text, [], undefined, undefined, { thread });
      lanes.route(message, text);
      await run();
    }
    expect(replies()).toEqual(["On it.", "On it."]);
    await lanes.close();
  });
});
