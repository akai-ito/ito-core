import asyncio
import base64
import contextlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from enum import StrEnum
from http import HTTPStatus
from typing import Literal, cast
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import Connection, select
from sqlalchemy.dialects.sqlite import insert

from ito.capabilities.device import (
    DeviceCode,
    DeviceFlow,
    DeviceFlowError,
    Token,
    fresh,
    renew,
    start,
    wait,
)
from ito.core.clock import Clock
from ito.core.config import Config
from ito.core.models import Model, Moment
from ito.core.problems import ConflictError, UpstreamError
from ito.health.issues import Issues, Trouble
from ito.memory.tables import memory_backup
from ito.memory.thread import GitError, Thread
from ito.store.database import Store, Tx

log = logging.getLogger(__name__)

remote = "origin"
# Why: the pages you open are always GitHub's own; config.github is where the server reaches it
# for signing in and git, which tests point at a stand-in.
site = "https://github.com"
repository = "ito-thread"
app_slug = "ito-memory"
# Why: Ito Memory, Ito's own GitHub app: it reads and writes only the repositories it's installed
# on, and can make the repository when there isn't one.
app_client = "Iv23lie6pjPXcZlkN5An"
push_every = timedelta(hours=1)
push_after_change = timedelta(seconds=10)
look_every = timedelta(seconds=30)
look_slower = timedelta(minutes=10)
look_fast_for = timedelta(hours=1)
look_again_after = timedelta(seconds=3)
# Why: GitHub's API answers in a second or two; a stuck one is treated as down.
deadline = 30.0
signed_out = "GitHub no longer accepts Ito Memory's sign-in."
reconnect = "Connect GitHub again in Settings, Memory."


class BackupState(StrEnum):
    """How memory is backed up.

    - `off`: memory is only on the server.
    - `connecting`: waiting for you to enter `code` at `url`, before `expires_at`.
    - `installing`: GitHub is connected, and the server waits for Ito Memory to be installed on
      `repository`: open `install_url`. It notices by itself.
    - `on`: memory is pushed after each change to `repository`, through Ito Memory, or to
      `remote`, set on the server with `ito memory backup`.
    - `stopped`: backing up needs you: `problem` says why, and the issue says how to fix it.
      Connecting again starts over.
    """

    OFF = "off"
    CONNECTING = "connecting"
    INSTALLING = "installing"
    ON = "on"
    STOPPED = "stopped"


class Backup(Model):
    """Memory's backup, to your private `ito-thread` through Ito Memory or to a server remote.

    `connecting`: `code`, `url` and `expires_at`. `installing`: `install_url`, where to install
    Ito Memory or, once it's installed, to add the repository to it; `repository_chosen` when
    GitHub's page opens with the repository already chosen; `new_repository_url` when there may be
    no `ito-thread` yet and GitHub lets the server make one only once the app is installed: make
    it there first, private. `created`: the server made the repository, private. `remote`: where
    `ito memory backup` points, without any password. `problem`: `stopped`, what's wrong; `off`,
    why connecting didn't finish.
    """

    state: BackupState
    code: str | None = None
    url: str | None = None
    expires_at: Moment | None = None
    repository: str | None = None
    repository_url: str | None = None
    created: bool = False
    install_url: str | None = None
    repository_chosen: bool = False
    new_repository_url: str | None = None
    remote: str | None = None
    pushed_at: Moment | None = None
    problem: str | None = None


class BackupChange(Model):
    id: int
    at: Moment
    kind: Literal["backup"] = "backup"
    op: Literal["put"] = "put"
    key: Literal["backup"] = "backup"
    value: Backup


class _Link(Model):
    login: str
    user: int
    repository: int | None
    created: bool
    on: bool
    token: str


class _Install(Model):
    url: str
    chosen: bool
    may_be_missing: bool


class _Repository(Model):
    id: int
    full_name: str
    private: bool


