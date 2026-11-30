import { createKeptMap } from "#cell.ts";

// Evidence of time with someone, never tracking them: calendar events with them, journal days and day notes that
// mention them, his chat, and visits to places named after them. Location only knows where he is.

export type EvidenceKind = "calendar" | "place" | "journal" | "day_note" | "chat";

export type Evidence = {
  // The local day it was, such as 2026-11-20.
  readonly day: string;
  readonly kind: EvidenceKind;
  // When it began, when that's known, such as an event's start.
  readonly at?: string;
  // What it was, in a few words, such as an event's title or a place's name.
  readonly what?: string;
  // How long it lasted, for time together: an event's length or a visit's.
  readonly hours?: number;
};

// A line that mentions them, for moments together.
export type Moment = {
  readonly day: string;
  readonly text: string;
  readonly from: "journal" | "day_note";
  readonly page?: string;
};

// What counts most when two things happened on the same day.
const weight: Readonly<Record<EvidenceKind, number>> = { calendar: 4, place: 3, journal: 2, day_note: 1, chat: 0 };

const escapeRegExp = (text: string): string => text.replaceAll(/[.*+?^${}()|[\]\\]/gu, String.raw`\$&`);

const usableNames = (names: readonly string[]): readonly string[] => [
  ...new Set(names.map((name) => name.trim()).filter((name) => name.length >= 2)),
];

const alternativesOf = (names: readonly string[]): string =>
  names
    .toSorted((left, right) => right.length - left.length)
    .map((name) => escapeRegExp(name).replaceAll(/\s+/gu, String.raw`\s+`))
    .join("|");

// Whether a text names them, by any of their names, as whole words: "Leo's" names Leo, "Leonie" doesn't.
export const mentionOf = (names: readonly string[]): ((text: string) => boolean) => {
  const usable = usableNames(names);
  if (usable.length === 0) return () => false;
  const pattern = new RegExp(String.raw`(?<![\p{L}\p{N}])(?:${alternativesOf(usable)})(?![\p{L}\p{N}])`, "iu");
  return (text) => pattern.test(text);
};

const firstLetterOf = (text: string, at = 0): string => String.fromCodePoint(text.codePointAt(at) ?? 0);

// Which of several people a text names, each exactly as mentionOf says: one search finds every place where any of
// their names starts as a whole word, and only there, and only for those whose names begin with the letter found
// (as the same case-blind matching sees letters), is each one's own pattern tried. Everything written is read once
// for everyone, rather than once per person.
export const mentionsOf = (people: readonly (readonly string[])[]): ((text: string) => ReadonlySet<number>) => {
  const usable = people.map((names) => usableNames(names));
  const everyName = [...new Set(usable.flat())];
  if (everyName.length === 0) return () => new Set();
  const starts = new RegExp(String.raw`(?<![\p{L}\p{N}])(?=(?:${alternativesOf(everyName)})(?![\p{L}\p{N}]))`, "giu");
  const theirs = usable.map((names) =>
    names.length === 0 ? undefined : new RegExp(String.raw`^(?:${alternativesOf(names)})(?![\p{L}\p{N}])`, "iu"),
  );
  const firstLetters = usable.map((names) =>
    names.length === 0
      ? undefined
      : new RegExp(`^(?:${[...new Set(names.map((name) => escapeRegExp(firstLetterOf(name))))].join("|")})$`, "iu"),
  );
  const beginning = createKeptMap<string, readonly number[]>(4096);
  const whoBegins = (letter: string): readonly number[] => {
    const known = beginning.get(letter);
    if (known) return known;
    const found = firstLetters
      .map((pattern, index) => (pattern?.test(letter) === true ? index : -1))
      .filter((index) => index !== -1);
    beginning.set(letter, found);
    return found;
  };
  return (text) =>
    new Set(
      text.matchAll(starts).flatMap(({ index }) => {
        const rest = text.slice(index);
        return whoBegins(firstLetterOf(text, index)).filter((person) => theirs[person]?.test(rest) === true);
      }),
    );
};

const longestMoment = 200;

// The sentence in a text that names them, as plain words.
export const sentenceWith = (text: string, mentions: (text: string) => boolean): string | undefined => {
  const sentences = text
    .split("\n")
    .map((line) =>
      line
        .replace(/^\s*(?:[-*+]|\d+\.|#+)\s*/u, "")
        .replaceAll(/!\[[^\]]*\]\([^)]*\)/gu, "")
        .replaceAll(/\[([^\]]*)\]\([^)]*\)/gu, "$1")
        .replaceAll(/[*_`]/gu, "")
        .trim(),
    )
    .filter((line) => line !== "")
    .flatMap((line) => line.split(/(?<=[.!?])\s+(?=\p{Lu})/u));
  const found = sentences.find((sentence) => mentions(sentence));
  if (found === undefined) return undefined;
  return found.length > longestMoment ? `${found.slice(0, longestMoment - 1).trimEnd()}…` : found;
};

// The newest evidence: the latest day, and on one day what says most, such as an event over a chat.
export const latestOf = (evidence: readonly Evidence[]): Evidence | undefined =>
  evidence.reduce<Evidence | undefined>((best, next) => {
    if (best === undefined) return next;
    if (next.day !== best.day) return next.day > best.day ? next : best;
    if (weight[next.kind] !== weight[best.kind]) return weight[next.kind] > weight[best.kind] ? next : best;
    return (next.at ?? "") > (best.at ?? "") ? next : best;
  }, undefined);

// Time together since a day: the days with something real (a chat about them doesn't count) and the hours known.
export const togetherOf = (
  evidence: readonly Evidence[],
  since: string,
): { readonly days: number; readonly hours: number } => {
  const real = evidence.filter(({ day, kind }) => day >= since && kind !== "chat");
  const hours = real.reduce((sum, { hours: more = 0 }) => sum + more, 0);
  return { days: new Set(real.map(({ day }) => day)).size, hours: Math.round(hours * 2) / 2 };
};
