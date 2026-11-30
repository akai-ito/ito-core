import { randomUUID } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { createCell } from "#cell.ts";
import { toMessageId, toThreadId, toTurnId, type TurnId } from "#conversation/ids.ts";
import { createCodexEngine, threadSetting, threadSettingFor } from "#engine/codex/codex-engine.ts";
import { choiceSetting } from "#engine/engine.ts";
import { accessSetting } from "#store/store.ts";
import type { Engine, EngineEvent, Input } from "#engine/engine.ts";
import { createAskTool } from "#asks/tool.ts";
import { ok } from "#result.ts";
import type { AskFields } from "#engine/engine.ts";
import type { Settings } from "#store/store.ts";
import { fixtureDirectory } from "#protocol/tools/transcript-files.ts";
import type { Tool } from "#tools/mcp.ts";
import { startMockModel, usageResetsAt, type MockModel } from "./support/mock-model.ts";
import { startToolServer, type RunningToolServer } from "./support/tool-server.ts";

const home = mkdtempSync(path.join(os.tmpdir(), "ito-codex-"));
const codexHome = path.join(home, "codex");
const workspace = path.join(home, "workspace");
const hasManagedConfig = existsSync("/etc/codex/managed_config.toml");
const instructions = "You are Ari, in a test.";

const createMemorySettings = (): Settings => {
  const values = createCell<ReadonlyMap<string, string>>(new Map());
  return {
    setting: (key) => values.get().get(key),
    setSetting: (key, value) => {
      values.set(new Map([...values.get(), [key, value]]));
    },
  };
};

const settings = createMemorySettings();
const logged = createCell<readonly string[]>([]);
const progressCount = createCell(0);

const collectLog = (message: string, error: unknown): void => {
  logged.set([...logged.get(), `${message}: ${String(error)}`]);
};
const noted = createCell<readonly (readonly [string, Readonly<Record<string, unknown>>])[]>([]);
const collectInfo = (message: string, details: Readonly<Record<string, unknown>>): void => {
  noted.set([...noted.get(), [message, details]]);
};
const turnCount = createCell(0);
const model = createCell<MockModel | undefined>(undefined);
const engine = createCell<Engine | undefined>(undefined);
const reported = createCell<readonly unknown[]>([]);
const asked = createCell<readonly AskFields[]>([]);
const toolServer = createCell<RunningToolServer | undefined>(undefined);

const writeCodexConfig = (baseUrl: string): void => {
  mkdirSync(codexHome, { recursive: true });
  writeFileSync(
    path.join(codexHome, "config.toml"),
    [
      'model_provider = "mock"',
      `openai_base_url = "${baseUrl}"`,
      "",
      "[model_providers.mock]",
      'name = "Mock"',
      `base_url = "${baseUrl}"`,
      'wire_api = "responses"',
      "request_max_retries = 0",
      "stream_max_retries = 0",
      "",
    ].join("\n"),
  );
};

const openEngine = (
  baseUrl: string,
  given = instructions,
  context?: () => string,
  streamRetries = 0,
  now?: () => string,
): Engine =>
  createCodexEngine({
    codexHome,
    workspace,
    instructions: () => given,
    ...(context && { context }),
    ...(now && { now }),
    settings,
    log: collectLog,
    info: collectInfo,
    tools: () => toolServer.get()?.server,
    modelProvider: "mock",
    config: {
      model_providers: {
        mock: {
          name: "Mock",
          base_url: baseUrl,
          wire_api: "responses",
          request_max_retries: 0,
          stream_max_retries: streamRetries,
        },
      },
    },
  });

// The moment a turn starts in, ten minutes apart.
const nowAt = (count: number): string => `<now>\nIt's Tuesday 24 November at 09:${String(count)}0.\n</now>`;

const currentEngine = (): Engine => {
  const current = engine.get();
  if (!current) throw new Error("No engine is running.");
  return current;
};

const currentModel = (): MockModel => {
  const current = model.get();
  if (!current) throw new Error("No mock model is running.");
  return current;
};

const currentTurn = (): TurnId => toTurnId(`t_test_${String(turnCount.get())}`);

const toInput = (text: string): Input => ({ messageId: toMessageId(randomUUID()), text });

