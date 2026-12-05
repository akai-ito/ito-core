import asyncio
import os
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path

from ito.core.clock import Clock
from ito.core.models import Model

# Why: git on a local folder answers in milliseconds; this only stops a stuck one holding memory.
git_deadline = 30.0
# Why: whole commit ids; a shortened one can read as a word to a spell checker, and is ambiguous.
version_length = 40


class Version(Model):
    version: str
    at: datetime
    what: str


class Commit(Model):
    version: str
    at: datetime
    what: str
    paths: tuple[str, ...]


class GitError(Exception): ...


# Why: memory is a git repository of Markdown, so every change has a version, a reason and a
# way back, and a copy can live anywhere git can push.
class Thread:
    def __init__(self, folder: Path, clock: Clock) -> None:
        self.folder = folder
        self._clock = clock
        self._env = os.environ | {
            "GIT_AUTHOR_NAME": "Kumo",
            "GIT_AUTHOR_EMAIL": "kumo@ito.local",
            "GIT_COMMITTER_NAME": "Kumo",
            "GIT_COMMITTER_EMAIL": "kumo@ito.local",
            "GIT_TERMINAL_PROMPT": "0",
        }
        self.committed: Callable[[], None] | None = None

    async def git(
        self,
        *args: str,
        check: bool = True,
        stdin: bytes | None = None,
        env: Mapping[str, str] | None = None,
    ) -> str:
        process = await asyncio.create_subprocess_exec(
            "git",
            "-C",
            str(self.folder),
            *args,
            stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._env | dict(env or {}),
        )
        try:
            async with asyncio.timeout(git_deadline):
                out, err = await process.communicate(stdin)
        except TimeoutError:
            process.kill()
            await process.wait()
            message = f"git {args[0]} took too long"
            raise GitError(message) from None
        if check and process.returncode != 0:
            raise GitError(err.decode(errors="replace").strip() or f"git {args[0]} failed")
        return out.decode(errors="replace")

    async def open(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        if not (self.folder / ".git").exists():
            await self.git("init", "-q", "-b", "main")

    async def read(self, path: str, version: str | None = None) -> str | None:
        if version is None:
            file = self.folder / path
            return file.read_text() if file.exists() else None
        shown = await self.git("show", f"{version}:{path}", check=False)
        return shown or None

    async def write(self, path: str, text: str, what: str) -> str:
        file = self.folder / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
        await self.git("add", "--", path)
        return await self._commit(what)

    async def remove(self, path: str, what: str) -> str:
        await self.git("rm", "-q", "--", path)
        return await self._commit(what)

    async def _commit(self, what: str) -> str:
        # Why: a version's time is Ito's clock, the same one every other time comes from.
        when = self._clock.now().isoformat()
        self._env |= {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        await self.git("commit", "-q", "--allow-empty", "-m", what)
        if self.committed is not None:
            self.committed()
        return (await self.git("rev-parse", "HEAD")).strip()[:version_length]

    async def version(self, path: str) -> str | None:
        found = await self.git("log", "-1", "--format=%H", "--", path, check=False)
        return found.strip()[:version_length] or None

    async def history(self, path: str, limit: int = 30) -> list[Version]:
        out = await self.git(
            "log", f"-{limit}", "--format=%H%x1f%aI%x1f%s", "--", path, check=False
        )
        versions: list[Version] = []
        for line in out.splitlines():
            commit, at, what = line.split("\x1f", 2)
            versions.append(
                Version(version=commit[:version_length], at=datetime.fromisoformat(at), what=what)
            )
        return versions

    async def log(self, limit: int = 50) -> list[Commit]:
        out = await self.git(
            "log", f"-{limit}", "--name-only", "--format=%x1e%H%x1f%aI%x1f%s", check=False
        )
        commits: list[Commit] = []
        for block in out.split("\x1e"):
            if not block.strip():
                continue
            head, _, rest = block.partition("\n")
            commit, at, what = head.split("\x1f", 2)
            paths = tuple(p for p in rest.splitlines() if p.endswith(".md"))
            commits.append(
                Commit(
                    version=commit[:version_length],
                    at=datetime.fromisoformat(at),
                    what=what,
                    paths=paths,
                )
            )
        return commits

    async def files(self) -> list[str]:
        out = await self.git("ls-files", "*.md", check=False)
        return sorted(out.splitlines())

    async def grep(self, words: list[str]) -> list[tuple[str, int, str]]:
        args = ["grep", "-n", "-i", "-F", "--no-color"]
        for word in words:
            args += ["-e", word]
        out = await self.git(*args, "--", "*.md", check=False)
        found: list[tuple[str, int, str]] = []
        for line in out.splitlines():
            path, number, text = line.split(":", 2)
            found.append((path, int(number), text))
        return found

    async def is_known(self, version: str) -> bool:
        out = await self.git("cat-file", "-t", version, check=False)
        return out.strip() == "commit"
