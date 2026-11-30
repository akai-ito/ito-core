import { existsSync, lstatSync, readFileSync, statSync } from "node:fs";
import path from "node:path";
import { readDimensions } from "#attachments/media.ts";
import { createCell } from "#cell.ts";
import { toTimestamp, type Cancel, type Clock } from "#clock.ts";
import type { AskFields, StepFacts } from "#engine/engine.ts";
import type { Identifiers } from "#identifiers.ts";
import {
  chaptersShelf,
  createChapters,
  toChapterDates,
  withoutChapterDates,
  type ChapterFacts,
  type ChapterSummary,
} from "#memory/chapters.ts";
import type { Embedder } from "#memory/embedder.ts";
import { applyEdit, isSameVersion, isSharplyShorter, toVersion, type BodyEdit } from "#memory/edits.ts";
import { toOneLine } from "#memory/gists.ts";
import { createLearntTools, learntShown, toLearnt, withLearnt, type LearntBody } from "#memory/learnt.ts";
import {
  dayTitle,
  formatPage,
  inMindPages,
  inMindTitles,
  inMindWords,
  isReading,
  linesWith,
  parsePage,
  shelves,
  toAddress,
  toDay,
  toLocation,
  toMarkdown,
  withTitle,
  wordsIn,
  type InMindPage,
  type Location,
  type Page,
  type Shelf,
} from "#memory/pages.ts";
import {
  imagesIn,
  isMediaName,
  keepPhotos,
  mediaFolder,
  mediaNameOf,
  mediaTypeOf,
  type KeptPhotos,
  type MediaFile,
} from "#memory/photos.ts";
import { mapsIn } from "#memory/maps.ts";
import type { MemoryMap } from "#protocol/types.ts";
import { mentions, toBoosted, toNames } from "#memory/vocabulary.ts";
import { rank, toMessageChunk, toPageChunks, type Passage } from "#memory/recall.ts";
import { openThread, type GitAccess, type Thread } from "#memory/thread.ts";
import { withoutBlocks } from "#replies/blocks.ts";
import { fail, ok, type Result } from "#result.ts";
import type { LearntLine, MemoryStore, StoredChunk } from "#store/memory.ts";
import type { Settings } from "#store/store.ts";
import { createMemoryTools, type Copy, type Saved } from "#memory/tools.ts";
import { fieldOf, stringsOf, textOf } from "#tools/input.ts";
import type { Tool } from "#tools/mcp.ts";
import type { Info } from "#turns/turns.ts";

export type LinkBody = { readonly address: string; readonly title: string; readonly aliases: readonly string[] };

// A photo a page shows, from the media folder: the source as the page's Markdown has it, and its name there.
export type PhotoBody = {
  readonly source: string;
  readonly name: string;
  readonly width?: number;
  readonly height?: number;
};

export type PageBody = {
  readonly address: string;
  readonly title: string;
  readonly gist?: string;
  readonly circle?: string;
  readonly shelf: Shelf | InMindPage;
  readonly aliases: readonly string[];
  readonly links: readonly LinkBody[];
  readonly changed_at: string;
  readonly markdown: string;
  readonly photos?: readonly PhotoBody[];
  // The maps its story shows: a day's route or a trip.
  readonly maps?: readonly MemoryMap[];
  // On a chapter: when it began and ended, when Kumo noticed it, and what it drew on.
  readonly chapter?: ChapterFacts;
};

// A photo from the media folder, to send as it is.
export type MediaBody = { readonly file: string; readonly mediaType: string; readonly size: number };

type ReadPage = Omit<PageBody, "links" | "photos" | "maps" | "chapter"> & {
  readonly links: readonly string[];
  readonly began?: string;
  readonly ended?: string;
  readonly noticed?: string;
};

export type PageSummary = {
  readonly address: string;
  readonly title: string;
  readonly gist?: string;
  readonly circle?: string;
  readonly changed_at: string;
};

export type RecentChangeBody = {
  readonly change: string;
  readonly address: string;
  readonly title: string;
  readonly at: string;
  readonly note?: string;
};

// A passage a search found: on a page, or a message of a past conversation (`message`).
export type Hit = Passage & { readonly message?: string };

export type ChangeBody = {
  readonly change: string;
  readonly address: string;
  readonly title: string;
  readonly at: string;
  readonly before?: string;
  readonly after?: string;
};

export type SeededPage = {
  readonly address: string;
  readonly title: string;
  readonly gist?: string;
  readonly circle?: string;
  readonly contact?: string;
  readonly note?: string;
  readonly began?: string;
  readonly ended?: string;
  readonly noticed?: string;
  readonly learnt?: string;
  readonly aliases: readonly string[];
  readonly links: readonly string[];
  readonly markdown: string;
};

