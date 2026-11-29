import { getEventListeners } from "node:events";
import { existsSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, afterEach, describe, expect, it, vi } from "vitest";
import { createAttachments } from "#attachments/attachments.ts";
import { createCell } from "#cell.ts";
import { createCapabilityApprovals } from "#capabilities/approvals.ts";
import { splitCommand } from "#capabilities/commands.ts";
import { awaitToken, type Fetch } from "#capabilities/connect.ts";
import { createDoors } from "#capabilities/doors.ts";
import { createHost, onSetting, valuesSetting, type Host } from "#capabilities/host.ts";
import type { Approval } from "#capabilities/manifest.ts";
import { systemClock } from "#clock.ts";
import { toMessageId, toTurnId } from "#conversation/ids.ts";
import type { AskFields } from "#engine/engine.ts";
import { randomIdentifiers } from "#identifiers.ts";
import { ok, type Result } from "#result.ts";
import { openDatabase } from "#store/database.ts";
import { createStore, type Settings } from "#store/store.ts";
import { contextThread } from "#tools/context.ts";
import { testCapability } from "./support/test-capabilities.ts";
import { createVirtualClock, type VirtualClock } from "./support/virtual-clock.ts";

// macOS links its temporary folder through /private, and a process sees its working folder resolved.
const temporary = realpathSync(os.tmpdir());
const home = mkdtempSync(path.join(temporary, "ito-capabilities-"));
const installed = [testCapability("echo")];
const hosts = createCell<readonly Host[]>([]);
const logged = createCell<readonly string[]>([]);

const createMemorySettings = (entries: readonly (readonly [string, string])[] = []): Settings => {
  const current = createCell<ReadonlyMap<string, string>>(new Map(entries));
  return {
    setting: (key) => current.get().get(key),
    setSetting: (key, value) => {
      current.set(new Map([...current.get(), [key, value]]));
    },
  };
};

const switchedOn = (values: Readonly<Record<string, unknown>>): readonly (readonly [string, string])[] => [
  [onSetting("echo"), "true"],
  [valuesSetting("echo"), JSON.stringify(values)],
];

const startHost = async (
  settings: Settings,
  clock: VirtualClock = createVirtualClock(0),
  fetcher: Fetch = () => Promise.reject(new Error("No provider here.")),
  approve?: (approval: Approval) => Promise<Result<boolean, string>>,
): Promise<{ readonly host: Host; readonly folder: string }> => {
  const folders = mkdtempSync(path.join(home, "folders-"));
  const host = createHost({
    installed,
    server: { version: "0.6.0", engine: "Codex test", workspace: path.join(home, "workspace") },
    settings,
    folders,
    clock,
    fetch: fetcher,
    info: (message) => {
      logged.update((current) => [...current, message]);
    },
    ...(approve && { approve }),
  });
  hosts.update((current) => [...current, host]);
  await host.ready;
  return { host, folder: path.join(folders, "echo") };
};

const isAlive = (pid: number): boolean => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

const pidIn = (folder: string): number => Number(readFileSync(path.join(folder, "pid"), "utf8"));

const isRunningAgain = async (host: Host): Promise<void> => {
  await vi.waitFor(async () => {
    await expect(host.call("echo", "say", { text: "back?" })).resolves.toMatchObject({ ok: true });
  });
};

afterEach(async () => {
  await Promise.all(hosts.get().map((host) => host.close()));
  hosts.set([]);
});

afterAll(() => {
  rmSync(home, { recursive: true, force: true });
});

