import asyncio
import contextlib
import datetime as dt
import hashlib
import logging
import mimetypes
from collections.abc import Awaitable, Callable, Sequence
from datetime import timedelta
from email.message import EmailMessage
from email.utils import format_datetime, formataddr
from pathlib import Path

import httpx
from pydantic import JsonValue

from ito.background.runs import Background, PausedError
from ito.capabilities.device import DeviceFlowError, Token, fresh, renew
from ito.conversation.models import StartedBy
from ito.core import prompts, times
from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.models import Model
from ito.core.problems import ConflictError, InvalidError, ItoError, NotFoundError, UpstreamError
from ito.desk import store as desk_store
from ito.desk.desk import Desk
from ito.desk.models import Card, CardAnswer, CardKind, CardOption, NewCard, NewDone
from ito.health.issues import Issues, Trouble
from ito.mail import store
from ito.mail.accounts import outlook_flow
from ito.mail.imap import Folder, Mailbox, MailboxError, Servers
from ito.mail.message import Address, Mail, addresses, as_email, file_bytes, parse
from ito.mail.store import Account
from ito.settings.store import current
from ito.store.database import Store

log = logging.getLogger(__name__)

poll_every = timedelta(minutes=1)
undo_window = timedelta(minutes=2)
page_size = 20
newest_batch = 25
catch_up_days = 90
catch_up_part = 100
# Why: thirty recent sent mails show how they write; a long one says no more past its start.
sent_sample = 30
sent_text = 2000
names = {"icloud": "iCloud", "gmail": "Gmail", "outlook": "Outlook"}
# Why: these providers file what goes out over SMTP in Sent themselves; others need a copy.
files_sent = {"gmail", "outlook"}


class Compose(Model):
    to: tuple[str, ...] = ()
    cc: tuple[str, ...] = ()
    subject: str | None = None
    body: str
    reply_to: str | None = None
    reply_all: bool = True
    attach: tuple[str, ...] = ()
    account: str | None = None


