import asyncio
import json
import logging
import os
import shutil
from collections.abc import AsyncIterator, Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from openai_codex.async_client import AsyncCodexClient
from openai_codex.client import CodexConfig
from openai_codex.generated.v2_all import (
    ApiKeyAccount,
    ChatgptAccount,
    ChatgptDeviceCodeLoginAccountResponse,
    GetAccountParams,
    GetAccountRateLimitsResponse,
    ThreadInjectItemsResponse,
)
from openai_codex.models import JsonObject, JsonValue
from pydantic import JsonValue as Json

from ito.core.problems import UpstreamError
from ito.engine import store as engine_store
from ito.engine.codex_events import CodexTranslator
from ito.engine.events import (
    AgentAbout,
    AgentAccount,
    Effort,
    EngineEvent,
    Failed,
    Input,
    ModelOption,
    Text,
    TextStarted,
    TurnContext,
)
from ito.store.database import Store

log = logging.getLogger(__name__)

skills = Path(__file__).parents[1] / "skills"
# Why: Codex answers from its own files in milliseconds; this only stops a stuck one holding it up.
account_deadline = 10.0
# Why: the quick model, thinking least, for a short line; their own model when there is none.
quick_model = "luna"


def _developer(text: str) -> JsonObject:
    return {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": text}],
    }


