import type { DatabaseSync } from "node:sqlite";
import { createCell } from "#cell.ts";
import { createVectorIndex, type VectorIndex } from "#memory/vectors.ts";

export type ChangeRow = {
  readonly id: string;
  readonly address: string;
  readonly title: string;
  readonly file: string;
  readonly commit: string;
  readonly before?: string;
  readonly note?: string;
  // What Kumo learnt about them from the change, in a line to them.
  readonly learnt?: string;
  readonly at: string;
};

// A line Kumo learnt, with the change it came with.
export type LearntLine = {
  readonly id: string;
  readonly address: string;
  readonly learnt: string;
  readonly at: string;
};

export type RecentChange = {
  readonly id: string;
  readonly address: string;
  readonly title: string;
  readonly note?: string;
  readonly at: string;
};

export type Chunk = {
  readonly address: string;
  readonly title: string;
  readonly message?: string;
  readonly text: string;
  readonly at: string;
  readonly vector?: Float32Array;
};

export type StoredChunk = Chunk & { readonly id: number };

export type LatestChange = { readonly address: string; readonly title: string; readonly at: string };

export type ConversationMessage = {
  readonly id: string;
  readonly role: string;
  readonly text: string;
  readonly at: string;
};

// The messages memory's search should hold and doesn't yet: your words, and Kumo's finished replies. `in_search`
// marks those it holds, so this reads only the new ones through `messages_to_search`, a partial index whose
// condition this query repeats word for word (SQLite only uses it then); reading every message to compare it with
// the chunks took 19 ms after every turn on months of messages.
export const unindexedMessages = (database: DatabaseSync): readonly ConversationMessage[] =>
  database
    .prepare(
      `SELECT id, role, text, at FROM messages
       WHERE in_search = 0 AND text != '' AND (role = 'user' OR (kind = 'reply' AND outcome = 'completed'))
       ORDER BY position`,
    )
    .all() as unknown as readonly ConversationMessage[];

export type MemoryStore = {
  readonly recordChange: (change: ChangeRow) => void;
  readonly findChange: (id: string) => ChangeRow | undefined;
  readonly latestChanges: () => readonly LatestChange[];
  readonly recentChanges: (limit: number) => readonly RecentChange[];
  // The latest changes to one page, newest first.
  readonly changesOf: (address: string, limit: number) => readonly RecentChange[];
  // The newest lines Kumo learnt, newest first.
  readonly learntLines: (limit: number) => readonly LearntLine[];
  // Every line Kumo learnt that says any of the words, newest first.
  readonly findLearnt: (words: readonly string[]) => readonly LearntLine[];
  // Takes back lines Kumo learnt: those that say any of the words, or every one from changes to a page.
  readonly withdrawLearnt: (which: { readonly words: readonly string[] } | { readonly address: string }) => void;
  readonly replaceChunks: (address: string, chunks: readonly Chunk[]) => void;
  readonly addChunks: (chunks: readonly Chunk[]) => void;
  readonly clearChunks: () => void;
  // The ids of the chunks whose vectors are nearest the query, best first.
  readonly nearest: (query: Float32Array, limit: number) => readonly number[];
  // The chunks with these ids, in that order, without their vectors.
  readonly chunksOf: (ids: readonly number[]) => readonly StoredChunk[];
  readonly searchText: (query: string, limit: number) => readonly number[];
  readonly unindexedMessages: () => readonly ConversationMessage[];
  readonly yourMessages: () => readonly string[];
};

type ChunkRow = {
  readonly id: number;
  readonly address: string;
  readonly title: string;
  readonly message: string | null;
  readonly text: string;
  readonly at: string;
};

const toBlob = (vector: Float32Array | undefined): Uint8Array | null =>
  vector ? new Uint8Array(vector.buffer, vector.byteOffset, vector.byteLength) : null;

// A view on the blob's own bytes where they line up for floats, as SQLite's blobs do; a copy where they don't.
const toVector = (blob: Uint8Array | null): Float32Array | undefined =>
  blob
    ? blob.byteOffset % Float32Array.BYTES_PER_ELEMENT === 0
      ? new Float32Array(blob.buffer, blob.byteOffset, blob.byteLength / Float32Array.BYTES_PER_ELEMENT)
      : new Float32Array(blob.buffer.slice(blob.byteOffset, blob.byteOffset + blob.byteLength))
    : undefined;

