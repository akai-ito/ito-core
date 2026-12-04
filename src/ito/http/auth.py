import hashlib
import secrets
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection, insert, select

from ito.core.problems import MissingTokenError, RejectedTokenError
from ito.http.deps import StoreDep
from ito.http.tables import tokens
from ito.store.database import Tx

_bearer = HTTPBearer(auto_error=False, description="The token `ito token new` printed.")


def new_token() -> str:
    return "ito_" + secrets.token_urlsafe(32)


def hashed(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def add(tx: Tx, token: str, name: str) -> None:
    tx.execute(insert(tokens).values(hash=hashed(token), name=name, created_at=tx.now))


def known(connection: Connection, hash_: str) -> bool:
    return (
        connection.execute(select(tokens.c.hash).where(tokens.c.hash == hash_)).first() is not None
    )


async def _authorize(
    db: StoreDep, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> None:
    if credentials is None:
        raise MissingTokenError(
            "This server needs a token.",
            "Send Authorization: Bearer <token>; ito token new makes one.",
        )
    # Why: looked up by its hash, so the token is never stored and no secret is compared
    # character by character.
    if not await db.read(known, hashed(credentials.credentials)):
        raise RejectedTokenError(
            "The server didn't accept this token.", "Use the token ito token new printed."
        )


Authorized = Depends(_authorize)