class _GitHubError(Exception):
    def __init__(self, reason: str, *, signed_out: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.signed_out = signed_out


def _read(connection: Connection) -> tuple[_Link | None, datetime | None]:
    row = connection.execute(select(memory_backup)).first()
    if row is None:
        return None, None
    if row.login is None or row.user_id is None or row.token is None:
        return None, row.pushed_at
    link = _Link(
        login=row.login,
        user=row.user_id,
        repository=row.repository_id,
        created=row.created,
        on=row.is_on,
        token=row.token,
    )
    return link, row.pushed_at


def _columns(link: _Link | None) -> dict[str, object]:
    return {
        "login": None if link is None else link.login,
        "user_id": None if link is None else link.user,
        "repository_id": None if link is None else link.repository,
        "created": False if link is None else link.created,
        "is_on": False if link is None else link.on,
        "token": None if link is None else link.token,
    }


def _save(tx: Tx, values: dict[str, object], shown: Backup | None) -> None:
    if values:
        statement = insert(memory_backup).values(id=1, **values)
        tx.execute(
            statement.on_conflict_do_update(index_elements=[memory_backup.c.id], set_=values)
        )
    if shown is not None:
        tx.change(BackupChange(**tx.stamp(), value=shown))


def without_credentials(url: str) -> str:
    return re.sub(r"^(https?://)[^@/]+@", r"\1", url)


def owner_of(site: str, url: str) -> str | None:
    host = re.escape(urlsplit(site).netloc)
    pattern = (
        rf"^(?:https?://(?:[^@/]+@)?{host}/|git@{host}:|ssh://git@{host}/)"
        rf"([^/]+)/{repository}(?:\.git)?/?$"
    )
    found = re.match(pattern, url, re.IGNORECASE)
    return None if found is None else found.group(1)


def _field(body: object, key: str) -> object:
    if not isinstance(body, dict):
        return None
    return cast("dict[str, object]", body).get(key)


def _repository(body: object) -> _Repository | None:
    id_, name = _field(body, "id"), _field(body, "full_name")
    if not isinstance(id_, int) or not isinstance(name, str):
        return None
    return _Repository(id=id_, full_name=name, private=_field(body, "private") is True)


def _unexpected(status: int, body: object) -> _GitHubError:
    message = _field(body, "message")
    said = f": {message}" if isinstance(message, str) else "."
    return _GitHubError(f"GitHub answered {status}{said}")


def _first_line(text: str) -> str:
    line = next((candidate for candidate in text.splitlines() if candidate.strip()), text)
    return line.strip()[:200]


# Why: memory is a git repository, so its backup is a push. Through Ito Memory, you approve a code
# on GitHub; the server finds your private ito-thread, or makes it; you install the app on just
# that repository; then memory goes there after each change, with the app's token, which the
# server renews itself. When it breaks it says so, and never falls back to this machine's own git
# credentials. A remote set with ito memory backup is pushed with the machine's credentials.
class Backups:
    def __init__(
        self,
        thread: Thread,
        clock: Clock,
        issues: Issues,
        db: Store,
        config: Config,
        *,
        caught_up: Callable[[list[str]], None] | None = None,
    ) -> None:
        self._thread = thread
        self._clock = clock
        self._issues = issues
        self._store = db
        self._site = config.github.rstrip("/")
        self._api = config.github_api.rstrip("/")
        self.flow = DeviceFlow(
            device_url=f"{self._site}/login/device/code",
            token_url=f"{self._site}/login/oauth/access_token",
            client_id=app_client,
        )
        self.caught_up = caught_up
        self._link: _Link | None = None
        self._pushed_at: datetime | None = None
        self._connecting: DeviceCode | None = None
        self._install: _Install | None = None
        self._trouble: str | None = None
        self._problem: str | None = None
        self._tried: set[int] = set()
        self._looked_at: datetime | None = None
        self._shown: Backup | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._signing: asyncio.Task[None] | None = None
        self._looking: asyncio.Task[None] | None = None
        self._look_lock = asyncio.Lock()
        self._renew_lock = asyncio.Lock()
        self._push_lock = asyncio.Lock()
        self._changed = asyncio.Event()

    async def open(self) -> None:
        self._link, self._pushed_at = await self._store.read(_read)
        self._thread.committed = self.soon
        if self._link is not None and not self._link.on:
            self._look_until_installed()

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _later(self, job: Callable[[], Awaitable[None]]) -> asyncio.Task[None]:
        async def run() -> None:
            try:
                await job()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Memory's backup failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _push_url(self, link: _Link) -> str:
        return f"{self._site}/{link.login}/{repository}.git"

    def _install_url(self, link: _Link, repository_id: int | None, installation: int | None) -> str:
        if installation is not None:
            return f"{site}/settings/installations/{installation}"
        chosen = "" if repository_id is None else f"&repository_ids[]={repository_id}"
        return (
            f"{site}/apps/{app_slug}/installations/new/permissions"
            f"?suggested_target_id={link.user}{chosen}"
        )

    async def where(self) -> str | None:
        found = await self._thread.git("remote", "get-url", remote, check=False)
        return found.strip() or None

    async def _status(self) -> Backup:
        pushed = self._pushed_at
        if (device := self._connecting) is not None:
            return Backup(
                state=BackupState.CONNECTING,
                code=device.code,
                url=device.url,
                expires_at=device.expires_at,
            )
        link = self._link
        if link is None:
            found = await self.where()
            if found is None:
                return Backup(state=BackupState.OFF, problem=self._problem)
            state = BackupState.ON if self._trouble is None else BackupState.STOPPED
            return Backup(
                state=state,
                remote=without_credentials(found),
                pushed_at=pushed,
                problem=self._trouble,
            )
        full = f"{link.login}/{repository}"
        shown = Backup(
            state=BackupState.ON,
            repository=full,
            repository_url=f"{site}/{full}",
            created=link.created,
            pushed_at=pushed,
        )
        if self._trouble is not None:
            return shown.model_copy(update={"state": BackupState.STOPPED, "problem": self._trouble})
        if link.on:
            return shown
        step = self._install or _Install(
            url=self._install_url(link, link.repository, None),
            chosen=link.repository is not None,
            may_be_missing=False,
        )
        new = f"{site}/new?name={repository}&visibility=private"
        return shown.model_copy(
            update={
                "state": BackupState.INSTALLING,
                "pushed_at": None,
                "install_url": step.url,
                "repository_chosen": step.chosen,
                "new_repository_url": new if step.may_be_missing else None,
            }
        )

    async def _keep(self, *, link: bool = False, pushed: bool = False) -> Backup:
        values: dict[str, object] = _columns(self._link) if link else {}
        if pushed:
            values["pushed_at"] = self._pushed_at
        shown = await self._status()
        news = shown != self._shown
        self._shown = shown
        if values or news:
            await self._store.write(_save, values, shown if news else None)
        return shown

    async def is_on(self) -> bool:
        return (await self._status()).state is BackupState.ON

    async def read(self) -> Backup:
        link = self._link
        # Why: coming back from GitHub's page, the app reads this; looking again at once shows
        # the install without waiting for the next look.
        recent = self._looked_at is not None and (
            self._clock.now() - self._looked_at < look_again_after
        )
        if link is not None and not link.on and self._trouble is None and not recent:
            self._later(self._look)
        return await self._keep()

    async def set(self, url: str) -> None:
        if await self.where() is None:
            await self._thread.git("remote", "add", remote, url)
        else:
            await self._thread.git("remote", "set-url", remote, url)

    async def connect(self) -> Backup:
        found = await self.where()
        link = self._link
        manual = link is None or found != self._push_url(link)
        if found is not None and manual and owner_of(self._site, found) is None:
            message = (
                f"Memory already backs up to {without_credentials(found)}, set on the server "
                "with ito memory backup. To back up through GitHub instead, remove it there "
                f"first: git remote remove {remote}, in thread/ in Ito's home."
            )
            raise ConflictError(message)
        try:
            device = await start(self.flow, self._clock.now())
        except DeviceFlowError as failed:
            raise UpstreamError(failed.reason) from None
        if self._signing is not None:
            self._signing.cancel()
        self._connecting, self._problem = device, None
        self._signing = self._later(lambda: self._sign_in(device))
        return await self._keep()

    async def _sign_in(self, device: DeviceCode) -> None:
        try:
            token = await wait(self.flow, device, self._clock)
            user, login = await self._user(token.access)
        except (DeviceFlowError, _GitHubError) as failed:
            self._connecting, self._problem = None, failed.reason
            await self._keep()
            return
        self._connecting = None
        previous = self._link
        if previous is not None and previous.user == user:
            self._link = previous.model_copy(update={"login": login, "token": token.stored()})
        else:
            self._link = _Link(
                login=login,
                user=user,
                repository=None,
                created=False,
                on=False,
                token=token.stored(),
            )
        self._trouble, self._install, self._tried = None, None, set()
        await self._issues.report("memory:backup", None)
        if self._looking is not None:
            self._looking.cancel()
        await self._keep(link=True)
        log.info("GitHub is connected for memory's backup", extra={"login": login})
        if self._link.on:
            await self._become_on()
            return
        self._look_until_installed()

    async def disconnect(self) -> Backup:
        for task in (self._signing, self._looking):
            if task is not None:
                task.cancel()
        link = self._link
        self._link, self._connecting, self._install = None, None, None
        self._trouble, self._problem = None, None
        if link is not None:
            if await self.where() == self._push_url(link):
                await self._thread.git("remote", "remove", remote)
            await self._issues.report("memory:backup", None)
            log.info("Memory no longer backs up to GitHub", extra={"login": link.login})
        return await self._keep(link=True)

    async def _call(
        self, method: str, route: str, token: str, body: dict[str, object] | None = None
    ) -> tuple[int, object]:
        try:
            async with httpx.AsyncClient(timeout=deadline) as client:
                answer = await client.request(
                    method,
                    f"{self._api}{route}",
                    headers={
                        "Accept": "application/vnd.github+json",
                        "Authorization": f"Bearer {token}",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                    json=body,
                )
        except httpx.HTTPError as failed:
            message = f"GitHub couldn't be reached: {failed}"
            raise _GitHubError(message) from None
        if answer.status_code == HTTPStatus.UNAUTHORIZED:
            raise _GitHubError(signed_out, signed_out=True)
        try:
            found: object = answer.json() if answer.content else None
        except json.JSONDecodeError:
            found = None
        return answer.status_code, found

    async def _user(self, token: str) -> tuple[int, str]:
        status, body = await self._call("GET", "/user", token)
        id_, login = _field(body, "id"), _field(body, "login")
        if status != HTTPStatus.OK or not isinstance(id_, int) or not isinstance(login, str):
            raise _unexpected(status, body)
        return id_, login

    async def _installation(self, token: str, user: int) -> int | None:
        status, body = await self._call("GET", "/user/installations?per_page=100", token)
        if status != HTTPStatus.OK:
            raise _unexpected(status, body)
        listed = _field(body, "installations")
        for install in cast("list[object]", listed if isinstance(listed, list) else []):
            id_ = _field(install, "id")
            if _field(_field(install, "account"), "id") == user and isinstance(id_, int):
                return id_
        return None

    async def _repository(self, token: str, login: str) -> _Repository | None:
        status, body = await self._call("GET", f"/repos/{quote(login)}/{repository}", token)
        if status == HTTPStatus.NOT_FOUND:
            return None
        found = _repository(body)
        if status != HTTPStatus.OK or found is None:
            raise _unexpected(status, body)
        return found

    async def _create(self, token: str) -> _Repository | Literal["exists", "refused"]:
        status, body = await self._call(
            "POST",
            "/user/repos",
            token,
            {
                "name": repository,
                "private": True,
                "description": "What Kumo remembers, backed up by Ito.",
            },
        )
        made = _repository(body)
        if status == HTTPStatus.CREATED and made is not None:
            return made
        if status == HTTPStatus.UNPROCESSABLE_ENTITY:
            return "exists"
        if status in {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND}:
            return "refused"
        raise _unexpected(status, body)

    async def _token(self) -> str:
        async with self._renew_lock:
            link = self._link
            if link is None:
                raise _GitHubError(signed_out, signed_out=True)
            token = Token.read(link.token)
            if fresh(token, self._clock.now()):
                return token.access
            # Why: using a renewal token twice signs Ito out, so one renewal runs at a time and
            # its new pair is kept at once.
            try:
                renewed = await renew(self.flow, token, self._clock.now())
            except DeviceFlowError as failed:
                reason = signed_out if failed.refused else failed.reason
                raise _GitHubError(reason, signed_out=failed.refused) from None
            if self._link is not None and self._link.token == link.token:
                self._link = self._link.model_copy(update={"token": renewed.stored()})
                await self._keep(link=True)
            return renewed.access

    async def _stop(self, reason: str, fix: str) -> None:
        self._trouble = reason
        await self._issues.report(
            "memory:backup",
            Trouble(
                area="memory",
                title="Memory isn't backed up",
                detail=f"Memory is on this server only until this is fixed. {reason}",
                fix=fix,
            ),
        )
        await self._keep()

    def _look_until_installed(self) -> None:
        if self._looking is not None:
            self._looking.cancel()
        self._looking = self._later(self._keep_looking)

    def _waiting(self) -> bool:
        return self._link is not None and not self._link.on

    async def _keep_looking(self) -> None:
        since = self._clock.now()
        while self._waiting():
            await self._look()
            if not self._waiting():
                return
            # Why: you install the app in a minute or two, or come back to it much later.
            fast = self._clock.now() - since < look_fast_for
            await self._clock.sleep_until(self._clock.now() + (look_every if fast else look_slower))

    async def _look(self) -> None:
        if self._look_lock.locked():
            return
        async with self._look_lock:
            await self._look_once()

    async def _ask(
        self, link: _Link
    ) -> tuple[
        _Link, int | None, _Repository | None, _Repository | Literal["exists", "refused"] | None
    ]:
        token = await self._token()
        installation = await self._installation(token, link.user)
        found = await self._repository(token, link.login)
        known = owner_of(self._site, await self.where() or "")
        key = installation or 0
        if found is not None or known is not None or key in self._tried:
            return link, installation, found, None
        self._tried.add(key)
        made = await self._create(token)
        if isinstance(made, _Repository):
            link = link.model_copy(update={"repository": made.id, "created": True})
            self._link = link
            await self._keep(link=True)
            log.info("Ito made a private repository for memory")
            if installation is not None:
                found = await self._repository(token, link.login)
        return link, installation, found, made

    async def _look_once(self) -> None:
        link = self._link
        if link is None or link.on:
            return
        self._looked_at = self._clock.now()
        try:
            link, installation, found, made = await self._ask(link)
        except _GitHubError as failed:
            if failed.signed_out:
                await self._stop(failed.reason, reconnect)
            else:
                log.info("GitHub couldn't be asked about memory's backup: %s", failed.reason)
            return
        if found is not None and not found.private:
            await self._stop(
                f"{found.full_name} is public, and memory only goes to a private repository.",
                f"Make {found.full_name} private on GitHub, under Settings, Danger Zone. Ito "
                "carries on by itself.",
            )
            return
        if self._trouble is not None:
            self._trouble = None
            await self._issues.report("memory:backup", None)
        if found is not None and installation is not None:
            await self._become_on()
            return
        made_id = made.id if isinstance(made, _Repository) else None
        chosen = found.id if found is not None else made_id or link.repository
        self._link = link = link.model_copy(update={"repository": chosen})
        previous = self._install
        self._install = _Install(
            url=self._install_url(link, chosen, installation),
            chosen=installation is None and chosen is not None,
            may_be_missing=made == "refused"
            or (previous is not None and previous.may_be_missing and chosen is None),
        )
        await self._keep(link=True)

    async def _become_on(self) -> None:
        link = self._link
        if link is None:
            return
        url = self._push_url(link)
        found = await self.where()
        owner = None if found is None else owner_of(self._site, found)
        if found is not None and found != url and (owner or "").lower() != link.login.lower():
            await self._stop(
                f"Memory already backs up to {without_credentials(found)}, so Ito left it there.",
                f"Remove it on the server with git remote remove {remote}, in thread/ in Ito's "
                "home, then connect GitHub again in Settings, Memory.",
            )
            return
        self._link = link.model_copy(update={"on": True})
        self._install = None
        await self._keep(link=True)
        await self.set(url)
        log.info("Memory backs up to GitHub through Ito Memory", extra={"login": link.login})
        await self.push()

    async def _access(self) -> dict[str, str]:
        link = self._link
        if link is None or not link.on:
            return {}
        token = await self._token()
        proof = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        reached = urlsplit(self._site)
        # Why: git gets the token from its environment, for GitHub alone: never on a command
        # line or in the thread's config, with no credential helper or prompt to fall back to.
        return {
            "GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": f"http.{reached.scheme}://{reached.netloc}/.extraHeader",
            "GIT_CONFIG_VALUE_0": f"Authorization: Basic {proof}",
            "GIT_CONFIG_KEY_1": "credential.helper",
            "GIT_CONFIG_VALUE_1": "",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
        }

    async def _has_commits(self) -> bool:
        head = await self._thread.git("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        return bool(head.strip())

    async def _succeeds(self, *args: str) -> bool:
        try:
            await self._thread.git(*args)
        except GitError:
            return False
        return True

    async def _catch_up(self, access: dict[str, str]) -> bool:
        await self._thread.git("fetch", "--quiet", remote, env=access)
        theirs = f"refs/remotes/{remote}/main"
        if not await self._succeeds("rev-parse", "--verify", "--quiet", theirs):
            return False
        before = (
            await self._thread.git("rev-parse", "--verify", "--quiet", "HEAD", check=False)
        ).strip()
        if not before:
            await self._thread.git("reset", "--quiet", "--hard", theirs)
            changed = await self._thread.git("ls-files")
        elif await self._succeeds("merge-base", "--is-ancestor", theirs, "HEAD"):
            return False
        elif await self._succeeds("merge", "--ff-only", "--quiet", theirs):
            changed = await self._thread.git("diff", "--name-only", "--no-renames", before, "HEAD")
        else:
            message = "Memory changed both here and on the remote."
            raise GitError(message)
        if self.caught_up is not None:
            self.caught_up([path for path in changed.splitlines() if path.endswith(".md")])
        return True

    def _trouble_of(self, failure: str) -> tuple[str, str]:
        link = self._link
        on = link is not None and link.on
        place = f"{link.login}/{repository}" if link is not None and on else "the backup remote"
        fix = (
            reconnect
            if on
            else f"Check this machine's git credentials can push to {place}, or back up through "
            "GitHub in Settings, Memory, instead."
        )
        if re.search(r"not found|does not appear to be a git repository", failure, re.IGNORECASE):
            return f"GitHub can't find {place}, or Ito can't reach it.", fix
        refused = (
            r"could not read Username|terminal prompts disabled|Authentication failed|"
            r"Invalid username or password|Permission to \S+ denied|access denied|error: 40[13]"
        )
        if re.search(refused, failure, re.IGNORECASE):
            return f"GitHub refused the push to {place}.", fix
        if re.search(r"changed both here and on the remote|\[rejected\]|non-fast-forward", failure):
            reason = (
                f"Memory here and {place} have both changed since they last matched, and Ito "
                "never pushes over changes."
            )
            merge = (
                f"Merge them by hand on the server with git pull {remote} main, in thread/ in "
                "Ito's home. Ito then pushes again by itself."
            )
            return reason, merge
        return f"The last push failed: {_first_line(failure)}", fix

    def soon(self) -> None:
        self._changed.set()

    async def push(self) -> None:
        async with self._push_lock:
            await self._push_once()

    async def _push_once(self) -> None:
        if await self.where() is None:
            return
        try:
            access = await self._access()
            if not await self._has_commits():
                await self._catch_up(access)
            else:
                try:
                    await self._thread.git("push", "--quiet", remote, "HEAD:main", env=access)
                except GitError as failed:
                    if not re.search(r"\[rejected\]|non-fast-forward|fetch first", str(failed)):
                        raise
                    # Why: the repository has history this server hasn't: fast-forward to it,
                    # then push again. Never merge, never force.
                    await self._catch_up(access)
                    await self._thread.git("push", "--quiet", remote, "HEAD:main", env=access)
        except _GitHubError as failed:
            await self._stop(failed.reason, reconnect)
            return
        except GitError as failed:
            await self._stop(*self._trouble_of(str(failed)))
            return
        self._trouble = None
        await self._issues.report("memory:backup", None)
        self._pushed_at = self._clock.now()
        await self._keep(pushed=True)

    async def pull(self) -> str:
        if await self.where() is None:
            return "There's no backup: connect GitHub in Settings, or ito memory backup URL."
        try:
            pulled = await self._catch_up(await self._access())
        except _GitHubError as failed:
            return failed.reason
        except GitError as failed:
            return self._trouble_of(str(failed))[0]
        return "Memory caught up with its backup." if pulled else "Memory is up to date."

    async def push_forever(self) -> None:
        while True:
            self._changed.clear()
            hour = asyncio.ensure_future(self._clock.sleep_until(self._clock.now() + push_every))
            changed = asyncio.ensure_future(self._changed.wait())
            await asyncio.wait({hour, changed}, return_when=asyncio.FIRST_COMPLETED)
            for pending in (hour, changed):
                pending.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pending
            if changed.done() and not changed.cancelled():
                # Why: a turn often changes several pages; one push carries them all.
                await self._clock.sleep_until(self._clock.now() + push_after_change)
            await self.push()
