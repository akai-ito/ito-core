"""GitHub as Ito Memory sees it, in a test.

The device flow with expiring, renewable tokens; the app's installation on one account;
repositories it can see only once installed on them; and git over HTTP, served by git itself.
"""

import asyncio
import base64
import os
import subprocess
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


class FakeRepository:
    def __init__(self, id_: int, folder: Path, *, private: bool) -> None:
        self.id = id_
        self.folder = folder
        self.private = private

    def seed(self, path: str, text: str, what: str) -> None:
        """Commit a file to main, as another machine pushing to the repository would."""
        work = self.folder.with_suffix(".work")
        subprocess.run(["git", "clone", "--quiet", str(self.folder), str(work)], check=True)
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text(text)
        steps = [
            ["checkout", "--quiet", "-B", "main"],
            ["add", "--", path],
            ["-c", "user.name=Mira", "-c", "user.email=mira@example.com", "commit", "-qm", what],
            ["push", "--quiet", "origin", "main"],
        ]
        # Why: a fixed time, so the commit's id is the same every run.
        when = "2026-12-01T09:00:00+00:00"
        dated = os.environ | {"GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        for step in steps:
            subprocess.run(["git", "-C", str(work), *step], check=True, env=dated)

    def log(self) -> list[str]:
        """List the subjects of what was pushed to main, newest first."""
        shown = subprocess.run(
            ["git", "-C", str(self.folder), "log", "--format=%s", "main"],
            capture_output=True,
            text=True,
            check=False,
        )
        return shown.stdout.splitlines()


class FakeGitHub:
    login = "octo-person"
    user_id = 4242

    def __init__(self, root: Path, *, create_needs_install: bool = False) -> None:
        self.root = root
        self.create_needs_install = create_needs_install
        self.expires_in = 28_800
        self.approved = False
        self.installation_id = 77
        self.installed: list[str] | None = None
        self.repositories: dict[str, FakeRepository] = {}
        self.access: set[str] = set()
        self.refresh: set[str] = set()
        self.issued = 0
        self.refreshes = 0
        self.app = Starlette(
            routes=[
                Route("/login/device/code", self._code, methods=["POST"]),
                Route("/login/oauth/access_token", self._token, methods=["POST"]),
                Route("/user", self._user),
                Route("/user/installations", self._installations),
                Route("/user/repos", self._create, methods=["POST"]),
                Route("/repos/{owner}/{name}", self._repository),
                Route("/{owner}/{name}/info/refs", self._git),
                Route("/{owner}/{name}/git-upload-pack", self._git, methods=["POST"]),
                Route("/{owner}/{name}/git-receive-pack", self._git, methods=["POST"]),
            ]
        )

    def install(self, *names: str) -> None:
        self.installed = list(names)

    def add_repository(self, name: str, *, private: bool = True) -> FakeRepository:
        folder = self.root / self.login / f"{name}.git"
        folder.mkdir(parents=True)
        subprocess.run(
            ["git", "init", "--quiet", "--bare", "--initial-branch=main", str(folder)], check=True
        )
        made = FakeRepository(9000 + len(self.repositories), folder, private=private)
        self.repositories[name] = made
        return made

    def _covers(self, name: str) -> bool:
        return self.installed is not None and name in self.installed

    async def _code(self, request: Request) -> Response:
        del request
        return JSONResponse(
            {
                "device_code": "device-1",
                "user_code": "WDJB-MJHT",
                "verification_uri": "https://github.example/login/device",
                "expires_in": 900,
                "interval": 1,
            }
        )

    def _pair(self) -> dict[str, object]:
        self.issued += 1
        access, refresh = f"ghu_fake_{self.issued}", f"ghr_fake_{self.issued}"
        self.access.add(access)
        self.refresh.add(refresh)
        return {
            "access_token": access,
            "token_type": "bearer",
            "expires_in": self.expires_in,
            "refresh_token": refresh,
        }

    async def _token(self, request: Request) -> Response:
        form = await request.form()
        if form.get("grant_type") == "refresh_token":
            used = str(form.get("refresh_token"))
            if used not in self.refresh:
                return JSONResponse({"error": "bad_refresh_token"})
            # Why: GitHub retires the pair a renewal used.
            self.refresh.discard(used)
            self.access.discard(used.replace("ghr_", "ghu_"))
            self.refreshes += 1
            return JSONResponse(self._pair())
        if form.get("device_code") != "device-1" or not self.approved:
            return JSONResponse({"error": "authorization_pending"})
        return JSONResponse(self._pair())

    def _signed_in(self, request: Request) -> bool:
        bearer = request.headers.get("authorization", "").removeprefix("Bearer ")
        return bearer in self.access

    def _body(self, name: str, repository: FakeRepository) -> dict[str, object]:
        return {
            "id": repository.id,
            "name": name,
            "full_name": f"{self.login}/{name}",
            "private": repository.private,
        }

    async def _user(self, request: Request) -> Response:
        if not self._signed_in(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        return JSONResponse({"id": self.user_id, "login": self.login})

    async def _installations(self, request: Request) -> Response:
        if not self._signed_in(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        found = (
            []
            if self.installed is None
            else [
                {
                    "id": self.installation_id,
                    "account": {"id": self.user_id, "login": self.login},
                    "app_slug": "ito-memory",
                }
            ]
        )
        return JSONResponse({"total_count": len(found), "installations": found})

    async def _repository(self, request: Request) -> Response:
        if not self._signed_in(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        name = request.path_params["name"]
        found = self.repositories.get(name)
        if request.path_params["owner"] != self.login or found is None:
            return JSONResponse({"message": "Not Found"}, status_code=404)
        if found.private and not self._covers(name):
            return JSONResponse({"message": "Not Found"}, status_code=404)
        return JSONResponse(self._body(name, found))

    async def _create(self, request: Request) -> Response:
        if not self._signed_in(request):
            return JSONResponse({"message": "Bad credentials"}, status_code=401)
        name = str((await request.json())["name"])
        if self.installed is None and self.create_needs_install:
            return JSONResponse(
                {"message": "Resource not accessible by integration"}, status_code=403
            )
        if name in self.repositories:
            return JSONResponse({"message": "Repository creation failed."}, status_code=422)
        made = self.add_repository(name)
        if self.installed is not None:
            self.installed.append(name)
        return JSONResponse(self._body(name, made), status_code=201)

    async def _git(self, request: Request) -> Response:
        scheme, _, encoded = request.headers.get("authorization", "").partition(" ")
        token = base64.b64decode(encoded).decode().partition(":")[2] if encoded else ""
        if scheme.lower() != "basic" or token not in self.access:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="GitHub"'})
        name = request.path_params["name"].removesuffix(".git")
        if name not in self.repositories or not self._covers(name):
            return Response("Repository not found.", status_code=404)
        body = await request.body()
        environment = {
            "GIT_PROJECT_ROOT": str(self.root),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": request.url.path,
            "QUERY_STRING": request.url.query,
            "REQUEST_METHOD": request.method,
            "CONTENT_TYPE": request.headers.get("content-type", ""),
            "CONTENT_LENGTH": str(len(body)),
            "REMOTE_USER": "x-access-token",
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin",
        }
        if encoding := request.headers.get("content-encoding"):
            environment["HTTP_CONTENT_ENCODING"] = encoding
        backend = await asyncio.create_subprocess_exec(
            "git",
            "http-backend",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=environment,
        )
        output, _ = await backend.communicate(body)
        head, _, rest = output.partition(b"\r\n\r\n")
        headers: dict[str, str] = {}
        status = 200
        for line in head.decode().split("\r\n"):
            key, _, value = line.partition(":")
            if key.lower() == "status":
                status = int(value.strip().split(" ", 1)[0])
            elif key:
                headers[key] = value.strip()
        return Response(rest, status_code=status, headers=headers)
