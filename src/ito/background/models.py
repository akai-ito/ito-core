from typing import Literal

from ito.core.models import Model, Moment


class Pause(Model):
    """Kumo's model reached its plan's usage limit: background work waits until `until`.

    `known` says whether the provider said when the limit resets; when it didn't, Kumo looks again
    after an hour. Kumo catches up once, after.
    """

    since: Moment
    until: Moment
    known: bool


class PauseChange(Model):
    id: int
    at: Moment
    kind: Literal["pause"] = "pause"
    op: Literal["put"] = "put"
    key: Literal["pause"] = "pause"
    value: Pause | None
