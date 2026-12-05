from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class Issue(Model):
    """Something wrong that needs you, with what to do about it. It goes once it's fixed."""

    id: str
    area: Annotated[str, Field(examples=["kumo", "mail", "notifications", "places"])]
    title: str
    detail: str
    fix: str
    since: Moment


class IssuesRead(Model):
    issues: tuple[Issue, ...]
    cursor: int


class IssuePut(Model):
    id: int
    at: Moment
    kind: Literal["issue"] = "issue"
    op: Literal["put"] = "put"
    key: str
    value: Issue


class IssueDelete(Model):
    id: int
    at: Moment
    kind: Literal["issue"] = "issue"
    op: Literal["delete"] = "delete"
    key: str


type IssueChange = Annotated[IssuePut | IssueDelete, Field(discriminator="op")]
