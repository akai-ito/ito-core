import { execFile } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import { createCell, createKeptMap } from "#cell.ts";
import { readFields, type PageFields } from "#memory/pages.ts";
import { fail, ok, type Result } from "#result.ts";

const run = promisify(execFile);

export type FileChange = { readonly file: string; readonly isDeleted: boolean };

// Extra environment for git's commands that reach the remote, such as the credentials to push with.
export type GitAccess = Readonly<Record<string, string>>;

export type FileCommit = {
  readonly commit: string;
  readonly at: string;
  readonly subject: string;
  readonly body: string;
  readonly isDeleted: boolean;
};

export type Thread = {
  readonly directory: string;
  readonly read: (file: string) => string | undefined;
  // A page's front matter and body, as `readFields` gives them.
  readonly page: (file: string) => PageFields | undefined;
  readonly write: (file: string, text: string | undefined, message: string) => Promise<Result<string, string>>;
  readonly writeFiles: (
    files: readonly { readonly file: string; readonly text: string | Uint8Array }[],
    message: string,
    removed?: readonly string[],
  ) => Promise<Result<string, string>>;
  readonly readAt: (commit: string, file: string) => Promise<string | undefined>;
  readonly history: (file: string, limit?: number) => Promise<readonly FileCommit[]>;
  readonly files: () => readonly string[];
  readonly head: () => Promise<string>;
  readonly changedFiles: (from: string, to: string) => Promise<readonly FileChange[]>;
  readonly pull: (access?: GitAccess) => Promise<Result<"pulled" | "current", string>>;
  readonly hasRemote: () => Promise<boolean>;
  readonly remoteUrl: () => Promise<string | undefined>;
  readonly setRemote: (url: string) => Promise<Result<undefined, string>>;
  readonly removeRemote: () => Promise<Result<undefined, string>>;
  readonly push: (access?: GitAccess) => Promise<Result<undefined, string>>;
};

export const divergedFailure = (directory: string): string =>
  "Memory has changed both here and on the remote since they last matched, so nothing was pulled. " +
  `Merge them by hand with git -C ${directory} pull.`;

const describe = (error: unknown): string => {
  const stderr = (error as { readonly stderr?: unknown }).stderr;
  return typeof stderr === "string" && stderr.trim() !== ""
    ? stderr.trim()
    : error instanceof Error
      ? error.message
      : String(error);
};

const objectName = /^[\da-f]{40}(?:[\da-f]{24})?$/u;

// The commit HEAD names, read from the repository's own files as `git rev-parse HEAD` would give it, without starting
// git: a branch's loose ref, or its line in packed-refs. Undefined for anything less plain (a .git file, a ref that
// points at another, a file caught mid-repack), and git is asked instead. Memory reads check HEAD on every call, and
// starting git for it cost tens of milliseconds each time.
export const readHead = (directory: string): string | undefined => {
  try {
    const gitDirectory = path.join(directory, ".git");
    const head = readFileSync(path.join(gitDirectory, "HEAD"), "utf8").trim();
    if (objectName.test(head)) return head;
    const reference = /^ref: (?<name>refs\/\S+)$/u.exec(head)?.groups?.name;
    if (reference === undefined) return undefined;
    const loose = path.join(gitDirectory, reference);
    const packed = path.join(gitDirectory, "packed-refs");
    const named = existsSync(loose)
      ? readFileSync(loose, "utf8").trim()
      : existsSync(packed)
        ? readFileSync(packed, "utf8")
            .split("\n")
            .map((line) => line.trim().split(" "))
            .find(([, name]) => name === reference)?.[0]
        : undefined;
    return named !== undefined && objectName.test(named) ? named : undefined;
  } catch {
    return undefined;
  }
};

type KeptFile = {
  readonly mtimeMs: number;
  readonly size: number;
  readonly head: string | undefined;
  readonly text: string;
  readonly fields?: PageFields;
};

// Far more pages than a Thread of years holds; past it the oldest read goes.
const mostKept = 5000;

