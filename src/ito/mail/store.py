import json
from datetime import datetime

from sqlalchemy import Connection, delete, insert, select, update
from sqlalchemy.dialects.sqlite import insert as upsert

from ito.core.models import Model
from ito.mail.imap import Servers
from ito.mail.tables import mail_accounts, mail_blocked, mail_index, mail_sends
from ito.store.database import Tx


class Account(Model):
    id: str
    provider: str
    address: str
    name: str | None
    aliases: tuple[str, ...]
    servers: Servers
    watermark: int
    last_mail_at: datetime | None

    def addresses(self) -> set[str]:
        return {self.address.lower(), *(a.lower() for a in self.aliases)}


def accounts(connection: Connection) -> list[Account]:
    rows = connection.execute(select(mail_accounts).order_by(mail_accounts.c.id))
    return [
        Account(
            id=row.id,
            provider=row.provider,
            address=row.address,
            name=row.name,
            aliases=tuple(json.loads(row.aliases)),
            servers=Servers.model_validate_json(row.servers),
            watermark=row.watermark,
            last_mail_at=row.last_mail_at,
        )
        for row in rows
    ]


def save_account(tx: Tx, account: Account) -> None:
    values = {
        "provider": account.provider,
        "address": account.address,
        "name": account.name,
        "aliases": json.dumps(list(account.aliases)),
        "servers": account.servers.model_dump_json(),
        "watermark": account.watermark,
        "last_mail_at": account.last_mail_at,
    }
    statement = upsert(mail_accounts).values(id=account.id, **values)
    tx.execute(statement.on_conflict_do_update(index_elements=[mail_accounts.c.id], set_=values))


def remove_account(tx: Tx, id_: str) -> bool:
    tx.execute(delete(mail_index).where(mail_index.c.account == id_))
    return tx.execute(delete(mail_accounts).where(mail_accounts.c.id == id_)).rowcount > 0


def moved_on(tx: Tx, id_: str, watermark: int, at: datetime | None) -> None:
    values: dict[str, object] = {"watermark": watermark}
    if at is not None:
        values["last_mail_at"] = at
    tx.execute(update(mail_accounts).where(mail_accounts.c.id == id_).values(**values))


def remember(tx: Tx, account: str, seen: list[tuple[str, str, int]]) -> None:
    for message_id, folder, uid in seen:
        statement = upsert(mail_index).values(
            account=account, message_id=message_id, folder=folder, uid=uid
        )
        tx.execute(
            statement.on_conflict_do_update(
                index_elements=[mail_index.c.account, mail_index.c.message_id],
                set_={"folder": folder, "uid": uid},
            )
        )


def where(connection: Connection, account: str, message_id: str) -> tuple[str, int] | None:
    row = connection.execute(
        select(mail_index.c.folder, mail_index.c.uid).where(
            (mail_index.c.account == account) & (mail_index.c.message_id == message_id)
        )
    ).first()
    return None if row is None else (row.folder, row.uid)


def block(tx: Tx, account: str, address: str) -> None:
    statement = upsert(mail_blocked).values(account=account, address=address.lower(), at=tx.now)
    tx.execute(statement.on_conflict_do_nothing())


def blocked(connection: Connection, account: str) -> set[str]:
    rows = connection.execute(
        select(mail_blocked.c.address).where(mail_blocked.c.account == account)
    )
    return set(rows.scalars())


def queue_send(
    tx: Tx,
    id_: str,
    account: str,
    raw: str,
    due: datetime,
    done: str,
    summary: str,
    draft: str | None,
) -> None:
    tx.execute(
        insert(mail_sends).values(
            id=id_,
            account=account,
            raw=raw,
            due=due,
            state="queued",
            done=done,
            summary=summary,
            draft=draft,
        )
    )


def due_sends(
    connection: Connection, now: datetime
) -> list[tuple[str, str, str, str, str, str | None]]:
    rows = connection.execute(
        select(mail_sends).where((mail_sends.c.state == "queued") & (mail_sends.c.due <= now))
    )
    return [(row.id, row.account, row.raw, row.done, row.summary, row.draft) for row in rows]


def next_due(connection: Connection) -> datetime | None:
    row = connection.execute(
        select(mail_sends.c.due)
        .where(mail_sends.c.state == "queued")
        .order_by(mail_sends.c.due)
        .limit(1)
    ).first()
    return None if row is None else row.due


def set_send(tx: Tx, id_: str, state: str) -> bool:
    queued = (mail_sends.c.id == id_) & (mail_sends.c.state == "queued")
    return tx.execute(update(mail_sends).where(queued).values(state=state)).rowcount > 0
