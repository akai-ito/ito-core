"""A stand-in for a mail server: folders of messages in memory, searched and moved as IMAP would."""

import email
import email.policy
from email.message import EmailMessage

from ito.mail.imap import Folder, MailboxError, Servers

roles = {"INBOX": "inbox", "Archive": "archive", "Sent Messages": "sent", "Drafts": "drafts"}
roles |= {"Deleted Messages": "bin", "Newsletters": None}


class FakeServer:
    """One account's mail, shared by every connection to it, as a real server's would be."""

    def __init__(self) -> None:
        self.folders: dict[str, dict[int, tuple[bytes, set[str]]]] = {name: {} for name in roles}
        self.next_uid = 1
        self.sent: list[EmailMessage] = []
        self.password = "abcd-efgh-ijkl-mnop"

    def deliver(self, raw: bytes, folder: str = "INBOX") -> int:
        uid = self.next_uid
        self.next_uid += 1
        self.folders[folder][uid] = (raw, set())
        return uid


class FakeMailbox:
    def __init__(self, server: FakeServer, servers: Servers) -> None:
        self._server = server
        signed = servers.auth == "xoauth2" and servers.access().startswith("ms-access")
        if not signed and servers.password != server.password:
            message = "The mail server refused the sign-in: AUTHENTICATIONFAILED"
            raise MailboxError(message, auth=True)

    async def folders(self) -> list[Folder]:
        return [Folder(name=name, role=role) for name, role in roles.items()]

    async def uid_next(self, folder: str) -> int:
        del folder
        return self._server.next_uid

    def _matches(self, raw: bytes, criteria: list[str]) -> bool:
        message = email.message_from_bytes(raw, policy=email.policy.default)
        index = 0
        while index < len(criteria):
            key = criteria[index].upper()
            if key in {"ALL", "OR"}:
                index += 1
                continue
            if key == "UID":
                index += 2
                continue
            if key == "HEADER":
                name, wanted = criteria[index + 1], criteria[index + 2]
                if wanted not in str(message[name] or ""):
                    return False
                index += 3
                continue
            wanted = criteria[index + 1].lower()
            field = {"FROM": "From", "TO": "To", "SUBJECT": "Subject"}.get(key)
            text = str(message[field] or "") if field else raw.decode(errors="replace")
            if key not in {"SINCE", "BEFORE"} and wanted not in text.lower():
                return False
            index += 2
        return True

    async def search(self, folder: str, criteria: list[str]) -> list[int]:
        found = self._server.folders[folder]
        if criteria[:1] == ["UID"]:
            start = int(criteria[1].split(":")[0])
            return [uid for uid in found if uid >= start]
        return sorted(uid for uid, (raw, _) in found.items() if self._matches(raw, criteria))

    async def fetch(self, folder: str, uid: int) -> tuple[bytes, tuple[str, ...]] | None:
        found = self._server.folders[folder].get(uid)
        return None if found is None else (found[0], tuple(sorted(found[1])))

    async def headers(
        self, folder: str, uids: list[int]
    ) -> list[tuple[int, bytes, tuple[str, ...]]]:
        stored = self._server.folders[folder]
        return [
            (uid, stored[uid][0], tuple(sorted(stored[uid][1]))) for uid in uids if uid in stored
        ]

    async def move(self, folder: str, uids: list[int], into: str) -> None:
        for uid in uids:
            raw, flags = self._server.folders[folder].pop(uid)
            self._server.folders[into][self._server.next_uid] = (raw, flags)
            self._server.next_uid += 1

    async def flag(self, folder: str, uids: list[int], flag: str, *, on: bool) -> None:
        for uid in uids:
            flags = self._server.folders[folder][uid][1]
            if on:
                flags.add(flag)
            else:
                flags.discard(flag)

    async def append(self, folder: str, raw: bytes, flags: str) -> None:
        self._server.folders[folder][self._server.next_uid] = (raw, set(flags.split()))
        self._server.next_uid += 1

    async def delete(self, folder: str, uids: list[int]) -> None:
        for uid in uids:
            self._server.folders[folder].pop(uid, None)

    async def send(self, message: EmailMessage) -> None:
        self._server.sent.append(message)

    async def close(self) -> None:
        return None
