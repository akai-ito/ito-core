import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, describe, expect, it } from "vitest";
import { createCell } from "#cell.ts";
import { toEventId } from "#conversation/ids.ts";
import { dateFormat } from "#date-format.ts";
import { randomIdentifiers } from "#identifiers.ts";
import { createRecords, type KeptPlace } from "#location/records.ts";
import { openThread, readHead } from "#memory/thread.ts";
import { dot } from "#memory/vectors.ts";
import { openDatabase } from "#store/database.ts";
import { createStore } from "#store/store.ts";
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
