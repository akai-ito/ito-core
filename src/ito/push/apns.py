import json
import time
from pathlib import Path
from typing import Literal

import httpx
import jwt
from pydantic import JsonValue

from ito.core.models import Model
from ito.push.models import Environment

hosts = {
    Environment.PRODUCTION: "https://api.push.apple.com",
    Environment.SANDBOX: "https://api.sandbox.push.apple.com",
}
# Why: Apple wants a provider token renewed at most hourly and at least every 20 minutes or so.
token_lifetime = 20 * 60
ok_status = 200
# Why: Apple answers 410 for a token that's no longer valid, such as after the app was removed.
gone_status = 410


class PushKey(Model):
    key: str
    key_id: str
    team_id: str
    bundle_id: str


class RefusedError(Exception):
    def __init__(self, reason: str, *, refused: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.refused = refused


def load_key(home: Path) -> PushKey | None:
    saved = home / "push.json"
    if not saved.exists():
        return None
    return PushKey.model_validate_json(saved.read_text())


def save_key(home: Path, key_file: Path, key_id: str, team_id: str, bundle_id: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    pem = key_file.read_text()
    saved = home / "push.json"
    saved.write_text(
        PushKey(key=pem, key_id=key_id, team_id=team_id, bundle_id=bundle_id).model_dump_json()
    )
    saved.chmod(0o600)


class Apns:
    def __init__(self, key: PushKey | None, hosts_by: dict[Environment, str] = hosts) -> None:
        self.key = key
        self._hosts = hosts_by
        self._token: tuple[str, float] | None = None
        self._client = httpx.AsyncClient(http2=True, timeout=10.0)

    def _provider_token(self, key: PushKey) -> str:
        now = time.time()
        if self._token is not None and now - self._token[1] < token_lifetime:
            return self._token[0]
        made = jwt.encode(
            {"iss": key.team_id, "iat": int(now)},
            key.key,
            algorithm="ES256",
            headers={"kid": key.key_id},
        )
        self._token = (made, now)
        return made

    async def send(
        self, token: str, environment: Environment, envelope: dict[str, JsonValue], expires: int
    ) -> Literal["sent", "gone"]:
        key = self.key
        if key is None:
            raise RefusedError("This server has no Apple push key.", refused=True)
        try:
            answer = await self._client.post(
                f"{self._hosts[environment]}/3/device/{token}",
                content=json.dumps(envelope),
                headers={
                    "authorization": f"bearer {self._provider_token(key)}",
                    "apns-topic": key.bundle_id,
                    "apns-push-type": "alert",
                    "apns-priority": "10",
                    "apns-expiration": str(expires),
                },
            )
        except httpx.HTTPError as failed:
            raise RefusedError(f"Apple couldn't be reached: {failed}", refused=False) from failed
        if answer.status_code == ok_status:
            return "sent"
        if answer.status_code == gone_status:
            return "gone"
        try:
            reason = str(answer.json().get("reason", answer.text))
        except ValueError:
            reason = answer.text
        raise RefusedError(f"Apple said {answer.status_code}: {reason}", refused=True)

    async def close(self) -> None:
        await self._client.aclose()
