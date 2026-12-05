import email
import email.policy
import re
from datetime import datetime
from email.message import EmailMessage, Message
from email.utils import getaddresses, parsedate_to_datetime

from ito.core.models import Model
from ito.mail.html import html_text

text_limit = 6_000


class Address(Model):
    name: str | None
    address: str

    def shown(self) -> str:
        return f"{self.name} <{self.address}>" if self.name else self.address


class MailFile(Model):
    id: str
    name: str | None
    content_type: str
    size: int
    inline: bool
    method: str | None = None


class Mail(Model):
    account: str
    folder: str
    uid: int
    message_id: str
    sender: Address
    to: tuple[Address, ...]
    cc: tuple[Address, ...]
    reply_to: tuple[Address, ...]
    subject: str
    date: datetime | None
    in_reply_to: str | None
    references: tuple[str, ...]
    text: str
    note: str | None
    files: tuple[MailFile, ...]
    flags: tuple[str, ...]
    unsubscribe: tuple[str, ...]
    one_click: bool


def addresses(value: str | None) -> tuple[Address, ...]:
    if not value:
        return ()
    return tuple(
        Address(name=name or None, address=address.lower())
        for name, address in getaddresses([value])
        if "@" in address
    )


def _ids(value: str | None) -> tuple[str, ...]:
    return tuple(re.findall(r"<[^>]+>", value or ""))


def _decoded(part: Message) -> str:
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _files_and_bodies(
    message: Message,
) -> tuple[list[MailFile], str | None, str | None, list[Message]]:
    files: list[MailFile] = []
    parts: list[Message] = []
    plain: str | None = None
    html: str | None = None
    for part in message.walk():
        if part.is_multipart():
            continue
        content_type = part.get_content_type()
        disposition = (part.get_content_disposition() or "").lower()
        name = part.get_filename()
        is_body = disposition != "attachment" and name is None
        if is_body and content_type == "text/plain" and plain is None:
            plain = _decoded(part)
            continue
        if is_body and content_type == "text/html" and html is None:
            html = _decoded(part)
            continue
        payload = part.get_payload(decode=True)
        size = len(payload) if isinstance(payload, bytes) else 0
        method = part.get_param("method") if content_type == "text/calendar" else None
        files.append(
            MailFile(
                id=f"a{len(files) + 1}",
                name=name,
                content_type=content_type,
                size=size,
                inline=disposition == "inline" or (disposition == "" and name is None),
                method=str(method) if isinstance(method, str) else None,
            )
        )
        parts.append(part)
    return files, plain, html, parts


def parse(raw: bytes, account: str, folder: str, uid: int, flags: tuple[str, ...]) -> Mail:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    files, plain, html, _ = _files_and_bodies(message)
    # Why: the plain part is what the sender wrote for reading; HTML is only turned to text when
    # there's no plain part, so a mail's words are never lost to its layout (#230).
    text = plain if plain and plain.strip() else (html_text(html) if html else "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    note = None
    if not text:
        note = (
            "(It has no words of its own, only the files below.)"
            if files
            else "(It has no words at all.)"
        )
    elif len(text) > text_limit:
        note = f"(Cut at {text_limit} characters of {len(text)}: read the rest with ito mail raw.)"
        text = text[:text_limit]
    try:
        date = parsedate_to_datetime(str(message["Date"])) if message["Date"] else None
    except TypeError, ValueError:
        date = None
    senders = addresses(str(message["From"] or ""))
    unsubscribe = re.findall(r"<([^>]+)>", str(message["List-Unsubscribe"] or ""))
    return Mail(
        account=account,
        folder=folder,
        uid=uid,
        message_id=str(message["Message-ID"] or f"<uid-{uid}@{account}>").strip(),
        sender=senders[0] if senders else Address(name=None, address="unknown@unknown"),
        to=addresses(str(message["To"] or "")),
        cc=addresses(str(message["Cc"] or "")),
        reply_to=addresses(str(message["Reply-To"] or "")),
        subject=str(message["Subject"] or "(no subject)"),
        date=date,
        in_reply_to=(_ids(str(message["In-Reply-To"] or "")) or (None,))[0],
        references=_ids(str(message["References"] or "")),
        text=text,
        note=note,
        files=tuple(files),
        flags=flags,
        unsubscribe=tuple(unsubscribe),
        one_click="one-click" in str(message["List-Unsubscribe-Post"] or "").lower(),
    )


def file_bytes(raw: bytes, file_id: str) -> tuple[MailFile, bytes] | None:
    message = email.message_from_bytes(raw, policy=email.policy.default)
    files, _, _, parts = _files_and_bodies(message)
    for found, part in zip(files, parts, strict=True):
        if found.id == file_id:
            payload = part.get_payload(decode=True)
            return found, payload if isinstance(payload, bytes) else b""
    return None


def as_email(raw: bytes) -> EmailMessage:
    return email.message_from_bytes(raw, policy=email.policy.default)