class Mails:
    def __init__(
        self,
        db: Store,
        clock: Clock,
        ids: Ids,
        background: Background,
        desk: Desk,
        issues: Issues,
        workspace: Path,
        connect: Callable[[Servers], Mailbox],
    ) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self._background = background
        self._desk = desk
        self._issues = issues
        self._workspace = workspace
        self._connect = connect
        self._boxes: dict[str, Mailbox] = {}
        self._folders: dict[str, list[Folder]] = {}
        self._sending = asyncio.Event()
        self.sent: list[Callable[[str], Awaitable[None]]] = []
        self.connected: list[Callable[[], None]] = []
        self.token_kept: Callable[[str, str], Awaitable[None]] | None = None
        self.outlook = outlook_flow("https://login.microsoftonline.com/consumers/oauth2/v2.0")
        desk.undoers["mail.send"] = self._undo_send
        desk.undoers["mail.move"] = self._undo_move
        desk.handlers[CardKind.DRAFT] = self._draft_answered

    async def accounts(self) -> list[Account]:
        return await self._store.read(store.accounts)

    async def add_account(self, account: Account) -> Account:
        box = self._connect(account.servers)
        try:
            inbox = await box.uid_next("INBOX")
        except MailboxError as failed:
            await box.close()
            raise InvalidError(failed.reason) from None
        ready = account.model_copy(update={"watermark": inbox})
        await self._store.write(store.save_account, ready)
        old = self._boxes.pop(account.id, None)
        if old is not None:
            await old.close()
        self._boxes[account.id] = box
        self._folders.pop(account.id, None)
        for heard in self.connected:
            heard()
        return ready

    async def remove_account(self, id_: str) -> None:
        await self._store.write(store.remove_account, id_)
        box = self._boxes.pop(id_, None)
        if box is not None:
            await box.close()

    async def _account(self, given: str | None) -> Account:
        found = await self.accounts()
        if not found:
            message = "No mail account is connected: they can add one in Settings."
            raise ConflictError(message)
        if given is None:
            if len(found) > 1:
                message = f"Say which account: {', '.join(a.id for a in found)}."
                raise InvalidError(message)
            return found[0]
        match = next((a for a in found if a.id == given), None)
        if match is None:
            message = f"There's no mail account {given}: {', '.join(a.id for a in found)}."
            raise NotFoundError(message)
        return match

    async def _ready(self, account: Account) -> Mailbox:
        if account.servers.auth == "xoauth2" and account.servers.token is not None:
            token = Token.read(account.servers.token)
            if not fresh(token, self._clock.now()):
                # Why: Microsoft's sign-in lasts an hour and its renewal token is used once, so
                # the new pair is kept at once, before the mailbox signs in with it.
                try:
                    renewed = await renew(self.outlook, token, self._clock.now())
                except DeviceFlowError as failed:
                    raise MailboxError(failed.reason, auth=failed.refused) from None
                servers = account.servers.model_copy(update={"token": renewed.stored()})
                account = account.model_copy(update={"servers": servers})
                await self._store.write(store.save_account, account)
                if self.token_kept is not None:
                    await self.token_kept(account.id, renewed.stored())
                old = self._boxes.pop(account.id, None)
                if old is not None:
                    await old.close()
        if account.id not in self._boxes:
            self._boxes[account.id] = self._connect(account.servers)
        return self._boxes[account.id]

    async def _call[T](self, account: Account, work: Callable[[Mailbox], Awaitable[T]]) -> T:
        try:
            result = await work(await self._ready(account))
        except MailboxError as failed:
            await self._issues.report(
                f"mail:{account.id}",
                Trouble(
                    area="mail",
                    title=f"{names.get(account.id, account.id)} mail isn't working",
                    detail=f"Kumo can't read or file your mail: {failed.reason}",
                    fix=(
                        "Sign in to Outlook again in Settings."
                        if account.provider == "outlook"
                        else "Check the email address and the app password in Settings."
                    )
                    if failed.auth
                    else "Kumo keeps trying. If it goes on, check the server's connection.",
                ),
                at_once=failed.auth,
            )
            raise UpstreamError(failed.reason) from None
        await self._issues.report(f"mail:{account.id}", None)
        return result

    async def folders(self, account: Account) -> list[Folder]:
        if account.id not in self._folders:
            self._folders[account.id] = await self._call(account, lambda box: box.folders())
        return self._folders[account.id]

    async def list_folders(self, account_id: str | None) -> str:
        listed = await self.folders(await self._account(account_id))
        return "\n".join(f"- {f.name}{f' ({f.role})' if f.role else ''}" for f in listed)

    async def _folder(self, account: Account, wanted: str) -> str:
        listed = await self.folders(account)
        lowered = wanted.lower()
        by_role = next((f.name for f in listed if f.role == lowered), None)
        if by_role is not None:
            return by_role
        by_name = next((f.name for f in listed if f.name.lower() == lowered), None)
        if by_name is None:
            shown = ", ".join(f.name for f in listed)
            message = f"There's no folder {wanted}: {shown}."
            raise NotFoundError(message)
        return by_name

    async def watch_forever(self) -> None:
        while True:
            # Why: the next look is a minute after this one began, not after it ended, so a long
            # look (a big batch of new mail) doesn't push every later one back.
            began = self._clock.now()
            for account in await self.accounts():
                try:
                    await self._look(account)
                except ItoError as failed:
                    log.info("Mail couldn't be looked at: %s", failed.title)
            await self._clock.sleep_until(began + poll_every)

    async def _look(self, account: Account) -> None:
        inbox = await self._folder(account, "inbox")
        latest = await self._call(account, lambda box: box.uid_next(inbox))
        if account.watermark == 0:
            # Why: an account carried from the old server starts from now, not its whole inbox.
            await self._store.write(store.moved_on, account.id, latest, None)
            return
        if latest <= account.watermark:
            return
        uids = await self._call(
            account, lambda box: box.search(inbox, ["UID", f"{account.watermark}:*"])
        )
        fresh = sorted(u for u in uids if u >= account.watermark)[-newest_batch:]
        heads = await self._call(account, lambda box: box.headers(inbox, fresh))
        mails = [parse(raw, account.id, inbox, uid, flags) for uid, raw, flags in heads]
        await self._remember(account, mails)
        blocked = await self._store.read(store.blocked, account.id)
        binned = [m for m in mails if m.sender.address in blocked]
        if binned:
            bin_folder = await self._folder(account, "bin")
            await self._call(
                account, lambda box: box.move(inbox, [m.uid for m in binned], bin_folder)
            )
        kept = [m for m in mails if m not in binned and "\\Seen" not in m.flags]
        await self._store.write(store.moved_on, account.id, latest, self._clock.now())
        if kept:
            await self._arrived(account, kept)

    async def _remember(self, account: Account, mails: Sequence[Mail]) -> None:
        seen = [(m.message_id, m.folder, m.uid) for m in mails]
        await self._store.write(store.remember, account.id, seen)

    async def _arrived(self, account: Account, mails: Sequence[Mail]) -> None:
        full: list[Mail] = []
        for mail in mails:
            fetched = await self._call(account, lambda box, m=mail: box.fetch(m.folder, m.uid))
            if fetched is not None:
                full.append(parse(fetched[0], account.id, mail.folder, mail.uid, fetched[1]))
        if not full:
            return
        zone = (await self._store.read(current)).time_zone
        prompt = prompts.render(
            "mail-new.md.jinja",
            account=names.get(account.id, account.id),
            mails=[self.render(m, zone) for m in full],
        )
        try:
            await self._background.work(prompt, StartedBy.MAIL, missed="New mail they got")
        except PausedError:
            return
        except ItoError as failed:
            log.info("New mail couldn't be looked at: %s", failed.title)

    async def _recent(self, account: Account, since: str) -> list[Mail]:
        found: list[Mail] = []
        for role in ("inbox", "archive"):
            try:
                name = await self._folder(account, role)
            except NotFoundError:
                continue
            uids = await self._call(account, lambda box, n=name: box.search(n, ["SINCE", since]))
            heads = await self._call(account, lambda box, n=name, u=uids: box.headers(n, u))
            found += [parse(raw, account.id, name, uid, flags) for uid, raw, flags in heads]
        await self._remember(account, found)
        return found

    async def _sent_lately(self, accounts: list[Account], since: str) -> list[dict[str, str]]:
        sent: list[Mail] = []
        for account in accounts:
            try:
                name = await self._folder(account, "sent")
                uids = await self._call(
                    account, lambda box, n=name: box.search(n, ["SINCE", since])
                )
                for uid in sorted(uids)[-sent_sample:]:
                    fetched = await self._call(account, lambda box, n=name, u=uid: box.fetch(n, u))
                    if fetched is not None:
                        sent.append(parse(fetched[0], account.id, name, uid, fetched[1]))
            except ItoError as failed:
                log.info("Sent mail couldn't be read for their voice: %s", failed.title)
        newest = sorted(sent, key=_newest)[:sent_sample]
        return [
            {
                "to": ", ".join(a.address for a in mail.to),
                "subject": mail.subject,
                "text": mail.text[:sent_text],
            }
            for mail in reversed(newest)
        ]

    async def catch_up(
        self, only: list[str], progress: Callable[[int, int], Awaitable[None]]
    ) -> None:
        reading = [a for a in await self.accounts() if a.id in only]
        since = _imap_day((self._clock.now() - timedelta(days=catch_up_days)).date().isoformat())
        zone = (await self._store.read(current)).time_zone
        mails: list[Mail] = []
        failures: list[str] = []
        for account in reading:
            try:
                mails += await self._recent(account, since)
            except ItoError as failed:
                failures.append(failed.title)
        if not reading or len(failures) == len(reading):
            message = failures[0] if failures else "No mail account is connected."
            raise UpstreamError(message)
        lines = [
            f"- {'' if m.date is None else times.when(m.date, zone)} · {m.sender.shown()} · "
            f"{m.subject} ({m.account} {m.message_id})"
            for m in sorted(mails, key=_newest, reverse=True)
        ]
        await progress(0, len(lines))
        parts = [lines[i : i + catch_up_part] for i in range(0, len(lines), catch_up_part)]
        failed = 0
        for index, part in enumerate(parts):
            prompt = prompts.render(
                "mail-catch-up.md.jinja",
                days=catch_up_days,
                part=index + 1,
                parts=len(parts),
                lines=part,
            )
            try:
                await self._background.work(prompt)
            except ItoError as wrong:
                failed += 1
                log.info("Part of the catch-up couldn't be read: %s", wrong.title)
            if index + 1 < len(parts):
                await progress((index + 1) * catch_up_part, len(lines))
        if parts and failed == len(parts):
            message = "Kumo couldn't read any of it."
            raise UpstreamError(message)
        sent = await self._sent_lately(reading, since)
        if sent:
            try:
                await self._background.work(prompts.render("mail-voice.md.jinja", mails=sent))
            except ItoError as wrong:
                log.info("Kumo couldn't learn how they write: %s", wrong.title)

    def render(self, mail: Mail, zone: str) -> str:
        when = "" if mail.date is None else times.when(mail.date, zone)
        return prompts.render("mail-read.md.jinja", mail=mail, when=when).strip()

    async def _find(self, account: Account, message_id: str) -> Mail:
        known = await self._store.read(store.where, account.id, message_id)
        if known is not None:
            fetched = await self._call(account, lambda box: box.fetch(*known))
            if fetched is not None:
                return parse(fetched[0], account.id, known[0], known[1], fetched[1])
        folders = [] if known is None else [known[0]]
        for role in ("inbox", "archive", "sent", "all", "drafts", "bin"):
            try:
                folders.append(await self._folder(account, role))
            except NotFoundError:
                continue
        for folder in dict.fromkeys(folders):
            found = await self._call(
                account, lambda box, f=folder: box.search(f, ["HEADER", "Message-ID", message_id])
            )
            if not found:
                continue
            fetched = await self._call(account, lambda box, f=folder, u=found[-1]: box.fetch(f, u))
            if fetched is not None:
                mail = parse(fetched[0], account.id, folder, found[-1], fetched[1])
                await self._remember(account, [mail])
                return mail
        message = f"There's no mail {message_id} in {names.get(account.id, account.id)}."
        raise NotFoundError(message)

    async def _raw(self, account: Account, mail: Mail) -> bytes:
        fetched = await self._call(account, lambda box: box.fetch(mail.folder, mail.uid))
        if fetched is None:
            message = "That mail has gone."
            raise NotFoundError(message)
        return fetched[0]

    async def search(
        self,
        account_id: str | None,
        folder: str | None,
        sender: str | None,
        to: str | None,
        subject: str | None,
        words: str | None,
        since: str | None,
        before: str | None,
        limit: int = page_size,
    ) -> str:
        account = await self._account(account_id)
        criteria: list[str] = []
        for key, value in (("FROM", sender), ("TO", to), ("SUBJECT", subject), ("TEXT", words)):
            if value:
                criteria += [key, value]
        for key, value in (("SINCE", since), ("BEFORE", before)):
            if value:
                criteria += [key, _imap_day(value)]
        roles = [folder] if folder else ["inbox", "archive", "sent"]
        lines: list[str] = []
        zone = (await self._store.read(current)).time_zone
        for role in roles:
            try:
                name = await self._folder(account, role)
            except NotFoundError:
                if folder:
                    raise
                continue
            uids = await self._call(account, lambda box, n=name: box.search(n, criteria))
            newest = sorted(uids)[-limit:]
            heads = await self._call(account, lambda box, n=name, u=newest: box.headers(n, u))
            mails = [parse(raw, account.id, name, uid, flags) for uid, raw, flags in heads]
            await self._remember(account, mails)
            lines += [self._line(m, zone) for m in sorted(mails, key=_newest)]
        return "\n".join(lines[:limit]) if lines else "No mail matches that."

    def _line(self, mail: Mail, zone: str) -> str:
        when = "" if mail.date is None else times.when(mail.date, zone)
        unread = "" if "\\Seen" in mail.flags else " (unread)"
        return (
            f"- {mail.message_id} {when}, {mail.sender.shown()}: “{mail.subject}” in "
            f"{mail.folder}{unread}"
        )

    async def inbox(self, account_id: str | None, page: int) -> str:
        account = await self._account(account_id)
        name = await self._folder(account, "inbox")
        uids = sorted(
            await self._call(account, lambda box: box.search(name, ["ALL"])), reverse=True
        )
        chosen = uids[(page - 1) * page_size : page * page_size]
        if not chosen:
            return "That page of the inbox is empty."
        heads = await self._call(account, lambda box: box.headers(name, chosen))
        mails = sorted(
            (parse(raw, account.id, name, uid, flags) for uid, raw, flags in heads), key=_newest
        )
        await self._remember(account, mails)
        zone = (await self._store.read(current)).time_zone
        more = f"\n(page {page} of {(len(uids) + page_size - 1) // page_size})"
        return "\n".join(self._line(m, zone) for m in mails) + more

    async def read(self, account_id: str | None, message_id: str) -> str:
        account = await self._account(account_id)
        mail = await self._find(account, message_id)
        return self.render(mail, (await self._store.read(current)).time_zone)

    async def thread(self, account_id: str | None, message_id: str) -> str:
        account = await self._account(account_id)
        first = await self._find(account, message_id)
        root = first.references[0] if first.references else first.message_id
        zone = (await self._store.read(current)).time_zone
        found: dict[str, Mail] = {first.message_id: first}
        for role in ("inbox", "archive", "sent"):
            try:
                name = await self._folder(account, role)
            except NotFoundError:
                continue
            uids = await self._call(
                account,
                lambda box, n=name: box.search(
                    n, ["OR", "HEADER", "References", root, "HEADER", "Message-ID", root]
                ),
            )
            for uid in uids[-10:]:
                fetched = await self._call(account, lambda box, n=name, u=uid: box.fetch(n, u))
                if fetched is not None:
                    mail = parse(fetched[0], account.id, name, uid, fetched[1])
                    found[mail.message_id] = mail
        ordered = sorted(found.values(), key=_newest, reverse=True)
        return "\n\n---\n\n".join(self.render(m, zone) for m in ordered)

    async def attachment(self, account_id: str | None, message_id: str, file_id: str) -> str:
        account = await self._account(account_id)
        mail = await self._find(account, message_id)
        found = file_bytes(await self._raw(account, mail), file_id)
        if found is None:
            message = f"That mail has no file {file_id}."
            raise NotFoundError(message)
        meta, data = found
        folder = self._mail_folder(message_id)
        name = meta.name or f"{file_id}{mimetypes.guess_extension(meta.content_type) or ''}"
        target = folder / Path(name).name
        await asyncio.to_thread(target.write_bytes, data)
        return (
            f"Saved {meta.name or file_id} at {target.relative_to(self._workspace)}: read it there."
        )

    async def raw(self, account_id: str | None, message_id: str) -> str:
        account = await self._account(account_id)
        mail = await self._find(account, message_id)
        data = await self._raw(account, mail)
        folder = self._mail_folder(message_id)
        await asyncio.to_thread((folder / "mail.eml").write_bytes, data)
        saved = ["mail.eml"]
        for file in mail.files:
            found = file_bytes(data, file.id)
            if found is not None and file.name:
                await asyncio.to_thread((folder / Path(file.name).name).write_bytes, found[1])
                saved.append(Path(file.name).name)
        where = folder.relative_to(self._workspace)
        return f"Saved under {where}: {', '.join(saved)}."

    def _mail_folder(self, message_id: str) -> Path:
        key = hashlib.sha256(message_id.encode()).hexdigest()[:12]
        folder = self._workspace / "mail" / key
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    async def mark(
        self,
        account_id: str | None,
        message_ids: Sequence[str],
        *,
        read: bool | None,
        flagged: bool | None,
    ) -> str:
        account = await self._account(account_id)
        for message_id in message_ids:
            mail = await self._find(account, message_id)
            for flag, on in (("\\Seen", read), ("\\Flagged", flagged)):
                if on is not None:
                    await self._call(
                        account,
                        lambda box, f=flag, o=on, m=mail: box.flag(m.folder, [m.uid], f, on=o),
                    )
        return f"Marked {len(message_ids)} mail{'s' if len(message_ids) != 1 else ''}."

    async def move(
        self,
        account_id: str | None,
        message_ids: Sequence[str],
        into: str,
        reason: str | None,
        *,
        record: bool,
    ) -> str:
        account = await self._account(account_id)
        target = await self._folder(account, into)
        moved: list[Mail] = []
        for message_id in message_ids:
            mail = await self._find(account, message_id)
            await self._call(account, lambda box, m=mail: box.move(m.folder, [m.uid], target))
            moved.append(mail)
            await self._store.write(store.remember, account.id, [(mail.message_id, target, 0)])
        if record:
            for mail in moved:
                await self._desk.add_done(
                    NewDone(
                        text=f"Filed “{mail.subject}” from "
                        f"{mail.sender.name or mail.sender.address} in {target}",
                        reason=reason,
                        undo={
                            "kind": "mail.move",
                            "account": account.id,
                            "message_id": mail.message_id,
                            "back": mail.folder,
                        },
                    )
                )
        return f"Moved {len(moved)} into {target}."

    async def _undo_move(self, payload: dict[str, JsonValue]) -> None:
        account = await self._account(str(payload["account"]))
        mail = await self._find(account, str(payload["message_id"]))
        back = str(payload["back"])
        await self._call(account, lambda box: box.move(mail.folder, [mail.uid], back))

    async def block(self, account_id: str | None, address: str) -> str:
        account = await self._account(account_id)
        await self._store.write(store.block, account.id, address)
        return f"Mail from {address} goes straight to the bin from now on."

    async def unsubscribe(self, account_id: str | None, message_id: str) -> str:
        account = await self._account(account_id)
        mail = await self._find(account, message_id)
        https = next((u for u in mail.unsubscribe if u.startswith("https://")), None)
        if https is not None and mail.one_click:
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    answer = await client.post(https, data={"List-Unsubscribe": "One-Click"})
            except httpx.HTTPError as failed:
                raise UpstreamError(f"The unsubscribe didn't go through: {failed}") from None
            if answer.is_success:
                return f"Unsubscribed from {mail.sender.address}."
            raise UpstreamError(f"The unsubscribe was refused: {answer.status_code}.")
        if mail.unsubscribe:
            links = ", ".join(mail.unsubscribe)
            return f"It can't be done for them in one step; the links are: {links}"
        message = "That mail has no unsubscribe link: block the sender instead."
        raise ConflictError(message)

    async def _compose(self, given: Compose) -> tuple[Account, EmailMessage, str]:
        account = await self._account(given.account)
        own = account.addresses()
        subject = given.subject
        to = list(addresses(", ".join(given.to)))
        cc = list(addresses(", ".join(given.cc)))
        sender = Address(name=account.name, address=account.address)
        original: Mail | None = None
        if given.reply_to:
            original = await self._find(account, given.reply_to)
            sender, to, cc, subject = _replying(given, original, own, account, (to, cc, subject))
        # Why: their own addresses and aliases are never recipients of their own reply (#245).
        to = _unique([a for a in to if a.address not in own])
        cc = _unique([a for a in cc if a.address not in own and a not in to])
        if not to:
            message = "Say who it's to."
            raise InvalidError(message)
        message = EmailMessage()
        message["From"] = formataddr((sender.name or "", sender.address))
        message["To"] = ", ".join(formataddr((a.name or "", a.address)) for a in to)
        if cc:
            message["Cc"] = ", ".join(formataddr((a.name or "", a.address)) for a in cc)
        message["Subject"] = subject or "(no subject)"
        message["Date"] = format_datetime(self._clock.now())
        message["Message-ID"] = f"<ito.{self._ids.new('mail')}@{sender.address.split('@')[-1]}>"
        body = given.body.rstrip() + "\n"
        if original is not None:
            message["In-Reply-To"] = original.message_id
            message["References"] = " ".join((*original.references, original.message_id))
            when = "" if original.date is None else format_datetime(original.date)
            quoted = "\n".join(f"> {line}" for line in original.text.splitlines())
            body += f"\nOn {when}, {original.sender.shown()} wrote:\n{quoted}\n"
        message.set_content(body)
        for path in given.attach:
            file = (self._workspace / path).resolve()
            if not file.is_relative_to(self._workspace.resolve()) or not file.is_file():
                message_text = f"There's no file {path} in your workspace."
                raise NotFoundError(message_text)
            kind, _ = mimetypes.guess_type(file.name)
            main_type, _, sub_type = (kind or "application/octet-stream").partition("/")
            message.add_attachment(
                await asyncio.to_thread(file.read_bytes),
                maintype=main_type,
                subtype=sub_type,
                filename=file.name,
            )
        summary = f"“{message['Subject']}” to {', '.join(a.name or a.address for a in to)}"
        return account, message, summary

    async def draft(self, given: Compose, replaces: str | None) -> str:
        account, message, summary = await self._compose(given)
        drafts = await self._folder(account, "drafts")
        if replaces is not None:
            await self._drop_card(replaces)
        await self._call(account, lambda box: box.append(drafts, bytes(message), "\\Draft \\Seen"))
        detail: dict[str, JsonValue] = {
            "account": account.id,
            "from": str(message["From"]),
            "to": str(message["To"]),
            "cc": str(message["Cc"] or ""),
            "subject": str(message["Subject"]),
            "body": given.body,
            "message_id": str(message["Message-ID"]),
            "in_reply_to": given.reply_to,
            "attachments": [Path(p).name for p in given.attach],
        }
        card = await self._desk.add_card(
            NewCard(
                kind=CardKind.DRAFT,
                title=f"Draft: {summary}",
                options=(CardOption(label="Send", acts=True), CardOption(label="Drop", acts=True)),
                allows_text=True,
                detail=detail,
            )
        )
        return f"Drafted {summary} in their Drafts, and it's on their Desk as {card.id}."

    async def _drop_card(self, card_id: str) -> None:
        card = await self._store.read(desk_store.find_card, card_id)
        if card is None or card.kind is not CardKind.DRAFT or card.detail is None:
            message = f"No draft {card_id} waits on their Desk."
            raise NotFoundError(message)
        await self._delete_draft(card)
        await self._store.write(desk_store.remove_card, card_id)

    async def _delete_draft(self, card: Card) -> None:
        detail = card.detail or {}
        account = await self._account(str(detail.get("account")))
        drafts = await self._folder(account, "drafts")
        found = await self._call(
            account,
            lambda box: box.search(drafts, ["HEADER", "Message-ID", str(detail.get("message_id"))]),
        )
        if found:
            await self._call(account, lambda box: box.delete(drafts, found))

    async def _forget_draft(self, account: Account, message_id: str) -> None:
        drafts = await self._folder(account, "drafts")
        found = await self._call(
            account, lambda box: box.search(drafts, ["HEADER", "Message-ID", message_id])
        )
        if found:
            await self._call(account, lambda box: box.delete(drafts, found))

    async def drop_draft(self, card_id: str) -> str:
        await self._drop_card(card_id)
        return "Dropped the draft from their Drafts and their Desk."

    async def _draft_answered(self, card: Card, answer: CardAnswer) -> NewCard | None:
        detail = card.detail or {}
        if answer.option == "Drop":
            await self._delete_draft(card)
            await self._desk.add_done(
                NewDone(text=f"Dropped {card.title.removeprefix('Draft: ')}", quiet=True)
            )
            return None
        if answer.option == "Send":
            account = await self._account(str(detail.get("account")))
            drafts = await self._folder(account, "drafts")
            found = await self._call(
                account,
                lambda box: box.search(
                    drafts, ["HEADER", "Message-ID", str(detail.get("message_id"))]
                ),
            )
            fetched = (
                await self._call(account, lambda box: box.fetch(drafts, found[-1]))
                if found
                else None
            )
            if fetched is None:
                message = "The draft isn't in their Drafts any more."
                raise NotFoundError(message)
            message = as_email(fetched[0])
            del message["X-Uniform-Type-Identifier"]
            await self._queue(
                account, message, card.title.removeprefix("Draft: "), str(detail.get("message_id"))
            )
            return None
        await self._background.work(
            prompts.render("draft-change.md.jinja", card=card, change=answer.text or ""),
            StartedBy.WORK,
        )
        return None

    async def send(self, given: Compose) -> str:
        settings = await self._store.read(current)
        if not settings.auto_send:
            message = "Auto-send is off in Settings: draft it instead."
            raise ConflictError(message)
        account, message, summary = await self._compose(given)
        await self._queue(account, message, summary)
        return f"Sending {summary} in two minutes, unless they undo it."

    async def _queue(
        self, account: Account, message: EmailMessage, summary: str, draft: str | None = None
    ) -> None:
        id_ = self._ids.new("send")
        entry = await self._desk.add_done(
            NewDone(text=f"Sending {summary}", undo={"kind": "mail.send", "send": id_})
        )
        due = self._clock.now() + undo_window
        await self._store.write(
            store.queue_send, id_, account.id, message.as_string(), due, entry.id, summary, draft
        )
        self._sending.set()

    async def _undo_send(self, payload: dict[str, JsonValue]) -> None:
        if not await self._store.write(store.set_send, str(payload["send"]), "cancelled"):
            message = "It's already gone."
            raise ConflictError(message)

    async def send_forever(self) -> None:
        while True:
            due = await self._store.read(store.due_sends, self._clock.now())
            for id_, account_id, raw, done, summary, draft in due:
                if not await self._store.write(store.set_send, id_, "sending"):
                    continue
                try:
                    account = await self._account(account_id)
                    message = as_email(raw.encode())
                    await self._call(account, lambda box, m=message: box.send(m))
                    if account.provider not in files_sent:
                        sent = await self._folder(account, "sent")
                        await self._call(
                            account,
                            lambda box, m=message, s=sent: box.append(s, bytes(m), "\\Seen"),
                        )
                    if draft is not None:
                        await self._forget_draft(account, draft)
                except ItoError as failed:
                    await self._store.write(
                        desk_store.rewrite_done,
                        done,
                        f"Couldn't send {summary}: {failed.title}",
                        keep_undo=False,
                    )
                    continue
                await self._store.write(
                    desk_store.rewrite_done, done, f"Sent {summary}", keep_undo=False
                )
                for listener in self.sent:
                    await listener(f"Sent {summary}")
            soonest = await self._store.read(store.next_due)
            self._sending.clear()
            wait = soonest or self._clock.now() + timedelta(hours=1)
            sleeping = asyncio.ensure_future(self._clock.sleep_until(wait))
            woken = asyncio.ensure_future(self._sending.wait())
            await asyncio.wait({sleeping, woken}, return_when=asyncio.FIRST_COMPLETED)
            for pending in (sleeping, woken):
                pending.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await pending

    async def in_mind(self) -> str:
        found = await self.accounts()
        if not found:
            return ""
        settings = await self._store.read(current)
        return prompts.render(
            "mail.md.jinja",
            accounts=[(a.id, a.address, a.aliases) for a in found],
            auto_send=settings.auto_send,
        ).strip()

    async def close(self) -> None:
        for box in self._boxes.values():
            await box.close()


