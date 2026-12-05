"""A stand-in for Apple's push service: it takes every notification and keeps it."""

import asyncio
import json
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from ito.push.apns import PushKey


def fake_key() -> PushKey:
    private = ec.generate_private_key(ec.SECP256R1())
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return PushKey(key=pem, key_id="KEY0000001", team_id="TEAM000001", bundle_id="app.ito.example")


class FakeApple:
    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.arrived = asyncio.Event()
        self.refuse: str | None = None
        self.app = Starlette(routes=[Route("/3/device/{token}", self._take, methods=["POST"])])

    async def _take(self, request: Request) -> Response:
        if self.refuse is not None:
            return JSONResponse({"reason": self.refuse}, status_code=400)
        body = json.loads(await request.body())
        self.received.append(
            {
                "token": request.path_params["token"],
                "topic": request.headers.get("apns-topic"),
                "body": body,
            }
        )
        self.arrived.set()
        return Response(status_code=200)