const toChunk = ({ id, address, title, message, text, at }: ChunkRow): StoredChunk => ({
  id,
  address,
  title,
  ...(message !== null && { message }),
  text,
  at,
});

type VectorRow = { readonly id: number; readonly vector: Uint8Array };

const toMatchQuery = (query: string): string =>
  (query.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).map((word) => `"${word}"`).join(" OR ");

export const createMemoryStore = (database: DatabaseSync): MemoryStore => {
  // Every chunk's vector, read once at the first search and then kept in step with each write that commits; none
  // until then, and none again after the chunks are cleared, until the next search reads them afresh.
  const vectors = createCell<VectorIndex | undefined>(undefined);

  const loadedVectors = (): VectorIndex => {
    const known = vectors.get();
    if (known) return known;
    const index = createVectorIndex();
    const rows = database
      .prepare("SELECT id, vector FROM memory_chunks WHERE vector IS NOT NULL ORDER BY id")
      .all() as unknown as readonly VectorRow[];
    index.add(
      rows
        .map(({ id, vector }) => ({ id, vector: toVector(vector) }))
        .filter((row): row is { readonly id: number; readonly vector: Float32Array } => row.vector !== undefined),
    );
    vectors.set(index);
    return index;
  };

  type Added = { readonly id: number; readonly vector: Float32Array };

  const insertChunk = (chunk: Chunk): readonly Added[] => {
    const { lastInsertRowid } = database
      .prepare("INSERT INTO memory_chunks (address, title, message, text, at, vector) VALUES (?, ?, ?, ?, ?, ?)")
      .run(chunk.address, chunk.title, chunk.message ?? null, chunk.text, chunk.at, toBlob(chunk.vector));
    database.prepare("INSERT INTO memory_text (rowid, text) VALUES (?, ?)").run(lastInsertRowid, chunk.text);
    if (chunk.message !== undefined)
      database.prepare("UPDATE messages SET in_search = 1 WHERE id = ?").run(chunk.message);
    return chunk.vector ? [{ id: Number(lastInsertRowid), vector: chunk.vector }] : [];
  };

  const inTransaction = (work: () => void): void => {
    database.exec("BEGIN");
    try {
      work();
      database.exec("COMMIT");
    } catch (error) {
      database.exec("ROLLBACK");
      throw error;
    }
  };

  return {
    recordChange: ({ id, address, title, file, commit, before, note, learnt, at }) => {
      database
        .prepare(
          `INSERT INTO memory_changes (id, address, title, file, commit_sha, before_sha, note, learnt, at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`,
        )
        .run(id, address, title, file, commit, before ?? null, note ?? null, learnt ?? null, at);
    },
    findChange: (id) => {
      const row = database
        .prepare(
          "SELECT id, address, title, file, commit_sha AS 'commit', before_sha AS before, at FROM memory_changes WHERE id = ?",
        )
        .get(id) as (Omit<ChangeRow, "before"> & { readonly before: string | null }) | undefined;
      if (!row) return;
      const { before, ...rest } = row;
      return before === null ? rest : { ...rest, before };
    },
    latestChanges: () =>
      database
        .prepare(
          `SELECT address, title, at FROM memory_changes AS outer_change
           WHERE at = (SELECT MAX(at) FROM memory_changes WHERE address = outer_change.address)
           GROUP BY address ORDER BY at DESC, address`,
        )
        .all() as unknown as readonly LatestChange[],
    recentChanges: (limit) =>
      (
        database
          .prepare("SELECT id, address, title, note, at FROM memory_changes ORDER BY at DESC, rowid DESC LIMIT ?")
          .all(limit) as unknown as readonly (Omit<RecentChange, "note"> & { readonly note: string | null })[]
      ).map(({ note, ...change }) => (note === null ? change : { ...change, note })),
    changesOf: (address, limit) =>
      (
        database
          .prepare(
            "SELECT id, address, title, note, at FROM memory_changes WHERE address = ? ORDER BY at DESC, rowid DESC LIMIT ?",
          )
          .all(address, limit) as unknown as readonly (Omit<RecentChange, "note"> & { readonly note: string | null })[]
      ).map(({ note, ...change }) => (note === null ? change : { ...change, note })),
    learntLines: (limit) =>
      database
        .prepare(
          `SELECT id, address, learnt, at FROM memory_changes WHERE learnt IS NOT NULL
           ORDER BY at DESC, rowid DESC LIMIT ?`,
        )
        .all(limit) as unknown as readonly LearntLine[],
    findLearnt: (words) =>
      words.length === 0
        ? []
        : (database
            .prepare(
              `SELECT id, address, learnt, at FROM memory_changes WHERE learnt IS NOT NULL
               AND (${words.map(() => "instr(lower(learnt), lower(?)) > 0").join(" OR ")})
               ORDER BY at DESC, rowid DESC`,
            )
            .all(...words) as unknown as readonly LearntLine[]),
    withdrawLearnt: (which) => {
      if ("address" in which) {
        database.prepare("UPDATE memory_changes SET learnt = NULL WHERE address = ?").run(which.address);
        return;
      }
      if (which.words.length === 0) return;
      database
        .prepare(
          `UPDATE memory_changes SET learnt = NULL
           WHERE ${which.words.map(() => "instr(lower(learnt), lower(?)) > 0").join(" OR ")}`,
        )
        .run(...which.words);
    },
    replaceChunks: (address, chunks) => {
      const removed = createCell<readonly number[]>([]);
      const added = createCell<readonly Added[]>([]);
      inTransaction(() => {
        database
          .prepare("DELETE FROM memory_text WHERE rowid IN (SELECT id FROM memory_chunks WHERE address = ?)")
          .run(address);
        removed.set(
          (
            database
              .prepare("DELETE FROM memory_chunks WHERE address = ? RETURNING id")
              .all(address) as unknown as readonly {
              readonly id: number;
            }[]
          ).map(({ id }) => id),
        );
        added.set(chunks.flatMap((chunk) => insertChunk(chunk)));
      });
      vectors.get()?.remove(removed.get());
      vectors.get()?.add(added.get());
    },
    addChunks: (chunks) => {
      const added = createCell<readonly Added[]>([]);
      inTransaction(() => {
        added.set(chunks.flatMap((chunk) => insertChunk(chunk)));
      });
      vectors.get()?.add(added.get());
    },
    clearChunks: () => {
      inTransaction(() => {
        database.exec(
          `DELETE FROM memory_text WHERE rowid IN (SELECT id FROM memory_chunks WHERE address NOT LIKE 'motion:%');
           DELETE FROM memory_chunks WHERE address NOT LIKE 'motion:%';
           UPDATE messages SET in_search = 0 WHERE in_search = 1;`,
        );
      });
      vectors.set(undefined);
    },
    nearest: (query, limit) => loadedVectors().nearest(query, limit),
    chunksOf: (ids) => {
      if (ids.length === 0) return [];
      const rows = database
        .prepare(
          `SELECT id, address, title, message, text, at FROM memory_chunks WHERE id IN (${ids.map(() => "?").join(", ")})`,
        )
        .all(...ids) as unknown as readonly ChunkRow[];
      const byId = new Map(rows.map((row) => [row.id, toChunk(row)]));
      return ids.flatMap((id) => byId.get(id) ?? []);
    },
    searchText: (query, limit) => {
      const match = toMatchQuery(query);
      if (match === "") return [];
      const rows = database
        .prepare("SELECT rowid AS id FROM memory_text WHERE memory_text MATCH ? ORDER BY bm25(memory_text) LIMIT ?")
        .all(match, limit) as unknown as readonly { readonly id: number }[];
      return rows.map(({ id }) => id);
    },
    unindexedMessages: () => unindexedMessages(database),
    yourMessages: () =>
      (
        database
          .prepare("SELECT text FROM messages WHERE role = 'user' AND text != '' ORDER BY position DESC LIMIT 2000")
          .all() as unknown as readonly { readonly text: string }[]
      ).map(({ text }) => text),
  };
};