describe("capability host", () => {
  it("starts nothing that's off, but still knows its manifest", async () => {
    const { host, folder } = await startHost(createMemorySettings());

    expect(host.list()).toMatchObject([{ id: "echo", state: "off", manifest: { title: "Echo" } }]);
    expect(existsSync(path.join(folder, "pid"))).toBe(false);
    expect(await host.call("echo", "say", { text: "hi" })).toEqual({
      ok: false,
      failure: "Echo is off. The person can switch it on in Ari's Settings › Capabilities.",
    });
  });

  it("waits for setup, then runs with only its own values, its folder and a small environment", async () => {
    const { host, folder } = await startHost(createMemorySettings([[onSetting("echo"), "true"]]));
    expect(host.find("echo")?.state).toBe("setup");

    const saved = await host.setUp("echo", { token: "secret-1", loud: true });
    const inspected = await host.call("echo", "inspect", {});

    expect(saved).toMatchObject({ ok: true, value: { state: "on" } });
    expect(inspected).toMatchObject({ ok: true, value: { data: { values: { token: "secret-1", loud: true } } } });
    const given = inspected.ok ? inspected.value.data : undefined;
    expect(given?.cwd).toBe(folder);
    expect(given?.environment).not.toContain("ITO_HOME");
    expect(given?.environment).not.toContain("VITEST");
    expect(await host.call("echo", "say", { text: "hi" })).toEqual({ ok: true, value: { text: "HI" } });
  });

  it("stops the process when switched off, and refuses calls at once", async () => {
    const { host, folder } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));
    const pid = pidIn(folder);

    const switched = await host.switchTo("echo", false);

    expect(switched).toMatchObject({ ok: true, value: { state: "off" } });
    expect(isAlive(pid)).toBe(false);
    await expect(host.call("echo", "say", { text: "hi" })).resolves.toMatchObject({ ok: false });
  });

  it("shows a rejected setup as needing you, until the setup changes", async () => {
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "wrong" })));

    expect(host.find("echo")).toMatchObject({ state: "needs_you", detail: "The token was rejected." });
    expect(await host.check("echo", { token: "wrong" })).toEqual({
      ok: true,
      value: { problem: "That token is wrong." },
    });
    expect(await host.check("echo", { token: "secret-2" })).toEqual({ ok: true, value: {} });

    expect(await host.setUp("echo", { token: "secret-2" })).toMatchObject({ ok: true, value: { state: "on" } });
  });

  it("rejects setup values its fields don't allow", async () => {
    const { host } = await startHost(createMemorySettings());

    expect(await host.setUp("echo", { colour: "red" })).toEqual({
      ok: false,
      failure: { code: "invalid_values", detail: "Echo has no setup field called colour." },
    });
    expect(await host.setUp("echo", { loud: "yes" })).toEqual({
      ok: false,
      failure: { code: "invalid_values", detail: "loud takes true or false." },
    });
  });

  it("shows what a running capability says about itself", async () => {
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));

    await host.call("echo", "complain", {});

    expect(host.find("echo")).toMatchObject({ state: "needs_you", detail: "The token stopped working." });
  });

  it("lets a capability ask the person through Ito, and gives it their answer", async () => {
    const asked = createCell<readonly Approval[]>([]);
    const { host } = await startHost(
      createMemorySettings(switchedOn({ token: "secret-1" })),
      undefined,
      undefined,
      (approval) => {
        asked.update((current) => [...current, approval]);
        return Promise.resolve(ok(true));
      },
    );

    const answered = await host.call("echo", "ask", { pictures: ["/home/you/.ito/workspace/uploads/shelves.png"] });

    expect(answered).toMatchObject({ ok: true, value: { text: "They said yes." } });
    expect(asked.get()).toEqual([
      {
        question: "Echo it?",
        preview: "It'll say hi.",
        options: [{ label: "Echo", acts: true }, { label: "Don't" }],
        pictures: ["/home/you/.ito/workspace/uploads/shelves.png"],
      },
    ]);
  });

  it("asks the person where the call came from, such as a side thread's conversation (#213)", async () => {
    const asked = createCell<readonly (string | undefined)[]>([]);
    const { host } = await startHost(
      createMemorySettings(switchedOn({ token: "secret-1" })),
      undefined,
      undefined,
      () => {
        asked.update((current) => [...current, contextThread()]);
        return Promise.resolve(ok(true));
      },
    );

    const inThread = await host.call("echo", "ask", {}, { turn: "t_side", thread: "th_side" });
    const inChat = await host.call("echo", "ask", {}, { turn: "t_main" });

    expect([inThread, inChat]).toMatchObject([{ ok: true }, { ok: true }]);
    expect(asked.get()).toEqual(["th_side", undefined]);
  });

  it("lets the part of Ito that follows a capability hear it, answer it and control it, apart from the agent", async () => {
    const heard = createCell<readonly (readonly [string, unknown])[]>([]);
    const stopped = createCell(0);
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));
    host.attach("echo", {
      onPublish: (topic, data) => {
        heard.update((current) => [...current, [topic, data]]);
      },
      onRequest: (name, data) => Promise.resolve(ok({ name, data })),
      onStopped: () => {
        stopped.update((count) => count + 1);
      },
    });

    const placed = await host.call("echo", "place", {}, { turn: "turn-1", thread: "thread-1", run: "run-1" });
    const shouted = await host.control("echo", "shout", { text: "hi" });
    const unknown = await host.control("echo", "whisper", {});
    await host.switchTo("echo", false);

    expect(placed).toMatchObject({
      ok: true,
      value: {
        data: {
          turn: "turn-1",
          thread: "thread-1",
          run: "run-1",
          noted: { name: "note", data: { thread: "thread-1" } },
        },
      },
    });
    expect(shouted).toEqual({ ok: true, value: { shouted: "HI" } });
    expect(unknown).toEqual({ ok: false, failure: "Echo has no control whisper." });
    expect(heard.get()).toEqual([
      ["called", { turn: "turn-1", thread: "thread-1", run: "run-1" }],
      ["shouted", { text: "HI" }],
    ]);
    expect(stopped.get()).toBe(1);
    expect(host.find("echo")?.manifest?.operations.map(({ name }) => name)).not.toContain("shout");
    expect(await host.control("echo", "shout", { text: "hi" })).toEqual({
      ok: false,
      failure: "Echo is off. The person can switch it on in Ari's Settings › Capabilities.",
    });
  });

  it("says why a capability couldn't start and how to fix it, such as a package the server never installed", async () => {
    const host = createHost({
      installed: [{ id: "unpacked", entry: path.join(import.meta.dirname, "support", "capabilities", "unpacked.ts") }],
      server: { version: "0.6.0", engine: "Codex test", workspace: path.join(home, "workspace") },
      settings: createMemorySettings([[onSetting("unpacked"), "true"]]),
      folders: mkdtempSync(path.join(home, "folders-")),
      clock: createVirtualClock(0),
      info: (message) => {
        logged.update((current) => [...current, message]);
      },
    });
    hosts.update((current) => [...current, host]);
    await host.ready;

    expect(host.find("unpacked")).toMatchObject({
      state: "needs_you",
      detail:
        "unpacked couldn't start: the ito-test-missing-package package isn't installed on the server. To fix it, " +
        "run npm ci --omit=dev in the ito-core folder, then switch unpacked off and on.",
    });
  });

  it("restarts a crashed capability with backoff, and gives up after five crashes in ten minutes", async () => {
    const clock = createVirtualClock(0);
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })), clock);
    const delays = createCell<readonly number[]>([]);

    const crashAndWait = async (): Promise<void> => {
      await host.call("echo", "crash", {});
      await vi.waitFor(async () => {
        await expect(host.call("echo", "say", { text: "?" })).resolves.toEqual({
          ok: false,
          failure: "Echo is restarting. Try again in a moment.",
        });
      });
    };

    await [1, 2, 3, 4].reduce(async (previous) => {
      await previous;
      await crashAndWait();
      const before = clock.now();
      clock.runNext(Infinity);
      delays.update((current) => [...current, clock.now() - before]);
      await isRunningAgain(host);
    }, Promise.resolve());
    await host.call("echo", "crash", {});
    await vi.waitFor(() => {
      expect(host.find("echo")?.state).toBe("needs_you");
    });

    expect(delays.get()).toEqual([1000, 2000, 4000, 8000]);
    expect(host.find("echo")?.detail).toBe("echo was killed by SIGKILL.");
    expect(logged.get()).toContain("A capability stopped unexpectedly");
    expect(await host.switchTo("echo", true)).toMatchObject({ ok: true, value: { state: "on" } });
  });

  it("cancels a call it gives up on", async () => {
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));
    const controller = new AbortController();

    const waiting = host.call("echo", "wait", {}, { signal: controller.signal });
    controller.abort();

    expect(await waiting).toEqual({ ok: false, failure: "Cancelled." });
  });

  it("offers the operations of capabilities that are on and set up", async () => {
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));
    const changes = createCell(0);
    host.subscribe(() => {
      changes.update((count) => count + 1);
    });

    expect(host.offered().map(({ id }) => id)).toEqual(["echo"]);
    await host.switchTo("echo", false);

    expect(host.offered()).toEqual([]);
    expect(changes.get()).toBe(1);
  });
});

