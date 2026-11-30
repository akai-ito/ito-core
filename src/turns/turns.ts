import { createCell } from "#cell.ts";
import type { Cancel, Clock } from "#clock.ts";
import { toCommandError, toTurnError } from "#conversation/failures.ts";
import { toAskId, type AskId, type MessageId, type TurnId } from "#conversation/ids.ts";
import { isAdjustingAfterRead, route, type Conversation } from "#conversation/routing.ts";
import {
  adjustingStatus,
  approvalStatus,
  approvedStatus,
  declinedStatus,
  reconnectingStatus,
  stoppingStatus,
  toStepStatus,
  writingStatus,
} from "#conversation/status.ts";
import { toEndedStep, toStepTitle, toUpdatedStep, type StepEnd, type Trail } from "#conversation/steps.ts";
import type { AskFields, Engine, EngineEvent, Input, StepFacts } from "#engine/engine.ts";
import type { Identifiers } from "#identifiers.ts";
import type { Ask, Error as ErrorBody, Outcome, Status, Step, StepKind } from "#protocol/types.ts";
import { fail, ok, type Result } from "#result.ts";
import type { PendingWork, Store } from "#store/store.ts";

export type StopState = { readonly state: "stopping" } | { readonly state: "ended"; readonly outcome: Outcome };

export type RetryStarted = { readonly turn: TurnId; readonly isNew: boolean };

// A turn in the chat has no timer on its silence: someone is there, and Stop is theirs. Codex shows nothing while
// a tool call's arguments stream, such as a long document written in one call, so silence isn't a failure.
export type Limits = {
  // How long Stop waits for the engine to stop before restarting it.
  readonly forcedStopMs: number;
  readonly coalesceMs: number;
};

export type Log = (message: string, error: unknown) => void;

export type TurnsOptions = {
  readonly limits?: Limits;
  readonly attachmentPath?: (id: string) => string;
  readonly trail?: Trail;
  readonly moreNotes?: () => string;
  // Called once nothing runs, waits or is queued here, so whoever made these turns can let them go until next time.
  readonly onIdle?: () => void;
};

export type Info = (message: string, details: Readonly<Record<string, unknown>>) => void;

export type Turns = {
  readonly route: (message: MessageId, text: string) => void;
  readonly amend: (message: MessageId, text: string, added: string) => void;
  readonly stop: (turn: TurnId) => StopState | undefined;
  readonly retry: (failed: TurnId) => Result<RetryStarted, "not_found" | "not_failed">;
  readonly ask: (fields: AskFields) => Result<Ask, "no_turn">;
  readonly approve: (fields: AskFields) => Promise<boolean>;
  readonly recordStep: (kind: StepKind, facts: StepFacts) => boolean;
  readonly cancelAsk: (ask: AskId) => Result<Ask, "not_found">;
  readonly recover: () => void;
  // Ends the running turn quietly, as finished and without another word, such as once Kumo hands its subject to a
  // side thread. False when nothing is running.
  readonly handOff: () => boolean;
  // Starts on whatever waits, if nothing is running, such as a message moved in from elsewhere.
  readonly wake: () => void;
  readonly settled: () => Promise<void>;
  readonly close: () => Promise<void>;
};

type Writing = { readonly message: MessageId; readonly kind: "reply" | "note" };

type Running = {
  readonly id: TurnId;
  readonly phase: "running" | "stopping" | "asking";
  readonly writing: Writing | undefined;
  readonly hasStartedReply: boolean;
  // A reply finished in this turn, which a later one taken back leaves standing.
  readonly hasFinishedReply: boolean;
  readonly awaitingRead: readonly MessageId[];
  readonly buffered: string;
  readonly lastFlushAt: number | undefined;
  readonly cancelFlush: Cancel | undefined;
  readonly cancelForcedStop: Cancel | undefined;
  readonly steps: ReadonlyMap<string, Step>;
  readonly approvals: ReadonlyMap<AskId, (isAllowed: boolean) => void>;
};