const runTurn = async (
  text: string,
  onEvent?: (event: EngineEvent) => Promise<void> | void,
): Promise<readonly EngineEvent[]> => {
  turnCount.update((count) => count + 1);
  const seen = createCell<readonly EngineEvent[]>([]);
  const events = currentEngine().start(currentTurn(), [toInput(text)]);
  for await (const event of events) {
    if (event.type === "progress") {
      progressCount.update((count) => count + 1);
      continue;
    }
    seen.set([...seen.get(), event]);
    await onEvent?.(event);
  }
  return seen.get();
};

// The sandbox Codex last told the model it's in.
const sandboxIn = (texts: readonly string[]): string | undefined =>
  texts.flatMap((text) => /`sandbox_mode` is `(?<mode>[a-z-]+)`/u.exec(text)?.groups?.mode ?? []).at(-1);

const textOf = (events: readonly EngineEvent[]): string =>
  events.map((event) => (event.type === "text" ? event.text : "")).join("");

const typesOf = (events: readonly EngineEvent[]): readonly string[] =>
  events.map((event) => event.type).filter((type, index, types) => type !== types[index - 1]);

const sendAttachments = async (attachments: Input["attachments"]): Promise<EngineEvent | undefined> => {
  turnCount.update((count) => count + 1);
  const input: Input = { messageId: toMessageId(randomUUID()), text: "[[reply]] Read these", attachments };
  const seen = createCell<EngineEvent | undefined>(undefined);
  for await (const event of currentEngine().start(currentTurn(), [input])) seen.set(event);
  return seen.get();
};