def _replying(
    given: Compose,
    original: Mail,
    own: set[str],
    account: Account,
    asked: tuple[list[Address], list[Address], str | None],
) -> tuple[Address, list[Address], list[Address], str]:
    to, cc, subject = asked
    went_to = next((a for a in (*original.to, *original.cc) if a.address in own), None)
    # Why: a reply comes from the address the mail went to, such as an alias.
    sender = Address(
        name=account.name, address=(went_to or Address(name=None, address=account.address)).address
    )
    if not given.to:
        to = list(original.reply_to or (original.sender,))
        if given.reply_all:
            to += list(original.to)
            if not given.cc:
                cc = list(original.cc)
    if subject is None:
        lowered = original.subject.lower()
        subject = original.subject if lowered.startswith("re:") else f"Re: {original.subject}"
    return sender, to, cc, subject


def _unique(found: list[Address]) -> list[Address]:
    seen: set[str] = set()
    kept: list[Address] = []
    for address in found:
        if address.address not in seen:
            seen.add(address.address)
            kept.append(address)
    return kept


def _newest(mail: Mail) -> float:
    return -(mail.date.timestamp() if mail.date else 0)


def _imap_day(day: str) -> str:
    try:
        return dt.date.fromisoformat(day).strftime("%d-%b-%Y")
    except ValueError:
        message = f"{day} isn't a day, such as 2026-12-04."
        raise InvalidError(message) from None
