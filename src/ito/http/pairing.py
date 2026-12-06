import secrets
from collections import deque
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Request, status
from pydantic import Field
from sqlalchemy import Connection, delete, insert, select, update

from ito.core.clock import Clock
from ito.core.models import Model
from ito.core.problems import PairingCodeRejectedError, SlowDownError
from ito.http import auth
from ito.http.deps import StoreDep
from ito.http.problems import problems
from ito.http.tables import pairing_codes
from ito.store.database import Tx

router = APIRouter(tags=["connecting"])

alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
code_length = 8
code_lifetime = timedelta(minutes=5)
# Why: a code is guessable only by trying; after a few wrong ones in a minute, every try waits.
wrong_allowed = 5
wrong_window = timedelta(minutes=1)


class Pair(Model):
    """A pairing code from `ito pair`, and what to call this device."""

    code: Annotated[
        str,
        Field(pattern=r"^[2-9A-HJ-NP-Za-hj-np-z]{4}-?[2-9A-HJ-NP-Za-hj-np-z]{4}$"),
    ]
    device_name: Annotated[str, Field(min_length=1, max_length=80)]


class PairResult(Model):
    """This device's own token: keep it, as the server keeps only its hash."""

    token: str


def new_code() -> str:
    return "".join(secrets.choice(alphabet) for _ in range(code_length))


def shown(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def _plain(code: str) -> str:
    return code.replace("-", "").upper()


def offer(tx: Tx, code: str) -> None:
    tx.execute(delete(pairing_codes).where(pairing_codes.c.expires_at < tx.now))
    hash_ = auth.hashed(_plain(code))
    tx.execute(insert(pairing_codes).values(hash=hash_, expires_at=tx.now + code_lifetime))


def paired(connection: Connection, code: str) -> tuple[datetime, str | None] | None:
    row = connection.execute(
        select(pairing_codes).where(pairing_codes.c.hash == auth.hashed(_plain(code)))
    ).first()
    return None if row is None else (row.expires_at, row.device_name)


def withdraw(tx: Tx, code: str) -> None:
    tx.execute(delete(pairing_codes).where(pairing_codes.c.hash == auth.hashed(_plain(code))))


def _use(tx: Tx, code: str, device: str, token: str) -> bool:
    hash_ = auth.hashed(_plain(code))
    row = tx.execute(select(pairing_codes).where(pairing_codes.c.hash == hash_)).first()
    if row is None or row.device_name is not None or row.expires_at <= tx.now:
        return False
    tx.execute(
        update(pairing_codes).where(pairing_codes.c.hash == hash_).values(device_name=device)
    )
    auth.add(tx, token, device)
    return True


class Gate:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._wrong: deque[datetime] = deque()

    def check(self) -> None:
        now = self._clock.now()
        while self._wrong and now - self._wrong[0] > wrong_window:
            self._wrong.popleft()
        if len(self._wrong) >= wrong_allowed:
            message = "Too many wrong codes: wait a minute, then run ito pair for a new one."
            raise SlowDownError(message)

    def refuse(self) -> None:
        self._wrong.append(self._clock.now())


@router.post(
    "/v1/pair", status_code=status.HTTP_201_CREATED, responses=problems(400, 401, 422, 429)
)
async def pair(given: Pair, db: StoreDep, request: Request) -> PairResult:
    """Exchange a pairing code for this device's token.

    The code comes from the QR code `ito pair` shows, which holds `ito://pair?address=…&code=…`.
    A code works once, for five minutes. The token is this device's alone. A wrong, used or
    expired code is refused, and repeated wrong codes are slowed down.
    """
    gate: Gate = request.app.state.pairing
    gate.check()
    token: str = request.app.state.new_token()
    if not await db.write(_use, given.code, given.device_name.strip(), token):
        gate.refuse()
        message = "That pairing code didn't work: it's wrong, used or expired."
        raise PairingCodeRejectedError(message, "Run ito pair on the server for a new code.")
    return PairResult(token=token)
