from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Mode(StrEnum):
    """In its sandbox, or with full access to the machine."""

    SANDBOXED = "sandboxed"
    FULL = "full"


class Access(Model):
    """How much of the machine Kumo can change. A change applies from Kumo's next turn."""

    mode: Annotated[Mode, Field(strict=False)]
    since: Moment | None = None


class AccessEdit(Model):
    """Apps ask for Face ID before turning full access on."""

    mode: Annotated[Mode, Field(strict=False)]


class AccessChange(Model):
    id: int
    at: Moment
    kind: Literal["access"] = "access"
    op: Literal["put"] = "put"
    key: Literal["access"] = "access"
    value: Access
