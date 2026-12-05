from enum import StrEnum
from typing import ClassVar

from ito.core.models import Model


class ProblemCode(StrEnum):
    """What went wrong, for the app to switch on. Apps must accept codes they don't know yet."""

    TOKEN_MISSING = "token_missing"
    TOKEN_REJECTED = "token_rejected"
    PAIRING_CODE_REJECTED = "pairing_code_rejected"
    SLOW_DOWN = "slow_down"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    CONFLICT = "conflict"
    BAD_REQUEST = "bad_request"
    INVALID = "invalid"
    TOO_LARGE = "too_large"
    UPSTREAM = "upstream"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class Problem(Model):
    """What went wrong, as `application/problem+json` (RFC 9457)."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    code: ProblemCode


class ItoError(Exception):
    status: ClassVar[int] = 500
    code: ClassVar[ProblemCode] = ProblemCode.INTERNAL

    def __init__(self, title: str, detail: str | None = None) -> None:
        super().__init__(title)
        self.title = title
        self.detail = detail

    def problem(self) -> Problem:
        return Problem(title=self.title, status=self.status, detail=self.detail, code=self.code)


class MissingTokenError(ItoError):
    status = 401
    code = ProblemCode.TOKEN_MISSING


class RejectedTokenError(ItoError):
    status = 401
    code = ProblemCode.TOKEN_REJECTED


class NotFoundError(ItoError):
    status = 404
    code = ProblemCode.NOT_FOUND


class PairingCodeRejectedError(ItoError):
    status = 401
    code = ProblemCode.PAIRING_CODE_REJECTED


class SlowDownError(ItoError):
    status = 429
    code = ProblemCode.SLOW_DOWN


class ConflictError(ItoError):
    status = 409
    code = ProblemCode.CONFLICT


class InvalidError(ItoError):
    status = 422
    code = ProblemCode.INVALID


class UpstreamError(ItoError):
    status = 502
    code = ProblemCode.UPSTREAM


class UnavailableError(ItoError):
    status = 503
    code = ProblemCode.UNAVAILABLE