class CodexEngine:
    def __init__(self, home: Path, store: Store, extra_config: Sequence[str] = ()) -> None:
        self._home = home
        self._store = store
        self._extra = tuple(extra_config)
        self._client: AsyncCodexClient | None = None
        self._opening = asyncio.Lock()
        self._threads: dict[str, str] = {}
        self._thread_models: dict[str, str] = {}
        self._turns: dict[str, tuple[str, str]] = {}
        self._about = AgentAbout(model=None, account=None)

    @property
    def workspace(self) -> Path:
        return self._home / "workspace"

    async def _codex(self) -> AsyncCodexClient:
        async with self._opening:
            if self._client is None:
                codex_home = self._home / "codex"
                codex_home.mkdir(parents=True, exist_ok=True)
                # Why: Kumo's skills ship with Ito, so each start puts the current ones in place.
                shutil.copytree(skills, codex_home / "skills", dirs_exist_ok=True)
                self.workspace.mkdir(parents=True, exist_ok=True)
                # Why: Ito's Codex keeps its own sign-in and threads, apart from any Codex you use.
                config = CodexConfig(
                    env={**os.environ, "CODEX_HOME": str(codex_home)},
                    cwd=str(self.workspace),
                    config_overrides=self._extra,
                    client_name="ito",
                    client_title="Ito",
                )
                client = AsyncCodexClient(config)
                await client.start()
                await client.initialize()
                self._client = client
                self._about = self._about.model_copy(update={"account": await self._account()})
            return self._client

    async def _account(self) -> AgentAccount | None:
        if self._client is None:
            return None
        try:
            async with asyncio.timeout(account_deadline):
                read = await self._client.account_read(GetAccountParams())
        except Exception:
            # Why: Kumo runs without knowing its plan; Settings shows the account as unknown.
            log.warning("Codex didn't say how it's signed in", exc_info=True)
            return None
        found = None if read.account is None else read.account.root
        if isinstance(found, ChatgptAccount):
            email = found.email or ""
            domain = email.rpartition("@")[2] if "@" in email else None
            return AgentAccount(kind="chatgpt", plan=found.plan_type.value, email_domain=domain)
        if isinstance(found, ApiKeyAccount):
            return AgentAccount(kind="api_key", plan=None, email_domain=None)
        return None if found is None else AgentAccount(kind="other", plan=None, email_domain=None)

    def about(self) -> AgentAbout:
        return self._about

    def _thread_params(self, context: TurnContext) -> JsonObject:
        config: JsonObject = {"sandbox_workspace_write": {"network_access": True}}
        if context.tools is not None:
            config["mcp_servers"] = {"ito": {"url": context.tools}}
        if context.compact_limit is not None:
            config["model_auto_compact_token_limit"] = context.compact_limit
        if context.cli is not None:
            # Why: `ito mail …` and the other commands find their way back to this conversation.
            config["shell_environment_policy"] = {"set": {"ITO_CLI": context.cli}}
        params: JsonObject = {
            "baseInstructions": context.instructions,
            "cwd": str(self.workspace),
            # Why: Codex never asks for approval; an Ito tool that needs their OK asks in the chat.
            "approvalPolicy": "never",
            "sandbox": "danger-full-access" if context.full_access else "workspace-write",
            "config": config,
        }
        if context.model is not None:
            params["model"] = context.model
        return params

    def _turn_params(self, context: TurnContext) -> JsonObject:
        # Why: access is read as each turn starts, so turning it on or off applies from the next.
        sandbox: JsonObject = (
            {"type": "dangerFullAccess"}
            if context.full_access
            else {"type": "workspaceWrite", "networkAccess": True}
        )
        params: JsonObject = {"sandboxPolicy": sandbox}
        if context.model is not None:
            params["model"] = context.model
        if context.effort is not None:
            params["effort"] = context.effort.value
        return params

    async def _limit_resets(self, codex: AsyncCodexClient) -> datetime | None:
        try:
            read = await codex.request(
                "account/rateLimits/read", None, response_model=GetAccountRateLimitsResponse
            )
        except Exception:
            return None
        windows = [read.rate_limits.primary, read.rate_limits.secondary]
        resets = [w.resets_at for w in windows if w is not None and w.resets_at is not None]
        return datetime.fromtimestamp(max(resets), UTC) if resets else None

    async def _follow(
        self, codex: AsyncCodexClient, turn: str, engine_thread: str, engine_turn: str
    ) -> AsyncIterator[EngineEvent]:
        self._turns[turn] = (engine_thread, engine_turn)
        translator = CodexTranslator()
        try:
            while not translator.done:
                for event in translator.take(await codex.next_turn_notification(engine_turn)):
                    if isinstance(event, Failed) and event.limited:
                        yield event.model_copy(
                            update={"resets_at": await self._limit_resets(codex)}
                        )
                    else:
                        yield event
        finally:
            self._turns.pop(turn, None)

    async def _thread(self, codex: AsyncCodexClient, thread: str, context: TurnContext) -> str:
        if thread in self._threads:
            return self._threads[thread]
        known = await self._store.read(engine_store.find, thread)
        params = self._thread_params(context)
        if known is None:
            started = await codex.thread_start(params)
            engine_thread = started.thread.id
            self._thread_models[thread] = started.model
            await self._store.write(engine_store.remember, thread, engine_thread)
        else:
            engine_thread = known[0]
            resumed = await codex.thread_resume(engine_thread, params)
            self._thread_models[thread] = resumed.model
        self._threads[thread] = engine_thread
        return engine_thread

    async def start(
        self, turn: str, thread: str, inputs: Sequence[Input], context: TurnContext
    ) -> AsyncIterator[EngineEvent]:
        codex = await self._codex()
        engine_thread = await self._thread(codex, thread, context)
        model = context.model or self._thread_models.get(thread)
        self._about = self._about.model_copy(update={"model": model})
        known = await self._store.read(engine_store.find, thread)
        items: list[JsonValue] = []
        if known is None or known[1] != context.in_mind:
            items.append(_developer(context.in_mind))
            await self._store.write(engine_store.sent_in_mind, thread, context.in_mind)
        items.append(_developer(context.now))
        injected: JsonObject = {"threadId": engine_thread, "items": items}
        await codex.request(
            "thread/inject_items", injected, response_model=ThreadInjectItemsResponse
        )
        started = await codex.turn_start(
            engine_thread, self._items(inputs), self._turn_params(context)
        )
        async for event in self._follow(codex, turn, engine_thread, started.turn.id):
            yield event

    def _items(self, inputs: Sequence[Input]) -> list[JsonObject]:
        items: list[JsonObject] = []
        for given in inputs:
            items.append({"type": "text", "text": given.text})
            items.extend(
                {"type": "localImage", "path": str(self.workspace / image)}
                for image in given.images
            )
        return items

    async def work(self, run: str, prompt: str, context: TurnContext) -> AsyncIterator[EngineEvent]:
        codex = await self._codex()
        params = self._thread_params(context) | {"ephemeral": True}
        engine_thread = (await codex.thread_start(params)).thread.id
        items: list[JsonValue] = [_developer(context.in_mind), _developer(context.now)]
        injected: JsonObject = {"threadId": engine_thread, "items": items}
        await codex.request(
            "thread/inject_items", injected, response_model=ThreadInjectItemsResponse
        )
        texts: list[JsonObject] = [{"type": "text", "text": prompt}]
        started = await codex.turn_start(engine_thread, texts, self._turn_params(context))
        async for event in self._follow(codex, run, engine_thread, started.turn.id):
            yield event

    async def _quick(self) -> tuple[str, Effort] | None:
        listed = await self.models()
        quick = next((m for m in listed if quick_model in m.id), None)
        if quick is None or not quick.efforts:
            return None
        return quick.id, quick.efforts[0]

    async def complete(self, prompt: str, schema: dict[str, Json]) -> Json:
        codex = await self._codex()
        params: JsonObject = {
            "baseInstructions": "Answer in the shape asked for, from what you're given.",
            "cwd": str(self.workspace),
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "ephemeral": True,
        }
        engine_thread = (await codex.thread_start(params)).thread.id
        turn: JsonObject = {"outputSchema": cast("JsonObject", schema)}
        if (quick := await self._quick()) is not None:
            turn |= {"model": quick[0], "effort": quick[1].value}
        texts: list[JsonObject] = [{"type": "text", "text": prompt}]
        started = await codex.turn_start(engine_thread, texts, turn)
        answer: list[str] = []
        async for event in self._follow(
            codex, f"line:{engine_thread}", engine_thread, started.turn.id
        ):
            if isinstance(event, Failed):
                raise UpstreamError(event.error)
            if isinstance(event, TextStarted):
                answer = []
            elif isinstance(event, Text):
                answer.append(event.text)
        try:
            found: Json = json.loads("".join(answer))
        except json.JSONDecodeError:
            message = "Codex didn't answer in the shape asked for."
            raise UpstreamError(message) from None
        return found

    async def compact(self, thread: str) -> bool:
        known = self._threads.get(thread)
        if known is None:
            found = await self._store.read(engine_store.find, thread)
            known = None if found is None else found[0]
        if known is None:
            return False
        await (await self._codex()).thread_compact(known)
        return True

    async def steer(self, turn: str, given: Input) -> bool:
        if turn not in self._turns or self._client is None:
            return False
        engine_thread, engine_turn = self._turns[turn]
        try:
            await self._client.turn_steer(engine_thread, engine_turn, self._items([given]))
        except Exception:
            return False
        return True

    async def interrupt(self, turn: str) -> None:
        if turn in self._turns and self._client is not None:
            await self._client.turn_interrupt(*self._turns[turn])

    async def models(self) -> Sequence[ModelOption]:
        listed = await (await self._codex()).model_list()
        return tuple(
            ModelOption(
                id=model.id,
                name=model.display_name,
                description=model.description,
                efforts=tuple(
                    Effort(option.reasoning_effort.value)
                    for option in model.supported_reasoning_efforts
                ),
                default_effort=Effort(model.default_reasoning_effort.value),
                default=model.is_default,
            )
            for model in listed.data
            if not model.hidden
        )

    async def login(self, say: Callable[[str], None]) -> None:
        codex = await self._codex()
        started = await codex.account_login_start({"type": "chatgptDeviceCode"})
        code = started.root
        if not isinstance(code, ChatgptDeviceCodeLoginAccountResponse):
            message = "Codex didn't offer a sign-in code."
            raise TypeError(message)
        say(f"Open {code.verification_url} and enter {code.user_code}")
        await codex.wait_for_login_completed(code.login_id)
        say("Signed in.")

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
