"""Ways to recognise a change in the stream, for `Following.until`."""

from collections.abc import Callable
from typing import Any

type Change = dict[str, Any]


def turn_ended(change: Change) -> bool:
    return change["kind"] == "turn" and change["value"]["state"] == "ended"


def is_kind(kind: str, op: str = "put") -> Callable[[Change], bool]:
    def matches(change: Change) -> bool:
        return change["kind"] == kind and change.get("op") == op

    return matches