describe("the agent's doors to a capability", () => {
  it.each([
    ["ito echo say --text hi", ["ito", "echo", "say", "--text", "hi"]],
    [`ito echo say --text "hi there" --loud`, ["ito", "echo", "say", "--text", "hi there", "--loud"]],
    [`ito echo say --text='it'"'"'s'`, ["ito", "echo", "say", "--text=it's"]],
    ["ito echo say --text hi | head -1", undefined],
    ["ito echo say --text $(whoami)", undefined],
  ])("reads %s as words, unless the shell would do more", (command, words) => {
    expect(splitCommand(command)).toEqual(words);
  });

  it("runs a command from its words, and explains it on --help or a mistake", async () => {
    const { host } = await startHost(createMemorySettings(switchedOn({ token: "secret-1" })));
    const doors = createDoors({ host, currentTurn: () => "t_test", command: "ito" });

    expect(await doors.command("echo", ["say", "--text", "hi"])).toEqual({ ok: true, value: "hi" });
    expect(await doors.command("echo", ["say", "--help"])).toEqual({
      ok: true,
      value: "ito echo say: Says the text back.\n  --text <string> (required)",
    });
    expect(await doors.command("echo", ["say", "--txet", "hi"])).toEqual({
      ok: false,
      failure: "There's no --txet here.\n\nito echo say: Says the text back.\n  --text <string> (required)",
    });
    expect(doors.tools().map(({ name }) => name)).toEqual(["echo_say"]);
  });

  it("connects through the provider's device flow, polling as told, and saves the token it hands over", async () => {
    const clock = createVirtualClock(0);
    const polls = createCell<readonly number[]>([]);
    const answers = [{ error: "authorization_pending" }, { error: "slow_down", interval: 10 }, { access_token: "t-1" }];
    const provider: Fetch = (url, init) => {
      const fields = new URLSearchParams(typeof init.body === "string" ? init.body : "");
      if (url === "https://echo.example/device" && fields.get("client_id") === "echo-app") {
        return Promise.resolve(
          Response.json({ device_code: "d-1", user_code: "ABCD-EFGH", verification_uri: "https://echo.example/go" }),
        );
      }
      const answer = answers[polls.get().length] ?? { error: "expired_token" };
      polls.update((current) => [...current, clock.now()]);
      return Promise.resolve(Response.json(fields.get("device_code") === "d-1" ? answer : { error: "bad" }));
    };
    const { host } = await startHost(createMemorySettings([[onSetting("echo"), "true"]]), clock, provider);

    const connected = await host.connect("echo");
    await vi.waitFor(() => {
      clock.runNext(Number.MAX_SAFE_INTEGER);
      expect(host.find("echo")?.state).toBe("on");
    });

    expect(connected).toEqual({
      ok: true,
      value: { code: "ABCD-EFGH", url: "https://echo.example/go", expiresAt: 900_000 },
    });
    expect(polls.get()).toEqual([5000, 10_000, 20_000]);
    expect(host.find("echo")?.values).toEqual({ token: "t-1" });
  });

  it("leaves nothing listening on a long wait for the code to be approved", async () => {
    const clock = createVirtualClock(0);
    const polls = createCell(0);
    const provider: Fetch = () => {
      const count = polls.update((current) => current + 1);
      return Promise.resolve(Response.json(count < 15 ? { error: "authorization_pending" } : { access_token: "t-1" }));
    };
    const controller = new AbortController();
    const connect = {
      kind: "oauth_device",
      title: "Connect",
      deviceUrl: "https://echo.example/device",
      tokenUrl: "https://echo.example/token",
      clientId: "echo-app",
    } as const;
    const device = {
      code: "ABCD",
      url: "https://echo.example/go",
      expiresAt: 900_000,
      deviceCode: "d-1",
      intervalMs: 5000,
    };

    const waiting = awaitToken(connect, device, provider, clock, controller.signal);
    await vi.waitFor(() => {
      clock.runNext(Number.MAX_SAFE_INTEGER);
      expect(polls.get()).toBe(15);
    });

    expect(await waiting).toEqual({ ok: true, value: "t-1" });
    expect(getEventListeners(controller.signal, "abort")).toHaveLength(0);
  });

  it("starts over with a new code, and saves nothing when you decline", async () => {
    const clock = createVirtualClock(0);
    const codes = createCell(0);
    const provider: Fetch = (url) => {
      if (url !== "https://echo.example/device") return Promise.resolve(Response.json({ error: "access_denied" }));
      const count = String(codes.update((current) => current + 1));
      const code = {
        device_code: `d-${count}`,
        user_code: `CODE-${count}`,
        verification_uri: "https://echo.example/go",
      };
      return Promise.resolve(Response.json(code));
    };
    const { host } = await startHost(createMemorySettings([[onSetting("echo"), "true"]]), clock, provider);

    const first = await host.connect("echo");
    const second = await host.connect("echo");
    await vi.waitFor(() => {
      clock.runNext(Number.MAX_SAFE_INTEGER);
      expect(logged.get().filter((message) => message === "Connecting a capability didn't finish")).toHaveLength(2);
    });

    expect([first, second]).toMatchObject([{ value: { code: "CODE-1" } }, { value: { code: "CODE-2" } }]);
    expect(host.find("echo")?.values).toEqual({});
    expect(await host.connect("nothing")).toMatchObject({ ok: false, failure: { code: "not_found" } });
  });
});

