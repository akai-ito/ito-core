from collections.abc import Awaitable
from typing import Annotated

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from ito.core.problems import ItoError
from ito.mail.mail import Compose, Mails

Account = Annotated[str | None, Field(description="icloud, gmail or outlook; left out with one.")]
MessageId = Annotated[str, Field(description="The mail's Message-ID, from a search or a read.")]


async def _run[T](work: Awaitable[T]) -> T:
    try:
        return await work
    except ItoError as failed:
        raise ToolError(failed.title) from failed


def register(tools: MCPServer, mails: Mails) -> None:
    @tools.tool()
    async def mail_search(
        account: Account = None,
        folder: Annotated[
            str | None, Field(description="inbox, archive, sent, bin or a name.")
        ] = None,
        sender: Annotated[
            str | None, Field(alias="from", description="A name, address or domain.")
        ] = None,
        to: str | None = None,
        subject: str | None = None,
        words: str | None = None,
        since: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        before: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        limit: int = 20,
    ) -> str:
        """Search mail by sender, subject, words, date or folder, newest first."""
        return await _run(
            mails.search(account, folder, sender, to, subject, words, since, before, limit)
        )

    @tools.tool()
    async def mail_inbox(account: Account = None, page: int = 1) -> str:
        """Go through the inbox a page of twenty at a time, newest first."""
        return await _run(mails.inbox(account, page))

    @tools.tool()
    async def mail_read(message_id: MessageId, account: Account = None) -> str:
        """Read one mail whole: who it's from and to, its words, and the files it carries."""
        return await _run(mails.read(account, message_id))

    @tools.tool()
    async def mail_thread(message_id: MessageId, account: Account = None) -> str:
        """Read the whole thread a mail is in, oldest first."""
        return await _run(mails.thread(account, message_id))

    @tools.tool()
    async def mail_attachment(
        message_id: MessageId,
        attachment: Annotated[str, Field(description="The file's id from the mail, such as a1.")],
        account: Account = None,
    ) -> str:
        """Save a file a mail carries into your workspace, to read: a PDF, a picture, an invite."""
        return await _run(mails.attachment(account, message_id, attachment))

    @tools.tool()
    async def mail_raw(message_id: MessageId, account: Account = None) -> str:
        """Save the whole mail as .eml with its files beside it, under mail/ in your workspace."""
        return await _run(mails.raw(account, message_id))

    @tools.tool()
    async def mail_mark(
        message_id: list[str],
        account: Account = None,
        read: bool | None = None,
        flagged: bool | None = None,
    ) -> str:
        """Mark mails read or unread, flagged or not."""
        return await _run(mails.mark(account, message_id, read=read, flagged=flagged))

    @tools.tool()
    async def mail_draft(
        body: str,
        to: list[str] | None = None,
        cc: list[str] | None = None,
        subject: str | None = None,
        reply_to: Annotated[str | None, Field(description="The Message-ID it answers.")] = None,
        reply_all: bool = True,
        attach: Annotated[list[str] | None, Field(description="Files in your workspace.")] = None,
        account: Account = None,
        replaces: Annotated[str | None, Field(description="The draft card it replaces.")] = None,
    ) -> str:
        """Write a draft into their Drafts and put it on their Desk; it's never sent by itself."""
        given = Compose(
            to=tuple(to or ()),
            cc=tuple(cc or ()),
            subject=subject,
            body=body,
            reply_to=reply_to,
            reply_all=reply_all,
            attach=tuple(attach or ()),
            account=account,
        )
        return await _run(mails.draft(given, replaces))

    @tools.tool()
    async def mail_send(
        body: str,
        to: list[str] | None = None,
        cc: list[str] | None = None,
        subject: str | None = None,
        reply_to: str | None = None,
        reply_all: bool = True,
        attach: list[str] | None = None,
        account: Account = None,
    ) -> str:
        """Send a mail, only while auto-send is on and the mail rules allow it.

        It waits two minutes on their Desk with Undo, then goes.
        """
        given = Compose(
            to=tuple(to or ()),
            cc=tuple(cc or ()),
            subject=subject,
            body=body,
            reply_to=reply_to,
            reply_all=reply_all,
            attach=tuple(attach or ()),
            account=account,
        )
        return await _run(mails.send(given))

    @tools.tool()
    async def mail_drop(card: Annotated[str, Field(description="The draft's card id.")]) -> str:
        """Drop a draft you wrote: from their Drafts and their Desk."""
        return await _run(mails.drop_draft(card))

    @tools.tool()
    async def mail_file(
        message_id: list[str],
        into: Annotated[str, Field(description="archive, bin or one of their folders by name.")],
        reason: Annotated[str, Field(description="Why, in a line, for their Done list.")],
        account: Account = None,
    ) -> str:
        """File mails into a folder, each recorded in their Done list with Undo."""
        return await _run(mails.move(account, message_id, into, reason, record=True))

    @tools.tool()
    async def mail_move(message_id: list[str], into: str, account: Account = None) -> str:
        """Move mails into a folder when they ask, such as to the bin."""
        return await _run(mails.move(account, message_id, into, None, record=False))

    @tools.tool()
    async def mail_folders(account: Account = None) -> str:
        """List their folders, with which is the inbox, archive, sent, drafts and bin."""
        return await _run(mails.list_folders(account))

    @tools.tool()
    async def mail_unsubscribe(message_id: MessageId, account: Account = None) -> str:
        """Unsubscribe from what sent this mail, in one step where the sender allows it."""
        return await _run(mails.unsubscribe(account, message_id))

    @tools.tool()
    async def mail_block(address: str, account: Account = None) -> str:
        """Block a sender: their mail goes straight to the bin from now on."""
        return await _run(mails.block(account, address))