export type Memory = {
  readonly ready: Promise<void>;
  readonly tools: readonly Tool[];
  readonly inMindText: () => string;
  readonly inMind: () => readonly PageBody[];
  readonly shelves: () => readonly { readonly shelf: Shelf; readonly count: number }[];
  readonly pages: (shelf: Shelf) => readonly PageSummary[];
  readonly recent: () => readonly RecentChangeBody[];
  // The chapters of their life Kumo has noticed: still going first, then the latest to end.
  readonly chapters: () => readonly ChapterSummary[];
  // What Kumo learnt about them lately, newest first.
  readonly learnt: () => readonly LearntBody[];
  // The passages that best match a search, pages' and past conversations' alike, best first.
  readonly search: (query: string, limit: number) => Promise<readonly Hit[]>;
  // The latest changes to one page, newest first.
  readonly changesOf: (address: string, limit: number) => readonly RecentChangeBody[];
  readonly page: (
    address: string,
  ) => Result<PageBody, { readonly code: "invalid" | "not_found"; readonly detail: string }>;
  readonly change: (id: string) => Promise<ChangeBody | undefined>;
  readonly media: (name: string) => MediaBody | undefined;
  readonly seed: (page: SeededPage) => Promise<Result<string, string>>;
  // Changes a people page's circle or the contact it's linked to (null takes the link away), leaving the rest as it
  // is, such as linking a page to their card or renaming a circle.
  readonly setPersonFields: (
    address: string,
    fields: { readonly circle?: string; readonly contact?: string | null },
    note: string,
  ) => Promise<Result<string, string>>;
  readonly isBackedUp: () => boolean;
  readonly pushedAt: () => string | undefined;
  readonly remote: () => Promise<string | undefined>;
  readonly attach: (url: string) => Promise<Result<undefined, string>>;
  readonly detach: () => Promise<Result<undefined, string>>;
  readonly indexConversation: () => void;
  readonly sync: () => Promise<void>;
  readonly boostedNames: () => Promise<readonly string[]>;
  readonly withThread: <Value>(work: (thread: Thread) => Promise<Value>) => Promise<Value>;
  readonly indexText: (address: string, title: string, text: string | undefined) => Promise<void>;
  // A page's version now, or undefined when there's no page there, such as before a dream changes it.
  readonly versionOf: (address: string) => Promise<string | undefined>;
  // Puts a page back as it was at a version, or takes it away when it had none, such as undoing a dream's change.
  readonly revert: (address: string, version: string | undefined, note: string) => Promise<Result<undefined, string>>;
  readonly close: () => Promise<void>;
};

// How memory reaches its remote: the credentials to push with, and what came of each push.
export type RemoteAccess = {
  readonly access: () => Promise<Result<GitAccess, string>>;
  readonly pushed: (outcome: Result<undefined, string>, remote: string) => void;
};

const machineAccess: RemoteAccess = {
  access: () => Promise.resolve(ok({})),
  pushed: () => {
    // This machine's own credentials: nothing to report to.
  },
};

export type MemoryOptions = {
  readonly directory: string;
  readonly store: MemoryStore;
  readonly settings: Settings;
  readonly clock: Clock;
  readonly identifiers: Identifiers;
  readonly embedder: Embedder;
  readonly recordStep: (facts: StepFacts) => boolean;
  readonly approve: (fields: AskFields) => Promise<boolean>;
  readonly info: Info;
  readonly timeZone: () => string;
  readonly pushDelayMs?: number;
  readonly remote?: RemoteAccess;
  // Kumo's workspace, where photos for a page come from, such as uploads from the chat.
  readonly workspace?: string;
};

const indexModelSetting = "memory_index_model";
const indexedSetting = "memory_indexed_commit";
const pushedAtSetting = "memory_pushed_at";
const failingSinceSetting = "memory_push_failing_since";
const dayMs = 24 * 60 * 60 * 1000;
const longestPushDelayMs = 60 * 60 * 1000;
const passagesPerRecall = 6;
const recentChanges = 20;
const boostDays = 28;
const boostMessages = 200;

// The remote has commits this Thread doesn't, so the push was turned away.
const isTurnedAway = (failure: string): boolean => /\[rejected\]|non-fast-forward|fetch first/u.test(failure);

const isInMindPage = (shelf: Shelf | InMindPage): shelf is InMindPage =>
  (inMindPages as readonly string[]).includes(shelf);

const onlyPeople = "Only a page about one person has a circle.";

const onlyPeopleContact = "Only a page about one person links to a contact.";

// A page in mind that's grown long: a nudge for next time, never a refusal, so nothing is squeezed to fit.
const longNote = (title: string, markdown: string): string | undefined => {
  const words = wordsIn(markdown);
  return words <= inMindWords
    ? undefined
    : `${title} runs to ${String(words)} words, and it's in your mind on every turn. When you're next in it, move ` +
        "what isn't needed every turn to a shelf page or ## Earlier, in whole sentences; never shorten words or " +
        "drop spaces to make it fit.";
};

const readingOnPage =
  "That's your reading of them, and a page keeps what they told you and what happened: say what they said, or ask " +
  "them before anything like it becomes part of a page.";

const minimumWord = 3;

const mostCopies = 20;

const learntLines = (lines: readonly LearntLine[]): readonly LearntBody[] =>
  lines.map(({ id, address, learnt, at }) => ({ text: learnt, at, address, change: id }));

const readingInJournal =
  "The journal is their own diary, in their words: it keeps what happened and what they said. Leave your reading " +
  "of them out.";

const noTimeHeadings = "Write the day as one flowing entry in short paragraphs, without time headings.";

const timeHeading = /^#{1,6}\s*\d{1,2}:\d{2}\s*$/mu;

const journalDayPattern = /^\d{4}-\d{2}-\d{2}$/u;

const isJournalDay = (text: string): boolean => {
  const at = Date.parse(`${text}T00:00:00.000Z`);
  return journalDayPattern.test(text) && !Number.isNaN(at) && new Date(at).toISOString().startsWith(text);
};

// The photos a page keeps that new words would leave out: never dropped, only moved.
const droppedPhotos = (before: string, after: string): readonly string[] => {
  const kept = new Set(imagesIn(after).map(({ source }) => path.basename(source)));
  return imagesIn(before)
    .map(({ source }) => path.basename(source))
    .filter((name) => !kept.has(name));
};

const keepEveryPhoto = (dropped: readonly string[]): string =>
  `That leaves out ${dropped.length === 1 ? "a photo" : `${String(dropped.length)} photos`} the day keeps ` +
  `(${dropped.join(", ")}): keep every photo, where it belongs in the story.`;

const fallbackTitle = (location: Location): string =>
  isInMindPage(location.shelf)
    ? inMindTitles[location.shelf]
    : location.shelf === "journal"
      ? dayTitle(location.path.slice("journal/".length, -".md".length))
      : path.basename(location.path, ".md");

