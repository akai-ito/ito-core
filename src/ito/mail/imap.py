import asyncio
import base64
import contextlib
import imaplib
import json
import re
import ssl
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from email.utils import getaddresses
from typing import Annotated, Literal, Protocol, cast

import aiosmtplib
from aiosmtplib import SMTPStatus
from pydantic import Field

from ito.core.models import Model

# Why: a mail server that doesn't answer within this is treated as down, never waited on forever.
deadline = 30.0
_roles = {
    "\\sent": "sent",
    "\\drafts": "drafts",
    "\\trash": "bin",
    "\\archive": "archive",
    "\\all": "all",
    "\\junk": "junk",
}


class Folder(Model):
    name: str
    role: str | None


class MailboxError(Exception):
    def __init__(self, reason: str, *, auth: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.auth = auth


class Servers(Model):
    imap_host: str
    imap_port: int = 993
    smtp_host: str
    smtp_port: int = 587
    username: str
    password: str
    auth: Literal["password", "xoauth2"] = "password"
    token: Annotated[str | None, Field(description="An OAuth token, kept as JSON.")] = None

    def access(self) -> str:
        if self.token is None:
            return ""
        found: object = json.loads(self.token)
        if not isinstance(found, dict):
            return ""
        return str(cast("dict[str, object]", found).get("access", ""))

    def xoauth2(self) -> str:
        return f"user={self.username}\x01auth=Bearer {self.access()}\x01\x01"


class Mailbox(Protocol):
    async def folders(self) -> list[Folder]: ...

    async def uid_next(self, folder: str) -> int: ...

    async def search(self, folder: str, criteria: list[str]) -> list[int]: ...

    async def fetch(self, folder: str, uid: int) -> tuple[bytes, tuple[str, ...]] | None: ...

    async def headers(
        self, folder: str, uids: list[int]
    ) -> list[tuple[int, bytes, tuple[str, ...]]]: ...

    async def move(self, folder: str, uids: list[int], into: str) -> None: ...

    async def flag(self, folder: str, uids: list[int], flag: str, *, on: bool) -> None: ...

    async def append(self, folder: str, raw: bytes, flags: str) -> None: ...

    async def delete(self, folder: str, uids: list[int]) -> None: ...

    async def send(self, message: EmailMessage) -> None: ...

    async def close(self) -> None: ...


def _quoted(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _flags(meta: bytes) -> tuple[str, ...]:
    found = re.search(rb"FLAGS \(([^)]*)\)", meta)
    return tuple(found.group(1).decode().split()) if found else ()


# Why: imaplib blocks, so each account's connection lives on a thread of its own and every call
# waits there, off the event loop, one at a time as IMAP wants.
class ImapMailbox:
    def __init__(self, servers: Servers) -> None:
        self._servers = servers
        self._thread = ThreadPoolExecutor(1, thread_name_prefix="ito-imap")
        self._imap: imaplib.IMAP4_SSL | None = None
        self._selected: str | None = None

    def _connect(self) -> imaplib.IMAP4_SSL:
        if self._imap is not None:
            try:
                self._imap.noop()
            except imaplib.IMAP4.error, OSError:
                self._imap = None
            else:
                return self._imap
        try:
            imap = imaplib.IMAP4_SSL(
                self._servers.imap_host,
                self._servers.imap_port,
                ssl_context=ssl.create_default_context(),
                timeout=deadline,
            )
            if self._servers.auth == "xoauth2":
                proof = self._servers.xoauth2().encode()
                imap.authenticate("XOAUTH2", lambda _: proof)
            else:
                imap.login(self._servers.username, self._servers.password)
        except imaplib.IMAP4.error as refused:
            raise MailboxError(
                f"The mail server refused the sign-in: {refused}", auth=True
            ) from None
        except OSError as failed:
            raise MailboxError(f"The mail server couldn't be reached: {failed}") from None
        self._imap, self._selected = imap, None
        return imap

    def _select(self, folder: str) -> imaplib.IMAP4_SSL:
        imap = self._connect()
        if self._selected != folder:
            kind, _ = imap.select(_quoted(folder))
            if kind != "OK":
                message = f"There's no folder {folder}."
                raise MailboxError(message)
            self._selected = folder
        return imap

    async def _call[T](self, work: Callable[[], T]) -> T:
        loop = asyncio.get_running_loop()
        try:
            async with asyncio.timeout(deadline * 2):
                return await loop.run_in_executor(self._thread, work)
        except TimeoutError:
            self._imap = None
            message = "The mail server didn't answer in time."
            raise MailboxError(message) from None
        except (imaplib.IMAP4.abort, OSError) as failed:
            self._imap = None
            raise MailboxError(f"The mail server dropped the connection: {failed}") from None

    async def folders(self) -> list[Folder]:
        def work() -> list[Folder]:
            _, listed = self._connect().list()
            found: list[Folder] = []
            for line in listed:
                if not isinstance(line, bytes):
                    continue
                match = re.match(rb'\((?P<flags>[^)]*)\) (?P<sep>"[^"]*"|NIL) (?P<name>.+)', line)
                if match is None:
                    continue
                flags = match.group("flags").decode().lower().split()
                if "\\noselect" in flags:
                    continue
                name = match.group("name").decode().strip().strip('"')
                role = next((_roles[f] for f in flags if f in _roles), None)
                if name.upper() == "INBOX":
                    role = "inbox"
                found.append(Folder(name=name, role=role))
            return found

        return await self._call(work)

    async def uid_next(self, folder: str) -> int:
        def work() -> int:
            _, data = self._connect().status(_quoted(folder), "(UIDNEXT)")
            found = re.search(rb"UIDNEXT (\d+)", data[0] if isinstance(data[0], bytes) else b"")
            return int(found.group(1)) if found else 0

        return await self._call(work)

    async def search(self, folder: str, criteria: list[str]) -> list[int]:
        def work() -> list[int]:
            imap = self._select(folder)
            _, data = imap.uid("SEARCH", "CHARSET", "UTF-8", *(criteria or ["ALL"]))
            first = data[0] if data and isinstance(data[0], bytes) else b""
            return [int(uid) for uid in first.split()]

        return await self._call(work)

    async def fetch(self, folder: str, uid: int) -> tuple[bytes, tuple[str, ...]] | None:
        def work() -> tuple[bytes, tuple[str, ...]] | None:
            _, data = self._select(folder).uid("FETCH", str(uid), "(FLAGS BODY.PEEK[])")
            for item in data:
                if isinstance(item, tuple):
                    meta, raw = cast("tuple[bytes, bytes]", item)
                    return raw, _flags(meta)
            return None

        return await self._call(work)

    async def headers(
        self, folder: str, uids: list[int]
    ) -> list[tuple[int, bytes, tuple[str, ...]]]:
        if not uids:
            return []

        def work() -> list[tuple[int, bytes, tuple[str, ...]]]:
            wanted = ",".join(str(u) for u in uids)
            _, data = self._select(folder).uid(
                "FETCH", wanted, "(UID FLAGS BODY.PEEK[HEADER] BODYSTRUCTURE)"
            )
            found: list[tuple[int, bytes, tuple[str, ...]]] = []
            for item in data:
                if isinstance(item, tuple):
                    meta, raw = cast("tuple[bytes, bytes]", item)
                    uid = re.search(rb"UID (\d+)", meta)
                    if uid is not None:
                        found.append((int(uid.group(1)), raw, _flags(meta)))
            return found

        return await self._call(work)

    async def move(self, folder: str, uids: list[int], into: str) -> None:
        def work() -> None:
            imap = self._select(folder)
            wanted = ",".join(str(u) for u in uids)
            kind, _ = imap.uid("MOVE", wanted, _quoted(into))
            if kind != "OK":
                imap.uid("COPY", wanted, _quoted(into))
                imap.uid("STORE", wanted, "+FLAGS.SILENT", "(\\Deleted)")
                imap.expunge()

        await self._call(work)

    async def flag(self, folder: str, uids: list[int], flag: str, *, on: bool) -> None:
        def work() -> None:
            wanted = ",".join(str(u) for u in uids)
            change = "+FLAGS.SILENT" if on else "-FLAGS.SILENT"
            self._select(folder).uid("STORE", wanted, change, f"({flag})")

        await self._call(work)

    async def append(self, folder: str, raw: bytes, flags: str) -> None:
        def work() -> None:
            kind, data = self._connect().append(_quoted(folder), f"({flags})", None, raw)
            if kind != "OK":
                raise MailboxError(f"The mail server didn't keep it: {data!r}")

        await self._call(work)

    async def delete(self, folder: str, uids: list[int]) -> None:
        def work() -> None:
            imap = self._select(folder)
            imap.uid("STORE", ",".join(str(u) for u in uids), "+FLAGS.SILENT", "(\\Deleted)")
            imap.expunge()

        await self._call(work)

    async def send(self, message: EmailMessage) -> None:
        recipients = [
            a for _, a in getaddresses(message.get_all("To", []) + message.get_all("Cc", []))
        ]
        try:
            if self._servers.auth == "xoauth2":
                await self._send_signed(message, recipients)
            else:
                await aiosmtplib.send(
                    message,
                    hostname=self._servers.smtp_host,
                    port=self._servers.smtp_port,
                    username=self._servers.username,
                    password=self._servers.password,
                    start_tls=True,
                    timeout=deadline,
                    recipients=recipients,
                )
        except aiosmtplib.SMTPAuthenticationError as refused:
            raise MailboxError(f"The mail server refused to send: {refused}", auth=True) from None
        except (aiosmtplib.SMTPException, OSError) as failed:
            raise MailboxError(f"The mail didn't go: {failed}") from None

    async def _send_signed(self, message: EmailMessage, recipients: list[str]) -> None:
        smtp = aiosmtplib.SMTP(
            hostname=self._servers.smtp_host, port=self._servers.smtp_port, timeout=deadline
        )
        await smtp.connect(start_tls=True)
        try:
            proof = base64.b64encode(self._servers.xoauth2().encode()).decode()
            answer = await smtp.execute_command(b"AUTH", b"XOAUTH2", proof.encode())
            if answer.code != SMTPStatus.auth_successful:
                refused = f"Microsoft refused to send: {answer.message}"
                raise MailboxError(refused, auth=True)
            await smtp.send_message(message, recipients=recipients)
        finally:
            with contextlib.suppress(aiosmtplib.SMTPException):
                await smtp.quit()

    async def close(self) -> None:
        imap = self._imap

        def work() -> None:
            if imap is not None:
                try:
                    imap.logout()
                except imaplib.IMAP4.error, OSError:
                    return

        await asyncio.get_running_loop().run_in_executor(self._thread, work)
        self._thread.shutdown(wait=False)