describe("a capability asking first", () => {
  it("shows the pictures it would send, and only ones the person sent", async () => {
    const directory = mkdtempSync(path.join(home, "asking-"));
    const store = createStore(openDatabase(path.join(directory, "ito.db")), systemClock, randomIdentifiers);
    const shot = Buffer.from("a screenshot of the Library");
    createAttachments(store, path.join(directory, "attachments")).save("f_shot", "shelves.png", "image/png", shot);
    store.acceptMessage(toMessageId("m_look"), "The shelves look clipped", ["f_shot"]);
    store.startTurn(toTurnId("t_look"), [toMessageId("m_look")]);
    writeFileSync(path.join(directory, "shelves.png"), shot);
    writeFileSync(path.join(directory, "elsewhere.png"), "a picture they never sent");
    const asked = createCell<readonly AskFields[]>([]);
    const approve = createCapabilityApprovals({
      store,
      approve: (fields) => {
        asked.update((current) => [...current, fields]);
        return Promise.resolve(true);
      },
    });
    const approval = {
      question: "File this on GitHub?",
      preview: "Shelves",
      options: [{ label: "File it", acts: true as const }],
    };

    const sent = await approve({ ...approval, pictures: [path.join(directory, "shelves.png")] });
    const stranger = await approve({ ...approval, pictures: [path.join(directory, "elsewhere.png")] });

    expect(sent).toEqual({ ok: true, value: true });
    expect(asked.get()).toEqual([
      {
        kind: "approval",
        question: "File this on GitHub?",
        options: [{ label: "File it", acts: true }],
        allows_text: true,
        preview: "Shelves",
        attachments: ["f_shot"],
      },
    ]);
    expect(stranger).toEqual({
      ok: false,
      failure: "Only pictures the person sent can go out, and elsewhere.png isn't one.",
    });
  });
});