export const createMemory = ({
  directory,
  store,
  settings,
  clock,
  identifiers,
  embedder,
  recordStep,
  approve,
  info,
  timeZone,
  pushDelayMs = 30_000,
  remote = machineAccess,
  workspace,
}: MemoryOptions): Memory => {
  const thread = createCell<Thread | undefined>(undefined);
  const writes = createCell<Promise<unknown>>(Promise.resolve());
  const pushTimer = createCell<Cancel | undefined>(undefined);
  const pushAttempts = createCell(0);
  const hasRemote = createCell(false);
  const isClosed = createCell(false);

  const opened = (): Thread => {
    const current = thread.get();
    if (!current) throw new Error("The Thread isn't open yet.");
    return current;
  };

  const serially = <Value>(work: () => Promise<Value>): Promise<Value> => {
    const run = async (): Promise<Value> => {
      try {
        await writes.get();
      } catch {
        info("A memory write before this one failed", {});
      }
      return work();
    };
    const next = run();
    writes.set(next);
    return next;
  };

  const changedAt = createCell<ReadonlyMap<string, string>>(new Map());
  const refreshChangedAt = (): void => {
    changedAt.set(new Map(store.latestChanges().map(({ address, at }) => [address, at])));
  };

  const fileChangedAt = (location: Location): string => {
    const known = changedAt.get().get(location.address);
    if (known !== undefined) return known;
    const { mtimeMs } = statSync(path.join(opened().directory, location.path));
    return toTimestamp(mtimeMs);
  };

  const readParsed = (location: Location): Page | undefined => {
    const fields = opened().page(location.path);
    return fields && withTitle(fields, fallbackTitle(location));
  };

  const readPage = (location: Location): ReadPage | undefined => {
    const page = readParsed(location);
    if (!page) return undefined;
    const { title, gist, circle, began, ended, noticed, aliases, links, markdown } = page;
    return {
      address: location.address,
      shelf: location.shelf,
      title,
      ...(gist !== undefined && { gist }),
      ...(circle !== undefined && { circle }),
      ...(began !== undefined && { began }),
      ...(ended !== undefined && { ended }),
      ...(noticed !== undefined && { noticed }),
      aliases,
      links,
      markdown,
      changed_at: fileChangedAt(location),
    };
  };

  const toLink = (address: string): LinkBody | undefined => {
    const location = toLocation(address);
    if (!location.ok) return undefined;
    const page = readParsed(location.value);
    return page && { address: location.value.address, title: page.title, aliases: page.aliases };
  };

  const isInThread = (file: string): boolean => existsSync(path.join(opened().directory, file));

  const mediaFile = (name: string): string | undefined => {
    if (!isMediaName(name)) return undefined;
    const file = path.join(opened().directory, mediaFolder, name);
    return lstatSync(file, { throwIfNoEntry: false })?.isFile() === true ? file : undefined;
  };

  const photosOf = (page: ReadPage): readonly PhotoBody[] => {
    const location = toLocation(page.address);
    if (!location.ok) return [];
    const photos = imagesIn(page.markdown)
      .map(({ source }) => {
        const name = mediaNameOf(location.value.path, source);
        const file = name === undefined ? undefined : mediaFile(name);
        if (name === undefined || file === undefined) return;
        const size = readDimensions(readFileSync(file), mediaTypeOf(name));
        return { source, name, ...(size && { width: size.width, height: size.height }) };
      })
      .filter((photo) => photo !== undefined);
    return new Map(photos.map((photo) => [photo.source, photo])).values().toArray();
  };

  const readAt = (address: string): ReadPage | undefined => {
    const location = toLocation(address);
    return location.ok ? readPage(location.value) : undefined;
  };

  const chapters = createChapters({
    pages: () =>
      opened()
        .files()
        .filter((file) => file.startsWith(`${chaptersShelf}/`))
        .map((file) => readAt(toAddress(file)))
        .filter((page) => page !== undefined),
    photosOf: (address) => {
      const page = readAt(address);
      return page ? photosOf(page) : [];
    },
    exists: (address) => readAt(address) !== undefined,
  });

  const toPageBody = ({ began, ended, noticed, ...page }: ReadPage): PageBody => {
    const photos = photosOf(page);
    const maps = mapsIn(page.markdown);
    const chapter =
      page.shelf === chaptersShelf
        ? chapters.factsOf({
            ...page,
            ...(began !== undefined && { began }),
            ...(ended !== undefined && { ended }),
            ...(noticed !== undefined && { noticed }),
          })
        : undefined;
    return {
      ...page,
      links: page.links.map((address) => toLink(address)).filter((link) => link !== undefined),
      ...(photos.length > 0 && { photos }),
      ...(maps.length > 0 && { maps }),
      ...(chapter && { chapter }),
    };
  };

  // The photos new Markdown names, copied into memory, and the Markdown pointing at them.
  const keep = (markdown: string, location: Location): Promise<Result<KeptPhotos, string>> =>
    keepPhotos({ markdown, page: location.path, workspace, isInThread });

  const indexPage = async (location: Location, title: string, markdown: string | undefined): Promise<void> => {
    if (markdown === undefined || isInMindPage(location.shelf)) {
      store.replaceChunks(location.address, []);
      return;
    }
    const chunks = toPageChunks(location.address, title, markdown, toTimestamp(clock.now()));
    const vectors = await embedder.passages(chunks.map((chunk) => chunk.text));
    store.replaceChunks(
      location.address,
      chunks.map((chunk, index) => ({ ...chunk, ...(vectors[index] && { vector: vectors[index] }) })),
    );
  };

  const isBackedUp = (): boolean => {
    const failingSince = settings.setting(failingSinceSetting) ?? "";
    return hasRemote.get() && (failingSince === "" || clock.now() - Date.parse(failingSince) < dayMs);
  };

  // Pushes once. Turned away because the remote moved on, say by a merged pull request, it
  // fast-forwards and pushes again; it never merges, and never forces.
  const pushOnce = async (): Promise<Result<undefined, string>> => {
    const access = await remote.access();
    if (!access.ok) return access;
    const pushed = await opened().push(access.value);
    if (pushed.ok || !isTurnedAway(pushed.failure)) return pushed;
    const pulled = await opened().pull(access.value);
    if (!pulled.ok) return pulled;
    if (pulled.value === "pulled") await catchUp();
    return opened().push(access.value);
  };

  const settle = async (pushed: Result<undefined, string>): Promise<void> => {
    remote.pushed(pushed, (await opened().remoteUrl()) ?? "");
    if (pushed.ok) {
      settings.setSetting(pushedAtSetting, toTimestamp(clock.now()));
      settings.setSetting(failingSinceSetting, "");
      pushAttempts.set(0);
      return;
    }
    if (!settings.setting(failingSinceSetting)) settings.setSetting(failingSinceSetting, toTimestamp(clock.now()));
    const attempts = pushAttempts.update((count) => count + 1);
    info("Memory couldn't be pushed to its remote, so it'll try again", { attempts, error: pushed.failure });
    schedulePush(Math.min(pushDelayMs * 2 ** attempts, longestPushDelayMs));
  };

  const push = async (): Promise<void> => {
    pushTimer.set(undefined);
    if (isClosed.get()) return;
    hasRemote.set(await opened().hasRemote());
    if (!hasRemote.get()) return;
    await settle(await pushOnce());
  };

  const stopPushing = (): void => {
    pushTimer.get()?.();
    pushTimer.set(undefined);
    pushAttempts.set(0);
    settings.setSetting(failingSinceSetting, "");
  };

  const schedulePush = (delayMs = pushDelayMs): void => {
    if (pushTimer.get() || isClosed.get()) return;
    pushTimer.set(
      clock.after(delayMs, () => {
        void serially(push);
      }),
    );
  };

  const commit = async (
    location: Location,
    title: string,
    text: string | undefined,
    message: string,
    note: string | undefined,
    media: readonly MediaFile[] = [],
    learnt?: string,
  ): Promise<Result<string, string>> => {
    const full = withLearnt(note ? `${message}\n\n${note}` : message, learnt);
    const committed =
      text === undefined || media.length === 0
        ? await opened().write(location.path, text, full)
        : await opened().writeFiles([{ file: location.path, text }, ...media], full);
    if (!committed.ok) return committed;
    const id = identifiers.change();
    const at = toTimestamp(clock.now());
    store.recordChange({
      id,
      address: location.address,
      title,
      file: location.path,
      commit: committed.value,
      ...(note !== undefined && { note }),
      ...(learnt !== undefined && { learnt }),
      at,
    });
    settings.setSetting(indexedSetting, committed.value);
    changedAt.update((current) => new Map([...current, [location.address, at]]));
    await indexPage(location, title, text === undefined ? undefined : parsePage(text, title).markdown);
    schedulePush();
    return ok(id);
  };

  // Every page that still says any of the words, in its body, title or gist (a journal day's gist is its preview),
  // journal days and the pages in mind included, so a correction can reach every copy.
  const findCopies = async (given: readonly string[], except?: string): Promise<readonly Copy[]> => {
    const words = given.map((word) => word.trim().toLowerCase()).filter((word) => word.length >= minimumWord);
    if (words.length === 0) return [];
    const says = (text: string | undefined): boolean =>
      text !== undefined && words.some((word) => text.toLowerCase().includes(word));
    const found = opened()
      .files()
      .map((file) => toLocation(toAddress(file)))
      .filter((location) => location.ok)
      .map(({ value: location }) => ({ location, page: readParsed(location) }))
      .filter(
        (entry): entry is { readonly location: Location; readonly page: Page } =>
          entry.page !== undefined && entry.location.address !== except,
      )
      .map(({ location, page }) => ({
        location,
        page,
        lines: linesWith(page.markdown, words),
        inGist: says(page.gist),
        inTitle: says(page.title),
      }))
      .filter(({ lines, inGist, inTitle }) => lines.length > 0 || inGist || inTitle)
      .toSorted((left, right) => left.location.address.localeCompare(right.location.address))
      .slice(0, mostCopies);
    return Promise.all(
      found.map(async ({ location, page, lines, inGist, inTitle }) => ({
        address: location.address,
        title: page.title,
        version: (await currentVersion(location)) ?? "",
        lines,
        ...(inGist && page.gist !== undefined && { gist: page.gist }),
        ...(inTitle && { inTitle }),
      })),
    );
  };

  // After a correction, the copies it hasn't reached yet; undefined when nothing was being corrected.
  const copiesOf = async (words: readonly string[], except: string): Promise<readonly Copy[] | undefined> =>
    words.some((word) => word.trim().length >= minimumWord) ? findCopies(words, except) : undefined;

  const writePage = (input: unknown): Promise<Result<{ readonly title: string; readonly change: string }, string>> =>
    serially(async () => {
      const location = toLocation(textOf(input, "address").trim());
      if (!location.ok) return location;
      const isFixed = isInMindPage(location.value.shelf);
      const existing = readPage(location.value);
      const title = isFixed
        ? fallbackTitle(location.value)
        : textOf(input, "title").trim() || (existing?.title ?? fallbackTitle(location.value));
      const markdown = toMarkdown(textOf(input, "body"));
      const gist = toOneLine(textOf(input, "gist")) || existing?.gist;
      const note = toOneLine(textOf(input, "note")) || undefined;
      const circle = toOneLine(textOf(input, "circle")) || existing?.circle;
      const contact = toOneLine(textOf(input, "contact")) || readParsed(location.value)?.contact;
      // Seeded as given, noticed day and all: a chapter from elsewhere keeps its own.
      const [began, ended, noticed] = ["began", "ended", "noticed"].map((field) => textOf(input, field).trim());
      const text =
        markdown === ""
          ? undefined
          : formatPage({
              title,
              ...(gist !== undefined && { gist }),
              ...(circle !== undefined && { circle }),
              ...(contact !== undefined && { contact }),
              ...(began && { began }),
              ...(ended && { ended }),
              ...(noticed && { noticed }),
              aliases: stringsOf(input, "aliases"),
              links: stringsOf(input, "links"),
              markdown,
            });
      if (text === opened().read(location.value.path)) return fail(`${title} already says exactly that.`);
      const verb = text === undefined ? "Delete" : existing ? "Update" : "Add";
      const learnt = toOneLine(textOf(input, "learnt")) || undefined;
      const committed = await commit(location.value, title, text, `${verb} ${title}`, note, [], learnt);
      return committed.ok ? ok({ title, change: committed.value }) : committed;
    });

  // One day's journal entry, written whole: the dream writes it in their own voice from the day's notes and
  // everything else it read, and rewrites it when it learns more, such as something they mention days later.
  const writeJournal = (
    input: unknown,
  ): Promise<Result<{ readonly address: string; readonly title: string; readonly photos: number }, string>> =>
    serially(async () => {
      const today = toDay(clock.now(), timeZone());
      const day = textOf(input, "day").trim();
      if (!isJournalDay(day)) return fail("Give the day it's about, as YYYY-MM-DD.");
      if (day > today) return fail("A journal entry is for a day that's happened: not a later day.");
      const location = toLocation(`memory:journal/${day}`);
      if (!location.ok) return location;
      const given = textOf(input, "text").trim();
      if (given === "") return fail("A journal entry needs text.");
      if (isReading(given)) return fail(readingInJournal);
      if (timeHeading.test(given)) return fail(noTimeHeadings);
      const learnt = toLearnt(input);
      if (!learnt.ok) return learnt;
      const words = await keep(given, location.value);
      if (!words.ok) return words;
      const existing = readPage(location.value);
      const dropped = droppedPhotos(existing?.markdown ?? "", words.value.markdown);
      if (dropped.length > 0) return fail(keepEveryPhoto(dropped));
      const title = dayTitle(day);
      const text = formatPage({
        title,
        gist: toOneLine(textOf(input, "gist")),
        aliases: [],
        links: stringsOf(input, "links"),
        markdown: toMarkdown(words.value.markdown),
      });
      if (text === opened().read(location.value.path)) return fail(`${title} already says exactly that.`);
      const committed = await commit(
        location.value,
        title,
        text,
        `Journal ${day}`,
        toOneLine(textOf(input, "note")),
        words.value.files,
        learnt.value,
      );
      return committed.ok ? ok({ address: location.value.address, title, photos: words.value.count }) : committed;
    });

  const currentVersion = async (location: Location): Promise<string | undefined> => {
    const [latest] = await opened().history(location.path, 1);
    return latest && !latest.isDeleted ? toVersion(latest.commit) : undefined;
  };

  const toBodyEdit = (input: unknown, replacement: string): Result<BodyEdit | undefined, string> => {
    const old = fieldOf(input, "old_text");
    const start = fieldOf(input, "start_line");
    const end = fieldOf(input, "end_line");
    if (typeof old === "string" && (start !== undefined || end !== undefined)) {
      return fail("Give either old_text or start_line and end_line, not both.");
    }
    if (typeof old === "string") return ok({ kind: "passage", old, new: replacement });
    if (typeof start === "number" && typeof end === "number")
      return ok({ kind: "lines", start, end, new: replacement });
    if (start !== undefined || end !== undefined) return fail("Give both start_line and end_line.");
    return ok(undefined);
  };

  const editPage = (input: unknown): Promise<Result<Saved, string>> =>
    serially(async () => {
      const location = toLocation(textOf(input, "address").trim());
      if (!location.ok) return location;
      const existing = readParsed(location.value);
      const version = await currentVersion(location.value);
      if (!existing || version === undefined) {
        return fail(`There's no page at ${location.value.address}. Make a new page with write_page.`);
      }
      if (!isSameVersion(textOf(input, "version").trim(), version)) {
        return fail(
          `${existing.title} has changed since you read it: it's at version ${version} now. Read it again, then edit.`,
        );
      }
      if (location.value.shelf !== "journal" && isReading(textOf(input, "new_text"))) return fail(readingOnPage);
      const dates = toChapterDates(input, location.value.shelf, existing, toDay(clock.now(), timeZone()));
      if (!dates.ok) return dates;
      const learnt = toLearnt(input);
      if (!learnt.ok) return learnt;
      const replacement = await keep(textOf(input, "new_text"), location.value);
      if (!replacement.ok) return replacement;
      const bodyEdit = toBodyEdit(input, replacement.value.markdown);
      if (!bodyEdit.ok) return bodyEdit;
      const markdown = bodyEdit.value ? applyEdit(existing.markdown, bodyEdit.value) : ok(existing.markdown);
      if (!markdown.ok) return markdown;
      if (isSharplyShorter(existing.markdown, markdown.value)) {
        return fail(
          `That would remove more than half of ${existing.title}. Edit it a part at a time, or forget the page ` +
            "with forget_page if it should go.",
        );
      }
      const isFixed = isInMindPage(location.value.shelf);
      const title = isFixed ? existing.title : textOf(input, "title").trim() || existing.title;
      const gist = toOneLine(textOf(input, "gist")) || existing.gist;
      const circle = toOneLine(textOf(input, "circle"));
      if (circle !== "" && location.value.shelf !== "people") return fail(onlyPeople);
      const contact = toOneLine(textOf(input, "contact"));
      if (contact !== "" && location.value.shelf !== "people") return fail(onlyPeopleContact);
      const listOr = (field: string, fallback: readonly string[]): readonly string[] =>
        Array.isArray(fieldOf(input, field)) ? stringsOf(input, field) : fallback;
      const text = formatPage({
        ...withoutChapterDates(existing),
        title,
        ...(gist !== undefined && { gist }),
        ...(circle !== "" && { circle }),
        ...(contact !== "" && { contact }),
        ...dates.value,
        aliases: listOr("aliases", existing.aliases),
        links: listOr("links", existing.links),
        markdown: markdown.value,
      });
      if (text === opened().read(location.value.path)) return fail(`${title} already says exactly that.`);
      const committed = await commit(
        location.value,
        title,
        text,
        `Update ${title}`,
        toOneLine(textOf(input, "note")),
        replacement.value.files,
        learnt.value,
      );
      if (!committed.ok) return committed;
      const copies = await copiesOf(stringsOf(input, "corrects"), location.value.address);
      const long = isFixed ? longNote(title, markdown.value) : undefined;
      return ok({
        title,
        change: committed.value,
        version: (await currentVersion(location.value)) ?? "",
        photos: replacement.value.count,
        ...(long !== undefined && { note: long }),
        ...(copies && { copies }),
      });
    });

  const writeNewPage = (input: unknown): Promise<Result<Saved, string>> =>
    serially(async () => {
      const location = toLocation(textOf(input, "address").trim());
      if (!location.ok) return location;
      const existing = readParsed(location.value);
      if (existing) {
        return fail(`${existing.title} is already a page. Read it with read_page, then change it with edit_page.`);
      }
      if (toMarkdown(textOf(input, "body")) === "") return fail("A new page needs a body.");
      if (location.value.shelf !== "journal" && isReading(textOf(input, "body"))) return fail(readingOnPage);
      const dates = toChapterDates(input, location.value.shelf, undefined, toDay(clock.now(), timeZone()));
      if (!dates.ok) return dates;
      const learnt = toLearnt(input);
      if (!learnt.ok) return learnt;
      const body = await keep(textOf(input, "body"), location.value);
      if (!body.ok) return body;
      const markdown = toMarkdown(body.value.markdown);
      const title = isInMindPage(location.value.shelf)
        ? fallbackTitle(location.value)
        : textOf(input, "title").trim() || fallbackTitle(location.value);
      const circle = toOneLine(textOf(input, "circle"));
      if (circle !== "" && location.value.shelf !== "people") return fail(onlyPeople);
      const contact = toOneLine(textOf(input, "contact"));
      if (contact !== "" && location.value.shelf !== "people") return fail(onlyPeopleContact);
      const text = formatPage({
        title,
        gist: toOneLine(textOf(input, "gist")),
        ...(circle !== "" && { circle }),
        ...(contact !== "" && { contact }),
        ...dates.value,
        aliases: stringsOf(input, "aliases"),
        links: stringsOf(input, "links"),
        markdown,
      });
      const committed = await commit(
        location.value,
        title,
        text,
        `Add ${title}`,
        toOneLine(textOf(input, "note")),
        body.value.files,
        learnt.value,
      );
      const long = isInMindPage(location.value.shelf) ? longNote(title, markdown) : undefined;
      return committed.ok
        ? ok({
            title,
            change: committed.value,
            version: (await currentVersion(location.value)) ?? "",
            photos: body.value.count,
            ...(long !== undefined && { note: long }),
          })
        : committed;
    });

  // A forgotten page takes what Kumo learnt from it out of the Library too.
  const forgetPage = (location: Location, title: string, reason: string): Promise<Result<string, string>> =>
    serially(async () => {
      const forgotten = await commit(location, title, undefined, `Forget ${title}`, reason);
      if (forgotten.ok) store.withdrawLearnt({ address: location.address });
      return forgotten;
    });

  const restorePage = (location: Location, version: string, note: string): Promise<Result<Saved, string>> =>
    serially(async () => {
      const text = await opened().readAt(version, location.path);
      if (text === undefined) return fail(`${location.address} has no version ${version}. See page_history.`);
      if (text === opened().read(location.path)) return fail("The page already says exactly that.");
      const { title } = parsePage(text, fallbackTitle(location));
      const committed = await commit(location, title, text, `Restore ${title}`, note);
      return committed.ok
        ? ok({ title, change: committed.value, version: (await currentVersion(location)) ?? "", photos: 0 })
        : committed;
    });

  // The chunks that best match a search, best first: full-text and vector matches fused, read by id.
  const ranked = (query: string, vector: Float32Array, limit: number): readonly StoredChunk[] =>
    store.chunksOf(rank(store.searchText(query, limit * 3), store.nearest(vector, limit * 3), limit));

  const recall = async (query: string): Promise<readonly Passage[]> => {
    const vector = await embedder.query(query);
    return ranked(query, vector, passagesPerRecall).map(({ address, title, text, at }) => ({
      address,
      title,
      text,
      at,
    }));
  };

  const indexConversation = (): void => {
    void serially(async () => {
      const messages = store.unindexedMessages();
      if (messages.length === 0) return;
      const chunks = messages.map(({ id, role, text, at }) =>
        toMessageChunk(id, role === "user", withoutBlocks(text), at),
      );
      try {
        const vectors = await embedder.passages(chunks.map((chunk) => chunk.text));
        store.addChunks(
          chunks.map((chunk, index) => ({ ...chunk, ...(vectors[index] && { vector: vectors[index] }) })),
        );
      } catch (error) {
        info("Past conversations couldn't be added to memory's search yet", { error: String(error) });
      }
    });
  };

  const reindex = async (): Promise<void> => {
    store.clearChunks();
    for (const file of opened().files()) {
      const location = toLocation(toAddress(file));
      if (!location.ok) continue;
      const page = readPage(location.value);
      if (page) await indexPage(location.value, page.title, page.markdown);
    }
    settings.setSetting(indexModelSetting, embedder.model);
    indexConversation();
  };

  const catchUpWith = async (head: string, indexed: string): Promise<void> => {
    const changes = await opened().changedFiles(indexed, head);
    for (const { file, isDeleted } of changes) {
      const location = toLocation(toAddress(file));
      if (!location.ok) continue;
      const page = isDeleted ? undefined : readPage(location.value);
      await indexPage(location.value, page?.title ?? "", page?.markdown);
      if (!page) continue;
      const at = toTimestamp(clock.now());
      store.recordChange({
        id: identifiers.change(),
        address: page.address,
        title: page.title,
        file,
        commit: head,
        before: indexed,
        at,
      });
      changedAt.update((current) => new Map([...current, [page.address, at]]));
    }
  };

  const catchUp = async (): Promise<void> => {
    const head = await opened().head();
    const indexed = settings.setting(indexedSetting);
    if (head === indexed && settings.setting(indexModelSetting) === embedder.model) return;
    try {
      if (indexed === undefined || settings.setting(indexModelSetting) !== embedder.model) await reindex();
      else await catchUpWith(head, indexed);
    } catch (error) {
      info("Memory's search couldn't catch up with the Thread, so it starts again", { error: String(error) });
      await reindex();
    }
    settings.setSetting(indexedSetting, head);
  };

  const ready = (async (): Promise<void> => {
    thread.set(await openThread(directory));
    hasRemote.set(await opened().hasRemote());
    refreshChangedAt();
    await serially(catchUp);
    indexConversation();
    schedulePush();
  })();

  const sync = async (): Promise<void> => {
    await ready;
    await serially(catchUp);
  };

  const whenReady = async <Value>(work: () => Promise<Value>): Promise<Value> => {
    await sync();
    return work();
  };

  const tools = createMemoryTools({
    whenReady,
    recall,
    currentVersion,
    readText: (file) => opened().read(file),
    readTextAt: (version, file) => opened().readAt(version, file),
    history: (file) => opened().history(file),
    find: readParsed,
    titleOf: fallbackTitle,
    edit: editPage,
    writeNew: writeNewPage,
    forget: forgetPage,
    restore: restorePage,
    journal: writeJournal,
    findCopies,
    findLearnt: (words) => learntLines(store.findLearnt(words)),
    recordStep,
    approve,
  });

  const learntTools = createLearntTools({
    whenReady,
    find: (words) => learntLines(store.findLearnt(words)),
    withdraw: (words) => {
      const found = learntLines(store.findLearnt(words));
      store.withdrawLearnt({ words });
      return found;
    },
  });

  const shelvedPages = (): readonly (Page & {
    readonly address: string;
    readonly shelf: string;
    readonly location: Location;
  })[] =>
    opened()
      .files()
      .map((file) => toLocation(toAddress(file)))
      .filter((location) => location.ok)
      .map(({ value: location }) => ({ location, page: readParsed(location) }))
      .filter(
        (entry): entry is { readonly location: Location; readonly page: Page } =>
          entry.page !== undefined && !isInMindPage(entry.location.shelf) && entry.location.shelf !== "journal",
      )
      .map(({ location, page }) => ({ ...page, address: location.address, shelf: location.shelf, location }));

  const inMind = (): readonly PageBody[] =>
    thread.get()
      ? inMindPages
          .map((name) => {
            const location = toLocation(`memory:${name}`);
            return location.ok ? readPage(location.value) : undefined;
          })
          .filter((page) => page !== undefined)
          .map((page) => toPageBody(page))
      : [];

  const summariesOf = (files: readonly string[]): readonly PageSummary[] =>
    files
      .map((file) => {
        const location = toLocation(toAddress(file));
        return location.ok ? readPage(location.value) : undefined;
      })
      .filter((page) => page !== undefined)
      .map(({ address, title, gist, circle, changed_at }) => ({
        address,
        title,
        ...(gist !== undefined && { gist }),
        ...(circle !== undefined && { circle }),
        changed_at,
      }));

  const inMindText = (): string => {
    const pages = inMind();
    return pages.length === 0
      ? ""
      : [
          "<in_mind>",
          "These pages from your memory are in your mind on every turn, as they are now.",
          ...pages.map(({ title, address, markdown }) => `\n## ${title} (${address})\n\n${markdown.trim()}`),
          "</in_mind>",
        ].join("\n");
  };

  return {
    ready,
    tools: [...tools, ...learntTools],
    inMindText,
    inMind,
    // Chapters are the Library's own row, from chapters(), rather than a shelf among the others.
    shelves: () => {
      const files = thread.get()?.files() ?? [];
      return shelves
        .filter((shelf) => shelf !== chaptersShelf)
        .map((shelf) => ({ shelf, count: files.filter((file) => file.startsWith(`${shelf}/`)).length }));
    },
    pages: (shelf) => {
      const summaries = summariesOf((thread.get()?.files() ?? []).filter((file) => file.startsWith(`${shelf}/`)));
      return summaries.toSorted(
        shelf === "journal"
          ? (left, right) => right.address.localeCompare(left.address)
          : (left, right) => left.title.localeCompare(right.title),
      );
    },
    recent: () =>
      store.recentChanges(recentChanges).map(({ id, address, title, note, at }) => ({
        change: id,
        address,
        title,
        at,
        ...(note !== undefined && { note }),
      })),
    chapters: () => (thread.get() ? chapters.list() : []),
    learnt: () => learntLines(store.learntLines(learntShown)),
    search: async (query, limit) => {
      await ready;
      const vector = await embedder.query(query);
      return ranked(query, vector, limit).map(({ address, title, message, text, at }) => ({
        address,
        title,
        ...(message !== undefined && { message }),
        text,
        at,
      }));
    },
    changesOf: (address, limit) =>
      store.changesOf(address, limit).map(({ id, address: changed, title, note, at }) => ({
        change: id,
        address: changed,
        title,
        at,
        ...(note !== undefined && { note }),
      })),
    page: (address) => {
      const location = toLocation(address);
      if (!location.ok) return fail({ code: "invalid", detail: location.failure });
      const page = thread.get() ? readPage(location.value) : undefined;
      return page ? ok(toPageBody(page)) : fail({ code: "not_found", detail: `There's no page at ${address}.` });
    },
    change: async (id) => {
      await ready;
      const found = store.findChange(id);
      if (!found) return;
      const [before, after] = await Promise.all([
        opened().readAt(found.before ?? `${found.commit}^`, found.file),
        opened().readAt(found.commit, found.file),
      ]);
      const fallback = found.title;
      return {
        change: found.id,
        address: found.address,
        title: found.title,
        at: found.at,
        ...(before !== undefined && { before: parsePage(before, fallback).markdown }),
        ...(after !== undefined && { after: parsePage(after, fallback).markdown }),
      };
    },
    media: (name) => {
      const file = thread.get() ? mediaFile(name) : undefined;
      return file === undefined ? undefined : { file, mediaType: mediaTypeOf(name), size: statSync(file).size };
    },
    setPersonFields: (address, fields, note) =>
      whenReady(() =>
        serially(async () => {
          const location = toLocation(address);
          if (!location.ok) return location;
          if (location.value.shelf !== "people") return fail(onlyPeopleContact);
          const existing = readParsed(location.value);
          if (!existing) return fail(`There's no page at ${address}.`);
          const { title, gist, began, ended, noticed, aliases, links, markdown } = existing;
          const circle = fields.circle ?? existing.circle;
          const contact = fields.contact === undefined ? existing.contact : (fields.contact ?? undefined);
          const text = formatPage({
            title,
            ...(gist !== undefined && { gist }),
            ...(circle !== undefined && { circle }),
            ...(contact !== undefined && { contact }),
            ...(began !== undefined && { began }),
            ...(ended !== undefined && { ended }),
            ...(noticed !== undefined && { noticed }),
            aliases,
            links,
            markdown,
          });
          return text === opened().read(location.value.path)
            ? ok("")
            : commit(location.value, existing.title, text, `Update ${existing.title}`, note);
        }),
      ),
    seed: (page) =>
      whenReady(async () => {
        const written = await writePage({ ...page, body: page.markdown });
        return written.ok ? ok(written.value.change) : written;
      }),
    isBackedUp,
    pushedAt: () => {
      const at = settings.setting(pushedAtSetting);
      return at === "" ? undefined : at;
    },
    remote: async () => {
      await ready;
      return opened().remoteUrl();
    },
    attach: async (url) => {
      await ready;
      return serially(async () => {
        if (isClosed.get()) return fail("Memory is closing.");
        const set = await opened().setRemote(url);
        if (!set.ok) return set;
        hasRemote.set(true);
        stopPushing();
        const pushed = await pushOnce();
        await settle(pushed);
        return pushed;
      });
    },
    detach: async () => {
      await ready;
      return serially(async () => {
        stopPushing();
        const removed = await opened().removeRemote();
        hasRemote.set(await opened().hasRemote());
        return removed;
      });
    },
    indexConversation,
    sync,
    boostedNames: async () => {
      await sync();
      if (isClosed.get()) return [];
      const since = clock.now() - boostDays * dayMs;
      const written = new Set(
        store
          .recentChanges(boostMessages)
          .filter(({ note, at }) => note !== undefined && Date.parse(at) >= since)
          .map(({ address }) => address),
      );
      const lately = [inMindText(), ...store.yourMessages().slice(0, boostMessages)].join("\n");
      return toBoosted(
        toNames(shelvedPages()),
        (name) => written.has(name.address) || mentions(name.text).test(lately),
      );
    },
    versionOf: async (address) => {
      await ready;
      const location = toLocation(address);
      return location.ok ? currentVersion(location.value) : undefined;
    },
    revert: (address, version, note) =>
      whenReady(() =>
        serially(async () => {
          const location = toLocation(address);
          if (!location.ok) return location;
          const current = opened().read(location.value.path);
          const text = version === undefined ? undefined : await opened().readAt(version, location.value.path);
          if (version !== undefined && text === undefined) return fail(`${address} has no version ${version}.`);
          if (text === current) return ok(undefined);
          const title = parsePage(text ?? current ?? "", fallbackTitle(location.value)).title;
          const committed = await commit(
            location.value,
            title,
            text,
            `${text === undefined ? "Forget" : "Restore"} ${title}`,
            note,
          );
          if (!committed.ok) return committed;
          if (text === undefined) store.withdrawLearnt({ address: location.value.address });
          return ok(undefined);
        }),
      ),
    withThread: async (work) => {
      await ready;
      return serially(async () => {
        if (isClosed.get()) throw new Error("Memory is closing.");
        const before = await opened().head();
        const isCaughtUp = settings.setting(indexedSetting) === before;
        const value = await work(opened());
        const after = await opened().head();
        if (after !== before) {
          if (isCaughtUp) settings.setSetting(indexedSetting, after);
          schedulePush();
        }
        return value;
      });
    },
    indexText: async (address, title, text) => {
      if (isClosed.get()) return;
      if (text === undefined) {
        store.replaceChunks(address, []);
        return;
      }
      const chunks = toPageChunks(address, title, text, toTimestamp(clock.now()));
      const vectors = await embedder.passages(chunks.map((chunk) => chunk.text));
      if (isClosed.get()) return;
      store.replaceChunks(
        address,
        chunks.map((chunk, index) => ({ ...chunk, ...(vectors[index] && { vector: vectors[index] }) })),
      );
    },
    close: async () => {
      isClosed.set(true);
      pushTimer.get()?.();
      await ready;
      await serially(() => Promise.resolve());
    },
  };
};