// Files as last read from the Thread, each kept with its modification time and size and the HEAD it was read at, and
// a page's parsed front matter beside its text: People, the Library and Life read hundreds of pages per request, and
// reading and parsing them took ~6 ms of each. A file is read again when its time, size or HEAD differs, so an edit
// made outside Ito, by hand or by a git pull into the Thread, is seen; its front matter is parsed again only when
// the text differs. HEAD is read from its files at most once per synchronous run, so once per request.
const createFileCache = (directory: string) => {
  const kept = createKeptMap<string, KeptFile>(mostKept);
  const headNow = createCell<{ readonly head: string | undefined } | undefined>(undefined);

  const currentHead = (): string | undefined => {
    const known = headNow.get();
    if (known) return known.head;
    const head = readHead(directory);
    headNow.set({ head });
    queueMicrotask(() => {
      headNow.set(undefined);
    });
    return head;
  };

  const entry = (file: string): KeptFile | undefined => {
    const full = path.join(directory, file);
    const stat = statSync(full, { throwIfNoEntry: false });
    if (stat === undefined) {
      kept.forget(file);
      return undefined;
    }
    const head = currentHead();
    const known = kept.get(file);
    if (known?.mtimeMs === stat.mtimeMs && known.size === stat.size && known.head === head) return known;
    const text = readFileSync(full, "utf8");
    const fresh: KeptFile = {
      mtimeMs: stat.mtimeMs,
      size: stat.size,
      head,
      text,
      ...(known?.text === text && known.fields && { fields: known.fields }),
    };
    kept.set(file, fresh);
    return fresh;
  };

  return {
    text: (file: string): string | undefined => entry(file)?.text,
    fields: (file: string): PageFields | undefined => {
      const found = entry(file);
      if (!found) return undefined;
      if (found.fields) return found.fields;
      const fields = readFields(found.text);
      kept.set(file, { ...found, fields });
      return fields;
    },
    forget: (file: string): void => {
      kept.forget(file);
    },
  };
};

const listFiles = (directory: string, relative = ""): readonly string[] => {
  const entries = readdirSync(path.join(directory, relative), { withFileTypes: true }).filter(
    (entry) => !entry.name.startsWith("."),
  );
  const named = (name: string): string => (relative ? `${relative}/${name}` : name);
  return [
    ...entries.filter((entry) => entry.isFile() && entry.name.endsWith(".md")).map((entry) => named(entry.name)),
    ...entries.filter((entry) => entry.isDirectory()).flatMap((entry) => listFiles(directory, named(entry.name))),
  ];
};

