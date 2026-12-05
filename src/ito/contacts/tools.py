from collections.abc import Awaitable
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.contacts.contacts import Contacts
from ito.contacts.vcard import Change
from ito.core.problems import ItoError

Uid = Annotated[str, Field(description="The card's uid, from a search.")]
Reason = Annotated[str, Field(description="Why, in a line, for their Done list.")]
Listed = Annotated[list[str] | None, Field(description='With its label, such as "work: …".')]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, contacts: Contacts) -> None:
    @tools.tool()
    async def contacts_search(
        query: Annotated[str, Field(description="A name, email, phone or company.")] = "",
        duplicates: bool = False,
    ) -> str:
        """Search their iCloud Contacts, with each card's uid; with duplicates, look-alike cards."""
        return await _run(contacts.search(query, duplicates=duplicates))

    @tools.tool()
    async def contacts_read(uid: Uid) -> str:
        """Read one card whole: emails, phones, addresses, birthday, work, related and its page."""
        return await _run(contacts.read(uid))

    @tools.tool()
    async def contacts_add(
        name: Annotated[str, Field(description="Their full name, such as Clara Voss.")],
        reason: Reason,
        email: Listed = None,
        phone: Listed = None,
        address: Listed = None,
        birthday: Annotated[str | None, Field(description="1990-04-12, or --04-12.")] = None,
        organisation: str | None = None,
        job_title: str | None = None,
        related: Annotated[list[str] | None, Field(description='Such as "sister: Mira".')] = None,
        nickname: str | None = None,
        different: Annotated[bool, Field(description="Someone else with a card's name.")] = False,
    ) -> str:
        """Add someone to their Contacts, only with details you're sure are theirs.

        Search first: a card with the same email or phone is the same person, so update it.
        It's recorded in Done with Undo.
        """
        change = Change(
            add_email=tuple(email or ()),
            add_phone=tuple(phone or ()),
            add_address=tuple(address or ()),
            birthday=birthday,
            organisation=organisation,
            job_title=job_title,
            add_related=tuple(related or ()),
            nickname=nickname,
        )
        return await _run(contacts.add(name, change, reason, different=different))

    @tools.tool()
    async def contacts_update(
        uid: Uid,
        reason: Reason,
        name: str | None = None,
        email: Listed = None,
        remove_email: list[str] | None = None,
        phone: Listed = None,
        remove_phone: list[str] | None = None,
        address: Listed = None,
        birthday: str | None = None,
        organisation: str | None = None,
        job_title: str | None = None,
        related: list[str] | None = None,
        nickname: str | None = None,
        caught_up: Annotated[
            str | None, Field(description="The one line in its notes on when you last caught up.")
        ] = None,
    ) -> str:
        """Change someone's card, only what you're sure of. Recorded in Done with Undo."""
        change = Change(
            name=name,
            add_email=tuple(email or ()),
            remove_email=tuple(remove_email or ()),
            add_phone=tuple(phone or ()),
            remove_phone=tuple(remove_phone or ()),
            add_address=tuple(address or ()),
            birthday=birthday,
            organisation=organisation,
            job_title=job_title,
            add_related=tuple(related or ()),
            nickname=nickname,
            caught_up=caught_up,
        )
        return await _run(contacts.update(uid, change, reason))

    @tools.tool()
    async def contacts_merge(uid: list[str], reason: Reason) -> str:
        """Propose merging cards that are one person: it asks them once on the Desk."""
        return await _run(contacts.propose("contacts.merge", uid, reason))

    @tools.tool()
    async def contacts_delete(uid: Uid, reason: Reason) -> str:
        """Propose deleting a card: it asks them once on the Desk, and deletes when they agree."""
        return await _run(contacts.propose("contacts.delete", [uid], reason))
