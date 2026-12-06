import json
from datetime import datetime, timedelta
from typing import cast

import httpx

from ito.core.clock import Clock
from ito.core.models import Model

# Why: the provider's sign-in server answers in seconds; a stuck one is treated as down.
deadline = 30.0
renew_early = timedelta(minutes=1)


class DeviceFlowError(Exception):
    def __init__(self, reason: str, *, refused: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.refused = refused


class DeviceCode(Model):
    """A code to approve on the provider's site, on any device, before it runs out."""

    code: str
    url: str
    expires_at: datetime
    device_code: str
    interval: float


class Token(Model):
    access: str
    refresh: str | None = None
    expires_at: datetime | None = None

    def stored(self) -> str:
        return self.model_dump_json()

    @classmethod
    def read(cls, text: str) -> Token:
        return cls.model_validate_json(text, strict=False)


class DeviceFlow(Model):
    """OAuth's device flow: show a code, the person approves it, a token comes back."""

    device_url: str
    token_url: str
    client_id: str
    scope: str | None = None


async def _post(url: str, fields: dict[str, str]) -> dict[str, object]:
    try:
        async with httpx.AsyncClient(timeout=deadline) as client:
            answer = await client.post(url, data=fields, headers={"Accept": "application/json"})
    except httpx.HTTPError as failed:
        message = f"{httpx.URL(url).host} couldn't be reached: {failed}"
        raise DeviceFlowError(message) from None
    try:
        found: object = answer.json()
    except json.JSONDecodeError:
        message = f"{httpx.URL(url).host} answered {answer.status_code}."
        raise DeviceFlowError(message) from None
    if not isinstance(found, dict):
        message = f"{httpx.URL(url).host} answered {answer.status_code}."
        raise DeviceFlowError(message)
    return {str(k): v for k, v in cast("dict[object, object]", found).items()}


def _reason(answer: dict[str, object], fallback: str) -> str:
    for key in ("error_description", "error"):
        value = answer.get(key)
        if isinstance(value, str) and value:
            return value
    return fallback


def _seconds(value: object, fallback: float) -> float:
    return float(value) if isinstance(value, int | float) and value > 0 else fallback


async def start(flow: DeviceFlow, now: datetime) -> DeviceCode:
    fields = {"client_id": flow.client_id} | ({"scope": flow.scope} if flow.scope else {})
    answer = await _post(flow.device_url, fields)
    code, url, device = (
        answer.get("user_code"),
        answer.get("verification_uri"),
        answer.get("device_code"),
    )
    if not isinstance(code, str) or not isinstance(url, str) or not isinstance(device, str):
        raise DeviceFlowError(_reason(answer, "The provider didn't give a code."))
    return DeviceCode(
        code=code,
        url=url,
        expires_at=now + timedelta(seconds=_seconds(answer.get("expires_in"), 900)),
        device_code=device,
        interval=_seconds(answer.get("interval"), 5),
    )


def _token(answer: dict[str, object], now: datetime, refresh: str | None = None) -> Token | None:
    access = answer.get("access_token")
    if not isinstance(access, str) or not access:
        return None
    given = answer.get("refresh_token")
    kept = given if isinstance(given, str) and given else refresh
    expires = answer.get("expires_in")
    return Token(
        access=access,
        refresh=kept,
        expires_at=now + timedelta(seconds=_seconds(expires, 3600)) if kept else None,
    )


async def wait(flow: DeviceFlow, device: DeviceCode, clock: Clock) -> Token:
    interval = device.interval
    while True:
        await clock.sleep_until(clock.now() + timedelta(seconds=interval))
        if clock.now() >= device.expires_at:
            message = "The code ran out before it was approved."
            raise DeviceFlowError(message)
        fields = {
            "client_id": flow.client_id,
            "device_code": device.device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        }
        try:
            answer = await _post(flow.token_url, fields)
        except DeviceFlowError:
            continue
        if (token := _token(answer, clock.now())) is not None:
            return token
        error = answer.get("error")
        if error == "authorization_pending":
            continue
        if error == "slow_down":
            interval += 5
            continue
        raise DeviceFlowError(_reason(answer, "The sign-in ended."), refused=True)


async def renew(flow: DeviceFlow, token: Token, now: datetime) -> Token:
    if token.refresh is None:
        message = "The sign-in can't be renewed: sign in again."
        raise DeviceFlowError(message, refused=True)
    fields = {
        "client_id": flow.client_id,
        "grant_type": "refresh_token",
        "refresh_token": token.refresh,
    }
    if flow.scope:
        fields["scope"] = flow.scope
    answer = await _post(flow.token_url, fields)
    renewed = _token(answer, now, token.refresh)
    if renewed is None:
        raise DeviceFlowError(
            _reason(answer, "The provider didn't renew the sign-in."), refused=True
        )
    return renewed


def fresh(token: Token, now: datetime) -> bool:
    return token.expires_at is None or token.expires_at - renew_early > now
