from datetime import datetime, timedelta

from ito.core.clock import Clock
from ito.core.models import Model, Moment
from ito.health.issues import Issues, Trouble
from ito.memory.thread import GitError, Thread

remote = "backup"
push_every = timedelta(hours=1)


class Backup(Model):
    """Where memory is backed up, when it last went, and what's wrong if it didn't."""

    remote: str | None
    pushed_at: Moment | None
    problem: str | None


# Why: memory is a git repository, so its backup is a push to a private remote the server's git
# can reach (set with ito memory backup), and a new machine starts from ito memory pull.
class Backups:
    def __init__(self, thread: Thread, clock: Clock, issues: Issues) -> None:
        self._thread = thread
        self._clock = clock
        self._issues = issues
        self._pushed: datetime | None = None
        self._problem: str | None = None

    async def where(self) -> str | None:
        found = await self._thread.git("remote", "get-url", remote, check=False)
        return found.strip() or None

    async def read(self) -> Backup:
        return Backup(remote=await self.where(), pushed_at=self._pushed, problem=self._problem)

    async def set(self, url: str) -> None:
        if await self.where() is None:
            await self._thread.git("remote", "add", remote, url)
        else:
            await self._thread.git("remote", "set-url", remote, url)

    async def push(self) -> None:
        if await self.where() is None:
            return
        try:
            await self._thread.git("push", "--quiet", remote, "HEAD:main")
        except GitError as failed:
            self._problem = str(failed)
            await self._issues.report(
                "memory:backup",
                Trouble(
                    area="memory",
                    title="Memory isn't backed up",
                    detail=f"Memory is on this server only until this is fixed. {failed}",
                    fix="On the server, check ito memory backup's remote and its credentials.",
                ),
            )
            return
        self._pushed, self._problem = self._clock.now(), None
        await self._issues.report("memory:backup", None)

    async def pull(self) -> str:
        if await self.where() is None:
            return "There's no backup remote: set one with ito memory backup URL."
        await self._thread.git("pull", "--quiet", "--ff-only", remote, "main")
        return "Memory is up to date with its backup."

    async def push_forever(self) -> None:
        while True:
            await self._clock.sleep_until(self._clock.now() + push_every)
            await self.push()