describe("the Codex engine against the pinned codex app-server", () => {
  beforeAll(async () => {
    const issue = "https://github.com/akai-ito/ito-core/issues/1";
    const reportTool: Tool = {
      name: "report_gap",
      title: "Report a gap to Ito",
      description: "Report a gap.",
      inputSchema: { type: "object", properties: { capability: { type: "string" } } },
      call: (input) => {
        reported.update((current) => [...current, input]);
        return Promise.resolve({ text: `Reported as a new issue: ${issue}`, structured: { url: issue } });
      },
    };
    const askTool = createAskTool({
      ask: (fields) => {
        asked.set([...asked.get(), fields]);
        return ok({
          id: `a_test_${String(asked.get().length)}`,
          turn: currentTurn(),
          ...fields,
          at: new Date().toISOString(),
          position: 1,
        });
      },
    });
    toolServer.set(await startToolServer([reportTool, askTool]));
    const started = await startMockModel();
    model.set(started);
    writeCodexConfig(started.baseUrl);
    engine.set(openEngine(started.baseUrl));
  });

  afterAll(async () => {
    await engine.get()?.close();
    await model.get()?.close();
    await toolServer.get()?.close();
    rmSync(home, { recursive: true, force: true });
  });

  it("streams thinking, a note and a reply, then ends the turn", async () => {
    const events = await runTurn("[[reply]] Plan my Saturday");
    expect(typesOf(events)).toEqual([
      "step.started",
      "step.updated",
      "step.ended",
      "text.started",
      "text",
      "text.ended",
      "text.started",
      "text",
      "text.ended",
      "ended",
    ]);
    expect(events[0]).toMatchObject({ type: "step.started", kind: "thinking" });
    expect(events.findLast((event) => event.type === "step.updated")).toMatchObject({
      facts: { heading: "Planning the answer", summary: "**Planning the answer** Thinking it through. " },
    });
    expect(events.find((event) => event.type === "step.ended")).toMatchObject({ outcome: "completed" });
    expect(events.filter((event) => event.type === "text.started")).toEqual([
      { type: "text.started", kind: "note" },
      { type: "text.started", kind: "reply" },
    ]);
    expect(textOf(events)).toBe("Let me think about that.Here is the answer.");
    expect(progressCount.get()).toBeGreaterThan(0);
    expect(settings.setting(threadSetting)).toBeDefined();
    expect(currentModel().developerTexts()).toContain(instructions);
    expect(
      currentModel()
        .developerTexts()
        .filter((text) => text.includes("<multi_agent_role>") || text.includes("<skills_instructions>")),
    ).toEqual([]);
    expect(noted.get().map(([message]) => message)).toEqual(["Codex started a session for the conversation"]);
    expect(typeof noted.get()[0]?.[1].model).toBe("string");
  });

  it("takes a steer mid-message and reads it", async () => {
    const steer = toInput("STEER: keep it short");
    const outcome = createCell<string | undefined>(undefined);
    const events = await runTurn("[[slow]] Plan my Sunday", async (event) => {
      if (event.type !== "text" || outcome.get() !== undefined) return;
      outcome.set("pending");
      outcome.set(await currentEngine().steer(currentTurn(), steer));
    });
    expect(outcome.get()).toBe("taken");
    const read = events.findIndex((event) => event.type === "input.read");
    expect(events[read]).toEqual({ type: "input.read", messageId: steer.messageId });
    expect(events[read - 1]).toEqual({ type: "text.ended" });
    expect(textOf(events.slice(read))).toBe("Got it, wrapping up.");
    expect(events.at(-1)).toEqual({ type: "ended" });
  });

  it("stops when interrupted", async () => {
    const isInterrupted = createCell(false);
    const events = await runTurn("[[slow]] Write something long", async (event) => {
      if (event.type !== "text" || isInterrupted.get()) return;
      isInterrupted.set(true);
      await currentEngine().interrupt(currentTurn());
    });
    expect(events.at(-1)).toEqual({ type: "stopped" });
  });

  it("stops a turn interrupted before Codex has started it", async () => {
    turnCount.update((count) => count + 1);
    const events = currentEngine().start(currentTurn(), [toInput("[[slow]] Never mind")]);
    await currentEngine().interrupt(currentTurn());
    const seen = createCell<readonly EngineEvent[]>([]);
    for await (const event of events) seen.set([...seen.get(), event]);
    expect(seen.get().at(-1)).toEqual({ type: "stopped" });
  });

  it("reports a web search with its query", async () => {
    const events = await runTurn("[[search]] Find breakfast");
    expect(events).toContainEqual(expect.objectContaining({ type: "step.started", kind: "web_search" }));
    expect(events).toContainEqual(
      expect.objectContaining({ type: "step.ended", outcome: "completed", facts: { query: "breakfast by the river" } }),
    );
    expect(events.at(-1)).toEqual({ type: "ended" });
  });

  it("calls a tool on Ito's tool server, as a tool step with the link it returned", async () => {
    const events = await runTurn("[[report]] What time does the Battersea parkrun start?");
    const reportStarted = events.find((event) => event.type === "step.started" && event.kind === "tool");
    expect(reportStarted).toMatchObject({ facts: { capability: "ito", operation: "report_gap" } });
    const reportEnded = events.find(
      (event) =>
        event.type === "step.ended" && reportStarted?.type === "step.started" && event.key === reportStarted.key,
    );
    const issue = `https://github.com/akai-ito/ito-core/issues/1`;
    expect(reportEnded).toMatchObject({ outcome: "completed", facts: { url: issue } });
    expect(textOf(events)).toBe("Most parkruns start at 9:00, and I've reported that.");
    expect(reported.get()).toMatchObject([{ capability: "web search" }]);
  });

  it("ends the turn when the agent asks through Ito's ask tool", async () => {
    const events = await runTurn("[[ask]] Book a table at Juno for Saturday.", async (event) => {
      if (event.type === "asked") await currentEngine().interrupt(currentTurn());
    });
    expect(asked.get()).toEqual([
      {
        kind: "question",
        question: "Which Juno did you mean?",
        options: [{ label: "Clapham" }, { label: "Soho" }],
        allows_text: true,
      },
    ]);
    expect(events.filter((event) => event.type === "step.started")).toEqual([]);
    expect(events.map((event) => event.type).filter((type) => type === "asked" || type === "stopped")).toEqual([
      "asked",
      "stopped",
    ]);
    expect(textOf(events)).not.toContain("never be read");
  });

  it("puts attachments in the workspace and shows the model the images", async () => {
    turnCount.update((count) => count + 1);
    const input: Input = {
      messageId: toMessageId(randomUUID()),
      text: "[[reply]] What's this?",
      attachments: [
        { kind: "image", name: "riverside.jpg", source: path.join(fixtureDirectory, "riverside.jpg") },
        { kind: "file", name: "running-log.csv", source: path.join(fixtureDirectory, "running-log.csv") },
      ],
    };
    const seen = createCell<readonly EngineEvent[]>([]);
    for await (const event of currentEngine().start(currentTurn(), [input])) seen.set([...seen.get(), event]);
    expect(seen.get().at(-1)).toEqual({ type: "ended" });
    expect(existsSync(path.join(workspace, "uploads", "riverside.jpg"))).toBe(true);
    expect(existsSync(path.join(workspace, "uploads", "running-log.csv"))).toBe(true);
    expect(currentModel().images()).toBe(1);
    expect(currentModel().userTexts().at(-1)).toContain(
      "(Attached, and saved in your workspace: uploads/riverside.jpg, uploads/running-log.csv)",
    );
    turnCount.update((count) => count + 1);
    const again = currentEngine().start(currentTurn(), [{ ...input, messageId: toMessageId(randomUUID()) }]);
    for await (const event of again) seen.set([...seen.get(), event]);
    expect(currentModel().userTexts().at(-1)).toContain("uploads/riverside.jpg, uploads/running-log.csv");
  });

  it("keeps a recording out of the workspace, saying it came", async () => {
    const recording = {
      kind: "audio" as const,
      name: "debrief.m4a",
      source: path.join(fixtureDirectory, "running-log.csv"),
    };
    expect(await sendAttachments([recording])).toEqual({ type: "ended" });
    expect(existsSync(path.join(workspace, "uploads", "debrief.m4a"))).toBe(false);
    expect(currentModel().userTexts().at(-1)).toContain(
      "(Recordings attached, kept on Ito rather than in your workspace: debrief.m4a. Ito transcribes each one: read " +
        "what was said with read_recording, which lists them when given no attachment.)",
    );
  });

  it("fits a long name, steps around a planted link, and says when it can't save an attachment", async () => {
    const uploads = path.join(workspace, "uploads");
    const log = path.join(fixtureDirectory, "running-log.csv");
    const photo = path.join(fixtureDirectory, "riverside.jpg");
    symlinkSync(path.join(home, "outside.csv"), path.join(uploads, "planted.csv"));
    expect(
      await sendAttachments([
        { kind: "file", name: `${"報告書".repeat(30)}.csv`, source: log },
        { kind: "file", name: "planted.csv", source: log },
      ]),
    ).toEqual({ type: "ended" });
    expect(existsSync(path.join(home, "outside.csv"))).toBe(false);
    const saved = readdirSync(uploads);
    expect(saved).toContain("planted-2.csv");
    const fitted = saved.find((name) => name.startsWith("報告書")) ?? "";
    expect(Buffer.byteLength(fitted)).toBeLessThanOrEqual(200);
    expect(fitted.endsWith(".csv")).toBe(true);
    expect("報告書".repeat(30).startsWith(fitted.slice(0, -".csv".length))).toBe(true);

    rmSync(uploads, { recursive: true });
    writeFileSync(uploads, "not a folder");
    const imagesBefore = currentModel().images();
    expect(await sendAttachments([{ kind: "image", name: "riverside.jpg", source: photo }])).toEqual({ type: "ended" });
    expect(currentModel().userTexts().at(-1)).toContain(
      "(Attached, but it couldn't be saved in your workspace: riverside.jpg)",
    );
    expect(currentModel().images()).toBe(imagesBefore + 1);
    expect(logged.get().at(-1)).toMatch(/^Couldn't save riverside\.jpg in the workspace/u);
    logged.set([]);
    rmSync(uploads);
  });

  it("maps a usage limit to usage_limit", async () => {
    const events = await runTurn("[[usage]] Again");
    expect(events.at(-1)).toMatchObject({ type: "failed", code: "usage_limit" });
  });

  it("fails background work at a usage limit with usage_limit, and says when the limit resets", async () => {
    const done = await currentEngine().work("[[usage]] Look at the wake-up", "run-limited");
    expect(done).toMatchObject({ ok: false, failure: { code: "usage_limit" } });
    expect(currentEngine().usageResetsAt()).toBe(usageResetsAt * 1000);
  });

  it("shows signs of life while it works in the background, and stops when interrupted", async () => {
    const controller = new AbortController();
    const signs = createCell(0);
    const done = await currentEngine().work("[[slow]] Read the long thread", "run-slow", {
      onActivity: () => {
        if (signs.update((count) => count + 1) === 3) controller.abort();
      },
      signal: controller.signal,
    });
    expect(signs.get()).toBeGreaterThanOrEqual(3);
    expect(done).toMatchObject({ ok: false, failure: { code: "engine_failed" } });
  });

  it("says it's reconnecting when the model's stream drops, then goes on", async () => {
    await currentEngine().close();
    engine.set(openEngine(currentModel().baseUrl, instructions, undefined, 1));
    const events = await runTurn("[[drop]] Plan my Sunday");
    await currentEngine().close();
    engine.set(openEngine(currentModel().baseUrl));
    const reconnecting = events.findIndex((event) => event.type === "reconnecting");
    expect(events[reconnecting]).toEqual({ type: "reconnecting", detail: "Reconnecting... 1/1" });
    // The half reply is over without ending: the reply is written again from the start.
    expect(events.slice(0, reconnecting)).toEqual([
      { type: "text.started", kind: "reply" },
      { type: "text", text: "Half" },
    ]);
    expect(events.slice(reconnecting).filter((event) => event.type === "text.started")).toHaveLength(2);
    expect(events.at(-1)).toEqual({ type: "ended" });
  });

  it("maps a rejected sign-in to engine_signed_out", async () => {
    const events = await runTurn("[[signedout]] Are you there?");
    expect(events.at(-1)).toMatchObject({ type: "failed", code: "engine_signed_out" });
  });

  it("maps a model failure to model_unavailable", async () => {
    const events = await runTurn("[[failure]] Once more");
    expect(events.at(-1)).toMatchObject({ type: "failed", code: "model_unavailable" });
  });

  it.skipIf(hasManagedConfig)(
    "fails a turn as signed out before calling the model when no one is signed in",
    async () => {
      const signedOutHome = path.join(home, "signed-out");
      const signedOutEngine = createCodexEngine({
        codexHome: signedOutHome,
        workspace,
        instructions: () => instructions,
        settings: createMemorySettings(),
        log: collectLog,
        info: collectInfo,
      });
      const events = signedOutEngine.start(toTurnId("t_signed_out"), [toInput("Hello?")]);
      const seen = createCell<readonly EngineEvent[]>([]);
      for await (const event of events) seen.set([...seen.get(), event]);
      await signedOutEngine.close();
      expect(seen.get()).toEqual([
        { type: "failed", code: "engine_signed_out", detail: "Codex has no account signed in." },
      ]);
    },
  );

  it("resumes the same thread after a restart", async () => {
    const thread = settings.setting(threadSetting);
    await currentEngine().restart();
    const events = await runTurn("[[reply]] Still there?");
    expect(events.at(-1)).toEqual({ type: "ended" });
    expect(settings.setting(threadSetting)).toBe(thread);
    const [message, details] = noted.get().at(-1) ?? [];
    expect(message).toBe("Codex resumed the conversation's session");
    expect(typeof details?.model).toBe("string");
    expect(logged.get()).toEqual([]);
  });

  it("resumes the same thread with new instructions", async () => {
    const thread = settings.setting(threadSetting);
    const changed = "You are Ari, with new instructions.";
    await currentEngine().close();
    engine.set(openEngine(currentModel().baseUrl, changed));
    const events = await runTurn("[[reply]] Anything new?");
    expect(events.at(-1)).toEqual({ type: "ended" });
    expect(settings.setting(threadSetting)).toBe(thread);
    expect(currentModel().developerTexts()).toContain(
      `<model_instructions>\nThe following instructions replace the previous base instructions:\n\n${changed}\n</model_instructions>`,
    );
    expect(logged.get()).toEqual([]);
  });

  it("puts what's in Ari's mind before a turn, and again only once it changes, with the time in every turn", async () => {
    const first = "<in_mind>\nNow: training for Valencia (as of 22 Oct).\n</in_mind>";
    const second = "<in_mind>\nNow: tapering for Valencia (as of 1 Nov).\n</in_mind>";
    const inMind = createCell(first);
    const minute = createCell(0);
    await currentEngine().close();
    engine.set(
      openEngine(
        currentModel().baseUrl,
        instructions,
        () => inMind.get(),
        0,
        () => nowAt(minute.get()),
      ),
    );
    const countOf = (text: string): number =>
      currentModel()
        .developerTexts()
        .filter((given) => given === text).length;
    const turnAt = async (count: number, text: string): Promise<void> => {
      minute.set(count);
      await runTurn(`[[reply]] ${text}`);
    };

    await turnAt(1, "Morning.");
    await turnAt(2, "Still there?");
    const twice = [countOf(first), countOf(nowAt(1)), countOf(nowAt(2))];
    const latest = currentModel().developerTexts().at(-1);
    inMind.set(second);
    await turnAt(3, "And now?");

    expect(twice).toEqual([1, 1, 1]);
    expect(latest).toBe(nowAt(2));
    expect([countOf(first), countOf(second), countOf(nowAt(3))]).toEqual([1, 1, 1]);
    expect(logged.get()).toEqual([]);
  });

  it("lists the models Codex offers, and runs the next turn on the one chosen", async () => {
    const models = await currentEngine().models();
    const ids = models.ok ? models.value.map(({ id }) => id) : [];
    const efforts = models.ok ? models.value.flatMap((model) => model.efforts.map(({ id }) => id)) : [];

    settings.setSetting(choiceSetting, JSON.stringify({ model: "gpt-6-luna", effort: "medium" }));
    await runTurn("[[reply]] Lighter now?");

    expect(ids).toEqual(expect.arrayContaining(["gpt-6.1-sol", "gpt-6-luna"]) as unknown);
    expect(ids).not.toContain("codex-auto-review");
    expect(efforts).not.toContain("ultra");
    expect(currentModel().lastRun()).toEqual({ model: "gpt-6-luna", effort: "medium" });
  });

  it("does background work in a thread of its own, on the model and effort it's given", async () => {
    settings.setSetting(choiceSetting, JSON.stringify({ model: "gpt-6.1-sol", effort: "low" }));

    const done = await currentEngine().work("[[reply]] File the receipt", "run-light", {
      choice: { model: "gpt-6-luna", effort: "medium" },
    });
    const light = currentModel().lastRun();
    await currentEngine().work("[[reply]] Read the recruiter's mail", "run-chosen");

    expect(done.ok).toBe(true);
    expect(light).toEqual({ model: "gpt-6-luna", effort: "medium" });
    expect(currentModel().lastRun()).toEqual({ model: "gpt-6.1-sol", effort: "low" });
  });

  it("runs without its sandbox from the turn after full access goes on, and in it again once it's off", async () => {
    await runTurn("[[reply]] Before");
    const before = sandboxIn(currentModel().developerTexts());
    settings.setSetting(accessSetting, JSON.stringify({ mode: "full", since: "2026-11-27T14:02:00.000Z" }));
    await runTurn("[[reply]] Install the browser");
    const full = sandboxIn(currentModel().developerTexts());
    await currentEngine().work("[[reply]] Restart the browser", "run-full");
    const work = sandboxIn(currentModel().developerTexts());
    settings.setSetting(accessSetting, JSON.stringify({ mode: "sandboxed" }));
    await runTurn("[[reply]] After");

    expect(before).toBe("workspace-write");
    expect(full).toBe("danger-full-access");
    expect(work).toBe("danger-full-access");
    expect(sandboxIn(currentModel().developerTexts())).toBe("workspace-write");
  });

  it("runs a side thread's turn in a conversation of its own, beside the main chat's", async () => {
    const main = settings.setting(threadSetting);
    const side = toThreadId("h_test_side");
    const collect = async (events: AsyncIterable<EngineEvent>): Promise<readonly EngineEvent[]> => {
      const seen = createCell<readonly EngineEvent[]>([]);
      for await (const event of events) if (event.type !== "progress") seen.update((current) => [...current, event]);
      return seen.get();
    };
    turnCount.update((count) => count + 1);
    const inMain = collect(currentEngine().start(currentTurn(), [toInput("[[reply]] Anything for today?")]));
    turnCount.update((count) => count + 1);
    const inSide = collect(currentEngine().start(currentTurn(), [toInput("[[reply]] What's on this menu?")], side));

    const [mainEvents, sideEvents] = await Promise.all([inMain, inSide]);

    expect(mainEvents.at(-1)).toEqual({ type: "ended" });
    expect(sideEvents.at(-1)).toEqual({ type: "ended" });
    expect(settings.setting(threadSetting)).toBe(main);
    expect(settings.setting(threadSettingFor(side))).toBeDefined();
    expect(settings.setting(threadSettingFor(side))).not.toBe(main);
    expect(logged.get()).toEqual([]);
  });

  it("answers a one-off prompt in a side thread, as JSON in the shape asked for", async () => {
    const conversation = settings.setting(threadSetting);
    const schema = { type: "object", properties: { gists: { type: "array" } }, required: ["gists"] };

    const answered = await currentEngine().complete("[[json]] Write the gists", schema);

    expect(answered).toEqual({ ok: true, value: { gists: [{ address: "memory:people/sam", gist: "Runs with you" }] } });
    expect(currentModel().lastFormat()).toBe("json_schema");
    expect(currentModel().developerTexts()).toContain(instructions);
    expect(settings.setting(threadSetting)).toBe(conversation);
  });
});