const yes =
  /^(yes|yeah|yep|yup|sure|ok|okay|fine|allow|allow it|go ahead|do it|please do)( (please|go ahead|do it|thanks|thank you))*$/u;

const plain = (text: string): string =>
  text
    .toLowerCase()
    .replaceAll(/[^\p{L}\p{N}' ]+/gu, " ")
    .replaceAll(/\s+/gu, " ")
    .trim();

export const isAllowing = (answer: string, ask: Ask): boolean => {
  const said = plain(answer);
  const acting = ask.options.find((option) => option.acts)?.label;
  return (acting !== undefined && said === plain(acting)) || yes.test(said);
};

const isOption = (answer: string, ask: Ask): boolean =>
  ask.options.some((option) => plain(option.label) === plain(answer));

export const isApprovalChoice = (answer: string, ask: Ask): boolean => isAllowing(answer, ask) || isOption(answer, ask);

export const defaultLimits: Limits = {
  forcedStopMs: 5000,
  coalesceMs: 100,
};

const describe = (error: unknown): string => (error instanceof Error ? error.message : String(error));

const statusOf = (step: Step): Status => toStepStatus(step.kind, step.title, step.heading);

const isSameStatus = (left: Status, right: Status): boolean =>
  left.kind === right.kind && left.label === right.label && left.detail === right.detail;

type MessageWork = Extract<PendingWork, { readonly kind: "message" }>;

const isMessageWork = (work: PendingWork): work is MessageWork => work.kind === "message";

const leadingMessages = (pending: readonly PendingWork[]): readonly MessageId[] => {
  const end = pending.findIndex((work) => work.kind !== "message");
  return pending
    .slice(0, end === -1 ? pending.length : end)
    .filter((work) => isMessageWork(work))
    .map((work) => work.message);
};

export const createTurns = (
  store: Store,
  engine: Engine,
  clock: Clock,
  identifiers: Identifiers,
  log: Log,
  {
    limits = defaultLimits,
    attachmentPath = (id: string) => id,
    trail,
    moreNotes = () => "",
    onIdle = () => {
      // Nothing to let go.
    },
  }: TurnsOptions = {},
): Turns => {
  const running = createCell<Running | undefined>(undefined);
  const actor = createCell<Promise<void>>(Promise.resolve());
  const jobs = createCell(0);
  const received = createCell<ReadonlyMap<MessageId, string>>(new Map());
  const notes = createCell<readonly string[]>([]);
  const amending = createCell<ReadonlySet<MessageId>>(new Set());

  // Nothing running, nothing queued, and nothing held for a turn to come: letting these turns go loses nothing.
  const isIdle = (): boolean =>
    jobs.get() === 0 &&
    running.get() === undefined &&
    received.get().size === 0 &&
    notes.get().length === 0 &&
    amending.get().size === 0;

  const enqueue = (job: () => Promise<void> | void): Promise<void> => {
    jobs.update((count) => count + 1);
    return actor.update(async (previous) => {
      await previous;
      try {
        await job();
      } catch (error) {
        log("A routing job failed", error);
      } finally {
        jobs.update((count) => count - 1);
        if (isIdle()) onIdle();
      }
    });
  };

  const current = (turn: TurnId): Running | undefined => {
    const state = running.get();
    return state?.id === turn ? state : undefined;
  };

  const change = (turn: TurnId, update: (state: Running) => Running): void => {
    const state = current(turn);
    if (state) running.set(update(state));
  };

  const conversation = (): Conversation => {
    const state = running.get();
    return {
      turn: state && { id: state.id, phase: state.phase, hasStartedReply: state.hasStartedReply },
      next: store
        .pendingWork()
        .filter((work) => isMessageWork(work))
        .map((work) => work.message),
    };
  };

  const clearTimers = (state: Running): void => {
    state.cancelFlush?.();
    state.cancelForcedStop?.();
  };

  const sentLength = (state: Running): number => (state.writing ? (store.openMessage(state.id)?.text.length ?? 0) : 0);

  const flush = (turn: TurnId): void => {
    const state = current(turn);
    if (!state?.writing || state.buffered === "") return;
    store.appendText(state.writing.message, state.buffered);
    running.set({ ...state, buffered: "", cancelFlush: undefined, lastFlushAt: clock.now() });
  };

  const emitText = (turn: TurnId, text: string): void => {
    const state = current(turn);
    if (text === "" || !state?.writing) return;
    const now = clock.now();
    const sinceFlush = state.lastFlushAt === undefined ? Infinity : now - state.lastFlushAt;
    if (sinceFlush >= limits.coalesceMs && state.buffered === "") {
      store.appendText(state.writing.message, text);
      running.set({ ...state, lastFlushAt: now });
      return;
    }
    running.set({
      ...state,
      buffered: state.buffered + text,
      cancelFlush:
        state.cancelFlush ??
        clock.after(limits.coalesceMs - sinceFlush, () => {
          flush(turn);
        }),
    });
  };

  const endOpenMessage = (turn: TurnId): void => {
    flush(turn);
    const state = current(turn);
    if (!state?.writing) return;
    store.endMessage(state.writing.message, "completed", sentLength(state));
    running.set({
      ...state,
      writing: undefined,
      hasFinishedReply: state.hasFinishedReply || state.writing.kind === "reply",
    });
  };

  // The engine writes what it hadn't finished again from the start, so the unfinished message is taken back whole
  // rather than left as half a reply above the whole one, and unfinished thinking ends.
  const discardUnfinished = (turn: TurnId): void => {
    const state = current(turn);
    if (!state) return;
    state.cancelFlush?.();
    if (state.writing) store.endMessage(state.writing.message, "discarded", sentLength(state));
    running.set({
      ...state,
      writing: undefined,
      buffered: "",
      cancelFlush: undefined,
      hasStartedReply: state.hasFinishedReply,
    });
    for (const [key, step] of state.steps) {
      if (step.kind === "thinking") endStep(turn, { type: "step.ended", key, outcome: "completed", facts: {} });
    }
  };

  const cancelApprovals = (state: Running): void => {
    for (const [ask, decide] of state.approvals) {
      store.cancelAsk(ask);
      decide(false);
    }
  };

  const afterTurn = (state: Running): void => {
    clearTimers(state);
    running.set(undefined);
    for (const message of state.awaitingRead) store.queueMessage(state.id, message);
    void enqueue(drain);
  };

  const endOpenSteps = (state: Running, outcome: Outcome): void => {
    for (const step of state.steps.values()) store.endStep(toEndedStep(step, outcome, {}, clock.now(), trail));
  };

  const changeSteps = (turn: TurnId, update: (steps: ReadonlyMap<string, Step>) => ReadonlyMap<string, Step>): void => {
    change(turn, (latest) => ({ ...latest, steps: update(latest.steps) }));
  };

  const startStep = (turn: TurnId, event: Extract<EngineEvent, { readonly type: "step.started" }>): void => {
    const started = { kind: event.kind, facts: event.facts };
    const { kind, facts } = trail?.toStart(started, `${turn}/${event.key}`) ?? started;
    const title = toStepTitle(kind, facts, "present", trail);
    const step = store.startStep(turn, kind, title, facts);
    changeSteps(turn, (steps) => new Map(steps).set(event.key, step));
    store.setStatus(turn, statusOf(step));
  };

  const updateStep = (turn: TurnId, event: Extract<EngineEvent, { readonly type: "step.updated" }>): void => {
    const step = current(turn)?.steps.get(event.key);
    if (!step) return;
    const updated = toUpdatedStep(step, event.facts, trail);
    store.updateStep(updated);
    changeSteps(turn, (steps) => new Map(steps).set(event.key, updated));
    if (!isSameStatus(statusOf(step), statusOf(updated))) store.setStatus(turn, statusOf(updated));
  };

  const endStep = (turn: TurnId, event: Extract<EngineEvent, { readonly type: "step.ended" }>): void => {
    const step = current(turn)?.steps.get(event.key);
    if (!step) return;
    const ended: StepEnd = { outcome: event.outcome, facts: event.facts };
    const { outcome, facts, title } = trail?.toEnd(step, ended, `${turn}/${event.key}`) ?? ended;
    store.endStep(toEndedStep(step, outcome, facts, clock.now(), trail, title));
    changeSteps(turn, (steps) => new Map([...steps].filter(([key]) => key !== event.key)));
  };

  const finishStop = (turn: TurnId): void => {
    const state = current(turn);
    if (!state) return;
    if (state.writing) store.endMessage(state.writing.message, "stopped", sentLength(state));
    endOpenSteps(state, "stopped");
    cancelApprovals(state);
    store.endTurn(turn, "stopped");
    afterTurn(state);
  };

  const failTurn = (turn: TurnId, error: ErrorBody): void => {
    flush(turn);
    const state = current(turn);
    if (!state) return;
    if (state.writing) store.endMessage(state.writing.message, "failed", sentLength(state), error);
    endOpenSteps(state, "failed");
    if (!state.hasStartedReply) store.endMessage(store.startMessage(turn, "reply"), "failed", 0, error);
    cancelApprovals(state);
    store.endTurn(turn, "failed", error);
    afterTurn(state);
  };

  const completeTurn = (turn: TurnId): void => {
    flush(turn);
    const state = current(turn);
    if (!state) return;
    if (state.writing) store.endMessage(state.writing.message, "completed", sentLength(state));
    endOpenSteps(state, "completed");
    cancelApprovals(state);
    store.endTurn(turn, "completed");
    afterTurn(state);
  };

  const interruptEngine = async (turn: TurnId, onFailure: () => Promise<void> | void): Promise<void> => {
    try {
      await engine.interrupt(turn);
    } catch (error) {
      log("Interrupting the engine failed", error);
      await onFailure();
    }
  };

  // The engine lets go of the turn as soon as a restart begins, so the turn ends at once, even while an engine that
  // stopped answering is still being shut down: Stop always works.
  const restartAndEnd = (end: () => void): void => {
    const restarting = engine.restart();
    end();
    void restarting.catch((error: unknown) => {
      log("Restarting the engine failed", error);
    });
  };

  const forceStop = (turn: TurnId): void => {
    if (current(turn)?.phase !== "stopping") return;
    restartAndEnd(() => {
      finishStop(turn);
    });
  };

  const askNow = (turn: TurnId, fields: AskFields): Result<Ask, "no_turn"> => {
    const state = current(turn);
    if (state?.phase !== "running") return fail("no_turn");
    endOpenMessage(turn);
    const asked = store.startAsk(turn, fields);
    change(turn, (latest) => ({ ...latest, phase: "asking", buffered: "" }));
    return ok(asked);
  };

  const finishAsking = (turn: TurnId): void => {
    if (current(turn)?.phase !== "asking") return;
    restartAndEnd(() => {
      completeTurn(turn);
    });
  };

  const endAfterAsking = (turn: TurnId): void => {
    change(turn, (latest) => ({
      ...latest,
      cancelForcedStop:
        latest.cancelForcedStop ??
        clock.after(limits.forcedStopMs, () => {
          finishAsking(turn);
        }),
    }));
    void interruptEngine(turn, () => {
      finishAsking(turn);
    });
  };

  const handle = (turn: TurnId, event: EngineEvent): void => {
    const state = current(turn);
    if (!state) return;
    const isQuiet = state.phase !== "running";
    const isAsking = state.phase === "asking";
    switch (event.type) {
      case "step.started": {
        if (!isQuiet) startStep(turn, event);
        return;
      }
      case "step.updated": {
        if (!isQuiet) updateStep(turn, event);
        return;
      }
      case "step.ended": {
        if (!isQuiet) endStep(turn, event);
        return;
      }
      case "text.started": {
        if (isQuiet) return;
        endOpenMessage(turn);
        if (event.kind === "reply") store.setStatus(turn, writingStatus);
        const message = store.startMessage(turn, event.kind);
        running.set({
          ...(current(turn) ?? state),
          writing: { message, kind: event.kind },
          hasStartedReply: state.hasStartedReply || event.kind === "reply",
          buffered: "",
          lastFlushAt: undefined,
        });
        return;
      }
      case "text": {
        if (!isQuiet) emitText(turn, event.text);
        return;
      }
      case "text.ended": {
        if (!isQuiet) endOpenMessage(turn);
        return;
      }
      case "input.read": {
        if (amending.get().has(event.messageId)) {
          amending.update((current) => new Set([...current].filter((message) => message !== event.messageId)));
          return;
        }
        store.markRead(turn, event.messageId);
        change(turn, (latest) => ({
          ...latest,
          awaitingRead: latest.awaitingRead.filter((message) => message !== event.messageId),
        }));
        if (!isQuiet && isAdjustingAfterRead(state)) store.setStatus(turn, adjustingStatus);
        return;
      }
      case "ask": {
        askNow(turn, event.fields);
        return;
      }
      case "approval": {
        if (isQuiet) {
          engine.approve(turn, event.key, false);
          return;
        }
        waitForApproval(turn, event.fields, (isAllowed) => {
          engine.approve(turn, event.key, isAllowed);
        });
        return;
      }
      case "asked": {
        if (isAsking) endAfterAsking(turn);
        return;
      }
      case "failed": {
        if (isAsking) completeTurn(turn);
        else if (isQuiet) finishStop(turn);
        else failTurn(turn, toTurnError(event.code, event.detail));
        return;
      }
      case "progress": {
        return;
      }
      case "reconnecting": {
        if (isQuiet) return;
        discardUnfinished(turn);
        store.setStatus(turn, reconnectingStatus);
        return;
      }
      case "stopped": {
        if (isAsking) completeTurn(turn);
        else finishStop(turn);
        return;
      }
      case "ended": {
        if (state.phase === "stopping") finishStop(turn);
        else completeTurn(turn);
        return;
      }
    }
  };

  const endUnfinished = (turn: TurnId, detail: string): void => {
    const state = current(turn);
    if (state?.phase === "stopping") finishStop(turn);
    else if (state?.phase === "asking") completeTurn(turn);
    else if (state) failTurn(turn, toTurnError("engine_failed", detail));
  };

  const consume = async (turn: TurnId, events: AsyncIterable<EngineEvent>): Promise<void> => {
    try {
      for await (const event of events) {
        if (!current(turn)) return;
        handle(turn, event);
      }
      endUnfinished(turn, "The engine ended the turn without a result.");
    } catch (error) {
      endUnfinished(turn, describe(error));
    }
  };

  const inputOf = (message: MessageId): Input => {
    const attached = store.messageAttachments(message).map((attachment) => ({
      kind: attachment.kind === "image" || attachment.kind === "audio" ? attachment.kind : ("file" as const),
      name: attachment.name,
      source: attachmentPath(attachment.id),
    }));
    return {
      messageId: message,
      text: received.get().get(message) ?? store.messageText(message) ?? "",
      ...(attached.length > 0 && { attachments: attached }),
    };
  };

  const withNotes = (inputs: readonly Input[], noted: string): readonly Input[] => {
    const pending = [...notes.get(), noted].filter(Boolean);
    const [first, ...rest] = inputs;
    if (!first || pending.length === 0) return inputs;
    notes.set([]);
    return [{ ...first, text: [...pending, first.text].join("\n\n") }, ...rest];
  };

  const startTurn = (
    inputs: readonly MessageId[],
    retry?: { readonly turn: TurnId; readonly retryOf: TurnId },
  ): void => {
    const turn = retry?.turn ?? identifiers.turn();
    const noted = moreNotes();
    store.startTurn(turn, inputs, retry?.retryOf);
    running.set({
      id: turn,
      phase: "running",
      writing: undefined,
      hasStartedReply: false,
      hasFinishedReply: false,
      awaitingRead: [],
      buffered: "",
      lastFlushAt: undefined,
      cancelFlush: undefined,
      cancelForcedStop: undefined,
      steps: new Map(),
      approvals: new Map(),
    });
    const engineInputs = withNotes(
      inputs.map((message) => inputOf(message)),
      noted,
    );
    received.update((texts) => new Map([...texts].filter(([message]) => !inputs.includes(message))));
    void consume(turn, engine.start(turn, engineInputs));
  };

  const drain = (): void => {
    if (running.get()) return;
    const pending = store.pendingWork();
    const [first] = pending;
    if (!first) return;
    if (first.kind === "retry") {
      startTurn(store.findTurn(first.retryOf)?.inputs ?? [], { turn: first.turn, retryOf: first.retryOf });
      return;
    }
    startTurn(leadingMessages(pending));
  };

  const waitForApproval = (turn: TurnId, fields: AskFields, decide: (isAllowed: boolean) => void): void => {
    endOpenMessage(turn);
    const asked = store.startAsk(turn, fields);
    store.setStatus(turn, approvalStatus);
    change(turn, (latest) => ({
      ...latest,
      approvals: new Map([...latest.approvals, [toAskId(asked.id), decide]]),
    }));
  };

  const answerApproval = (message: MessageId): boolean => {
    const state = running.get();
    const ask = store.answeredAsk(message);
    const decide = ask === undefined ? undefined : state?.approvals.get(ask);
    const asked = ask === undefined ? undefined : store.findAsk(ask);
    if (!state || ask === undefined || decide === undefined || !asked) return false;
    const answer = received.get().get(message) ?? store.messageText(message) ?? "";
    const isAllowed = isAllowing(answer, asked);
    const isChoice = isApprovalChoice(answer, asked);
    if (isChoice) store.markRead(state.id, message);
    store.setStatus(state.id, isAllowed ? approvedStatus : declinedStatus);
    change(state.id, (latest) => ({
      ...latest,
      approvals: new Map([...latest.approvals].filter(([waiting]) => waiting !== ask)),
    }));
    decide(isAllowed);
    return isChoice;
  };

  const routeMessage = async (message: MessageId): Promise<void> => {
    if (answerApproval(message)) return;
    const decision = route(conversation(), message);
    switch (decision.kind) {
      case "start": {
        startTurn(decision.inputs);
        return;
      }
      case "queue": {
        store.queueMessage(decision.behind, message);
        return;
      }
      case "steer": {
        const outcome = await engine.steer(decision.turn, inputOf(message));
        if (outcome === "taken" && current(decision.turn)) {
          change(decision.turn, (state) => ({ ...state, awaitingRead: [...state.awaitingRead, message] }));
          return;
        }
        store.queueMessage(decision.turn, message);
        if (!running.get()) drain();
        return;
      }
    }
  };

  return {
    amend: (message, text, added) => {
      received.update((texts) => (texts.has(message) ? new Map([...texts, [message, text]]) : texts));
      void enqueue(async () => {
        const state = running.get();
        if (state?.phase !== "running") return;
        const isHeard =
          state.awaitingRead.includes(message) || store.findTurn(state.id)?.inputs.includes(message) === true;
        if (!isHeard) return;
        amending.update((current) => new Set([...current, message]));
        const outcome = await engine.steer(state.id, { messageId: message, text: added });
        if (outcome !== "taken") {
          amending.update((current) => new Set([...current].filter((waiting) => waiting !== message)));
        }
      });
    },

    route: (message, text) => {
      received.update((texts) => new Map([...texts, [message, text]]));
      void enqueue(() => routeMessage(message));
    },

    ask: (fields) => {
      const state = running.get();
      return state ? askNow(state.id, fields) : fail("no_turn");
    },

    approve: (fields) =>
      new Promise((resolve) => {
        const state = running.get();
        if (state?.phase !== "running") {
          resolve(false);
          return;
        }
        waitForApproval(state.id, fields, resolve);
      }),

    recordStep: (kind, facts) => {
      const state = running.get();
      if (!state) return false;
      const key = `core:${identifiers.step()}`;
      startStep(state.id, { type: "step.started", key, kind, facts });
      endStep(state.id, { type: "step.ended", key, outcome: "completed", facts: {} });
      return true;
    },

    cancelAsk: (ask) => {
      const before = store.findAsk(ask);
      const cancelled = store.cancelAsk(ask);
      const state = running.get();
      const decide = state?.approvals.get(ask);
      if (state && decide !== undefined && cancelled.ok) {
        change(state.id, (latest) => ({
          ...latest,
          approvals: new Map([...latest.approvals].filter(([waiting]) => waiting !== ask)),
        }));
        store.setStatus(state.id, declinedStatus);
        decide(false);
        return cancelled;
      }
      if (before && !before.outcome && cancelled.ok) {
        notes.update((current) => [
          ...current,
          `(You asked “${before.question}”, and they cancelled it without answering.)`,
        ]);
      }
      return cancelled;
    },

    stop: (turn) => {
      const state = current(turn);
      if (state) {
        if (state.phase === "running") {
          running.set({
            ...state,
            phase: "stopping",
            buffered: "",
            cancelForcedStop: clock.after(limits.forcedStopMs, () => {
              forceStop(turn);
            }),
          });
          state.cancelFlush?.();
          store.setStatus(turn, stoppingStatus);
          void interruptEngine(turn, () => {
            forceStop(turn);
          });
        }
        return { state: "stopping" };
      }
      const stored = store.findTurn(turn);
      if (!stored) return;
      return stored.outcome ? { state: "ended", outcome: stored.outcome } : { state: "stopping" };
    },

    retry: (failed) => {
      const stored = store.findTurn(failed);
      if (!stored) return fail("not_found");
      const existing = store.retryFor(failed);
      if (existing) return ok({ turn: existing, isNew: false });
      if (stored.outcome !== "failed") return fail("not_failed");
      const turn = store.requestRetry(failed, identifiers.turn());
      void enqueue(drain);
      return ok({ turn, isNew: true });
    },

    recover: () => {
      const turn = store.runningTurn();
      if (turn) {
        const open = store.openMessage(turn.id);
        if (open) store.endMessage(open.id, "interrupted", open.text.length);
        for (const step of store.openSteps(turn.id)) {
          store.endStep(toEndedStep(step, "interrupted", {}, clock.now()));
        }
        if (!turn.hasStartedReply) store.endMessage(store.startMessage(turn.id, "reply"), "interrupted", 0);
        store.endTurn(turn.id, "interrupted");
      }
      void enqueue(drain);
    },

    handOff: () => {
      const state = running.get();
      if (state?.phase !== "running") return false;
      endOpenMessage(state.id);
      change(state.id, (latest) => ({ ...latest, phase: "asking", buffered: "" }));
      endAfterAsking(state.id);
      return true;
    },

    wake: () => {
      void enqueue(drain);
    },

    settled: () => actor.get(),

    close: async () => {
      const state = running.get();
      if (state) clearTimers(state);
      running.set(undefined);
      await actor.get();
    },
  };
};

export const toRetryFailure = (failure: "not_found" | "not_failed"): ErrorBody =>
  failure === "not_found"
    ? toCommandError("not_found", "No turn with that id.", "That turn isn't on the server.")
    : toCommandError(
        "invalid_request",
        "Only a failed turn can be tried again.",
        "Only a reply that failed can be tried again.",
      );
