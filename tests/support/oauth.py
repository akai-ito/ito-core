"""A stand-in for an OAuth provider's device flow: codes, approval and renewal, in memory."""

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route


class FakeSignIn:
    def __init__(self, prefix: str) -> None:
        self.prefix = prefix
        self.approved = False
        self.issued = 0
        self.app = Starlette(
            routes=[
                Route("/devicecode", self._code, methods=["POST"]),
                Route("/login/device/code", self._code, methods=["POST"]),
                Route("/token", self._token, methods=["POST"]),
                Route("/login/oauth/access_token", self._token, methods=["POST"]),
            ]
        )

    async def _code(self, request: Request) -> Response:
        del request
        return JSONResponse(
            {
                "device_code": "device-1",
                "user_code": "WDJB-MJHT",
                "verification_uri": "https://sign-in.example/device",
                "expires_in": 900,
                "interval": 1,
            }
        )

    def _pair(self) -> dict[str, object]:
        self.issued += 1
        return {
            "access_token": f"{self.prefix}-access-{self.issued}",
            "refresh_token": f"{self.prefix}-refresh-{self.issued}",
            "expires_in": 3600,
        }

    async def _token(self, request: Request) -> Response:
        form = await request.form()
        if form.get("grant_type") == "refresh_token":
            return JSONResponse(self._pair())
        if not self.approved:
            return JSONResponse({"error": "authorization_pending"}, status_code=400)
        return JSONResponse(self._pair())
