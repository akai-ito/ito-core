import { withoutSources } from "#memory/photos.ts";
import type { Chunk } from "#store/memory.ts";

export type Passage = { readonly address: string; readonly title: string; readonly text: string; readonly at: string };

export const pastConversations = { address: "conversation:past", title: "Past conversations" } as const;

const longestChunk = 1200;

export const toPageChunks = (address: string, title: string, markdown: string, at: string): readonly Chunk[] =>
  withoutSources(markdown)
    .split(/\n\s*\n/u)
    .map((paragraph) => paragraph.trim())
    .filter((paragraph) => paragraph !== "" && !/^#+\s/u.test(paragraph))
    .map((paragraph) => ({ address, title, text: `${title}: ${paragraph.slice(0, longestChunk)}`, at }));

export const toMessageChunk = (message: string, isYours: boolean, text: string, at: string): Chunk => ({
  ...pastConversations,
  message,
  text: `${isYours ? "You said" : "Ari said"}: ${text.trim().slice(0, longestChunk)}`,
  at,
});

const fusionConstant = 60;

// The chunks that best match a search, best first: the full-text matches and the vector matches (the ids of the
// nearest `limit * 3`, best first), fused by their ranks.
export const rank = (textMatches: readonly number[], byVector: readonly number[], limit: number): readonly number[] => {
  const scores = [textMatches, byVector].reduce(
    (total, ranking) =>
      ranking.reduce(
        (sum, id, index) => new Map([...sum, [id, (sum.get(id) ?? 0) + 1 / (fusionConstant + index + 1)]]),
        total,
      ),
    new Map<number, number>(),
  );
  return [...scores]
    .toSorted(([, left], [, right]) => right - left)
    .slice(0, limit)
    .map(([id]) => id);
};