export const openThread = async (directory: string): Promise<Thread> => {
  const git = async (...arguments_: readonly string[]): Promise<string> => {
    const { stdout } = await run("git", ["-C", directory, ...arguments_], { maxBuffer: 64 * 1024 * 1024 });
    return stdout;
  };
  const currentHead = async (): Promise<string> => {
    const known = readHead(directory);
    if (known !== undefined) return known;
    const head = await git("rev-parse", "HEAD");
    return head.trim();
  };
  // Never asks for a password: what's in `access`, or this machine's own git credentials.
  const remoteGit = async (access: GitAccess | undefined, ...arguments_: readonly string[]): Promise<string> => {
    const { stdout } = await run("git", ["-C", directory, ...arguments_], {
      maxBuffer: 64 * 1024 * 1024,
      env: { ...process.env, GIT_TERMINAL_PROMPT: "0", ...access },
    });
    return stdout;
  };
  const succeeds = async (...arguments_: readonly string[]): Promise<boolean> => {
    try {
      await git(...arguments_);
      return true;
    } catch {
      return false;
    }
  };
  // Only the commit that started the Thread, with nothing in it: a backup can simply become it.
  const isUntouched = async (): Promise<boolean> => {
    const [count, files] = await Promise.all([git("rev-list", "--count", "HEAD"), git("ls-tree", "-r", "HEAD")]);
    return count.trim() === "1" && files.trim() === "";
  };
  mkdirSync(directory, { recursive: true });
  if (!existsSync(path.join(directory, ".git"))) {
    await git("init", "--quiet", "--initial-branch=main");
    await git("config", "user.name", "Ari");
    await git("config", "user.email", "ari@ito.invalid");
    await git("commit", "--quiet", "--allow-empty", "--message", "Start the Thread");
  }

  const cache = createFileCache(directory);

  return {
    directory,
    read: cache.text,
    page: cache.fields,
    write: async (file, text, message) => {
      const full = path.join(directory, file);
      cache.forget(file);
      try {
        if (text === undefined) {
          rmSync(full, { force: true });
        } else {
          mkdirSync(path.dirname(full), { recursive: true });
          writeFileSync(full, text);
        }
        await git("add", "--all", "--", file);
        await git("commit", "--quiet", "--allow-empty", "--message", message);
        return ok(await currentHead());
      } catch (error) {
        return fail(describe(error));
      }
    },
    writeFiles: async (files, message, removed = []) => {
      try {
        for (const { file, text } of files) {
          cache.forget(file);
          mkdirSync(path.dirname(path.join(directory, file)), { recursive: true });
          writeFileSync(path.join(directory, file), text);
        }
        for (const file of removed) rmSync(path.join(directory, file), { force: true, recursive: true });
        await git("add", "--all", "--", ...files.map(({ file }) => file), ...removed);
        await git("commit", "--quiet", "--message", message);
        return ok(await currentHead());
      } catch (error) {
        return fail(describe(error));
      }
    },
    readAt: async (commit, file) => {
      try {
        return await git("show", `${commit}:${file}`);
      } catch {
        return;
      }
    },
    history: async (file, limit) => {
      const listed = await git(
        "log",
        "--format=%x1e%H%x1f%cI%x1f%s%x1f%b%x1f",
        "--name-status",
        "--no-renames",
        ...(limit === undefined ? [] : [`--max-count=${String(limit)}`]),
        "--",
        file,
      );
      return listed
        .split("\u{1E}")
        .filter((entry) => entry.trim() !== "")
        .map((entry) => {
          const [commit = "", at = "", subject = "", body = "", status = ""] = entry.split("\u{1F}", 5);
          const statuses = status
            .split("\n")
            .map((line) => line.trim())
            .filter(Boolean);
          const isDeleted = statuses.length > 0 && statuses.every((line) => line.startsWith("D"));
          return { commit, at, subject, body: body.trim(), isDeleted };
        });
    },
    files: () => listFiles(directory),
    head: currentHead,
    changedFiles: async (from, to) => {
      const listed = await git("diff", "--name-status", "--no-renames", from, to, "--", "*.md");
      return listed
        .split("\n")
        .filter((line) => line.trim() !== "")
        .map((line) => {
          const [status = "", file = ""] = line.split("\t", 2);
          return { file, isDeleted: status === "D" };
        });
    },
    pull: async (access) => {
      try {
        await remoteGit(access, "fetch", "--quiet", "origin");
        const isCurrent =
          !(await succeeds("rev-parse", "--verify", "--quiet", "refs/remotes/origin/main")) ||
          (await succeeds("merge-base", "--is-ancestor", "origin/main", "HEAD"));
        if (isCurrent) return ok("current");
        if (await succeeds("merge", "--ff-only", "--quiet", "origin/main")) return ok("pulled");
        if (!(await isUntouched())) return fail(divergedFailure(directory));
        await git("reset", "--quiet", "--hard", "origin/main");
        return ok("pulled");
      } catch (error) {
        return fail(describe(error));
      }
    },
    hasRemote: async () => {
      const remotes = await git("remote");
      return remotes.split("\n").includes("origin");
    },
    remoteUrl: async () => {
      try {
        const url = await git("remote", "get-url", "origin");
        return url.trim() || undefined;
      } catch {
        return;
      }
    },
    setRemote: async (url) => {
      try {
        const remotes = await git("remote");
        await (remotes.split("\n").includes("origin")
          ? git("remote", "set-url", "origin", url)
          : git("remote", "add", "origin", url));
        return ok(undefined);
      } catch (error) {
        return fail(describe(error));
      }
    },
    removeRemote: async () => {
      try {
        const remotes = await git("remote");
        if (remotes.split("\n").includes("origin")) await git("remote", "remove", "origin");
        return ok(undefined);
      } catch (error) {
        return fail(describe(error));
      }
    },
    push: async (access) => {
      try {
        await remoteGit(access, "push", "--quiet", "origin", "HEAD:main");
        return ok(undefined);
      } catch (error) {
        return fail(describe(error));
      }
    },
  };
};
