import { createCell } from "#cell.ts";

// Memory search's hot numeric work, the one file the lint rules allow plain loops and writes into typed arrays in:
// it runs over every chunk on every recall and Life search, and each chunk is a message or a paragraph of a page.

// The dot product memory's search ranks a chunk by, against the query: the vectors are normalised, so it's their
// cosine. 5,800 chunks of 384 numbers took 18 ms with `reduce`, 2 ms as a plain loop.
export const dot = (left: Float32Array, right: Float32Array): number => {
  if (left.length !== right.length) return 0;
  let sum = 0;
  for (let index = 0; index < left.length; index += 1) sum += (left[index] ?? 0) * (right[index] ?? 0);
  return sum;
};

// Every chunk's vector, kept in memory so a search doesn't read the whole table: one block of rows per length of
// vector (a new embedding model makes vectors of another length until the pages are indexed again), each row
// beside its chunk's id. Rows aren't in id order once one is taken out, so ties are broken by id, as reading the
// table in order and sorting stably did.
export type VectorIndex = {
  readonly add: (rows: readonly { readonly id: number; readonly vector: Float32Array }[]) => void;
  readonly remove: (ids: readonly number[]) => void;
  // The ids of the chunks nearest the query, best first: at most `limit`, every chunk's score being its dot product
  // with the query, or 0 for a vector of another length.
  readonly nearest: (query: Float32Array, limit: number) => readonly number[];
  readonly size: () => number;
  // What the rows take, their spare room included.
  readonly bytes: () => number;
};

type Block = {
  readonly length: number;
  readonly values: Float32Array;
  readonly ids: Float64Array;
  readonly count: number;
};

const firstRows = 256;

// Room for `more` rows: exactly as many as the first read of every chunk needs, then a quarter more each time it
// fills, so the spare room stays small and a chunk added after each message rarely copies the rest.
const withRoom = (block: Block, more: number): Block => {
  if (block.count + more <= block.ids.length) return block;
  const rows = Math.max(firstRows, block.count + more, Math.ceil(block.ids.length * 1.25));
  const values = new Float32Array(rows * block.length);
  values.set(block.values.subarray(0, block.count * block.length));
  const ids = new Float64Array(rows);
  ids.set(block.ids.subarray(0, block.count));
  return { ...block, values, ids };
};

export const createVectorIndex = (): VectorIndex => {
  const blocks = createCell<ReadonlyMap<number, Block>>(new Map());

  const blockFor = (length: number): Block =>
    blocks.get().get(length) ?? { length, values: new Float32Array(0), ids: new Float64Array(0), count: 0 };

  const keep = (block: Block): void => {
    blocks.update((current) => new Map([...current, [block.length, block]]));
  };

  return {
    add: (rows) => {
      const byLength = Map.groupBy(rows, ({ vector }) => vector.length);
      for (const [length, group] of byLength) {
        const block = withRoom(blockFor(length), group.length);
        for (const [offset, { id, vector }] of group.entries()) {
          block.values.set(vector, (block.count + offset) * length);
          block.ids[block.count + offset] = id;
        }
        keep({ ...block, count: block.count + group.length });
      }
    },
    remove: (ids) => {
      const taken = new Set(ids);
      for (const block of blocks.get().values()) {
        let count = block.count;
        for (let row = count - 1; row >= 0; row -= 1) {
          if (!taken.has(block.ids[row] ?? -1)) continue;
          // The last row takes its place.
          count -= 1;
          block.ids[row] = block.ids[count] ?? 0;
          block.values.copyWithin(row * block.length, count * block.length, (count + 1) * block.length);
        }
        if (count !== block.count) keep({ ...block, count });
      }
    },
    nearest: (query, limit) => {
      if (limit <= 0) return [];
      const bestIds = new Float64Array(limit);
      const bestScores = new Float64Array(limit);
      let found = 0;
      const offer = (id: number, score: number): void => {
        const worst = found - 1;
        if (
          found === limit &&
          !(score > (bestScores[worst] ?? 0) || (score === bestScores[worst] && id < (bestIds[worst] ?? 0)))
        ) {
          return;
        }
        let at = found < limit ? found : limit - 1;
        if (found < limit) found += 1;
        while (
          at > 0 &&
          ((bestScores[at - 1] ?? 0) < score || (bestScores[at - 1] === score && (bestIds[at - 1] ?? 0) > id))
        ) {
          bestScores[at] = bestScores[at - 1] ?? 0;
          bestIds[at] = bestIds[at - 1] ?? 0;
          at -= 1;
        }
        bestScores[at] = score;
        bestIds[at] = id;
      };
      for (const { length, values, ids, count } of blocks.get().values()) {
        const isSameLength = length === query.length;
        for (let row = 0; row < count; row += 1) {
          let sum = 0;
          if (isSameLength) {
            const start = row * length;
            for (let index = 0; index < length; index += 1) sum += (query[index] ?? 0) * (values[start + index] ?? 0);
          }
          offer(ids[row] ?? 0, sum);
        }
      }
      return [...bestIds.subarray(0, found)];
    },
    size: () =>
      blocks
        .get()
        .values()
        .reduce((sum, { count }) => sum + count, 0),
    bytes: () =>
      blocks
        .get()
        .values()
        .reduce((sum, { values, ids }) => sum + values.byteLength + ids.byteLength, 0),
  };
};
