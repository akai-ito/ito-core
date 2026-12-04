"""Errors as RFC 9457 Problem Details, with Ito's own stable `code` for the app to switch on."""

from typing import ClassVar

from ito.core.models import Model


class Problem(Model):
    """What went wrong, as `application/problem+json`."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    code: str


class ItoError(Exception):
    """A failure the app should hear about; each kind has its HTTP status and stable code."""

    status: ClassVar[int] = 500
    code: ClassVar[str] = "internal"

    def __init__(self, title: str, detail: str | None = None) -> None:
        super().__init__(title)
        self.title = title
        self.detail = detail

    def problem(self) -> Problem:
        return Problem(title=self.title, status=self.status, detail=self.detail, code=self.code)


class MissingTokenError(ItoError):
    status = 401
    code = "token_missing"


class RejectedTokenError(ItoError):
    status = 401
    code = "token_rejected"


class NotFoundError(ItoError):
    status = 404
    code = "not_found"


class InvalidError(ItoError):
    status = 422
    code = "invalid"


class UnavailableError(ItoError):
    status = 503
    code = "unavailable"
