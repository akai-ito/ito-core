from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import Connection, Row, delete, insert, literal_column, select, update

from ito.files.models import (
    Attachment,
    AttachmentDelete,
    AttachmentKind,
    AttachmentPut,
    FileChange,
    FileVersion,
    ShownFile,
    Upload,
    UploadState,
)
from ito.files.tables import attachments, file_versions, message_attachments, shown_files, uploads
from ito.store.database import Tx, cursor


def _attachment(row: Row[tuple[object, ...]]) -> Attachment:
    return Attachment(
        id=row.id,
        name=row.name,
        media_type=row.media_type,
        kind=AttachmentKind(row.kind),
        size=row.size,
        at=row.at,
        width=row.width,
        height=row.height,
    )


def add_attachment(tx: Tx, attachment: Attachment, path: str) -> Attachment:
    values = attachment.model_dump(exclude={"at"}) | {"at": tx.now, "path": path}
    tx.execute(insert(attachments).values(**values))
    added = attachment.model_copy(update={"at": tx.now})
    tx.change(AttachmentPut(**tx.stamp(), key=added.id, value=added))
    return added


def find_attachment(connection: Connection, id_: str) -> tuple[Attachment, str] | None:
    row = connection.execute(select(attachments).where(attachments.c.id == id_)).first()
    return None if row is None else (_attachment(row), row.path)


def remove_attachment(tx: Tx, id_: str) -> str | None:
    row = tx.execute(select(attachments).where(attachments.c.id == id_)).first()
    if row is None:
        return None
    tx.execute(delete(message_attachments).where(message_attachments.c.attachment == id_))
    tx.execute(delete(attachments).where(attachments.c.id == id_))
    tx.change(AttachmentDelete(**tx.stamp(), key=id_))
    return str(row.path)


def recordings(connection: Connection) -> tuple[list[Attachment], int]:
    query = select(attachments).where(attachments.c.kind == AttachmentKind.RECORDING)
    rows = connection.execute(query.order_by(attachments.c.at.desc()))
    return [_attachment(row) for row in rows], cursor(connection)


def link(tx: Tx, message: str, given: Sequence[str]) -> None:
    for position, attachment in enumerate(given):
        tx.execute(
            insert(message_attachments).values(
                message=message, attachment=attachment, position=position
            )
        )


def missing(connection: Connection, given: Sequence[str]) -> list[str]:
    known = set(
        connection.execute(select(attachments.c.id).where(attachments.c.id.in_(given))).scalars()
    )
    return [a for a in given if a not in known]


def of_messages(connection: Connection, ids: Sequence[str]) -> dict[str, list[Attachment]]:
    if not ids:
        return {}
    rows = connection.execute(
        select(message_attachments.c.message, attachments)
        .join(attachments, attachments.c.id == message_attachments.c.attachment)
        .where(message_attachments.c.message.in_(ids))
        .order_by(message_attachments.c.position)
    )
    found: dict[str, list[Attachment]] = {}
    for row in rows:
        found.setdefault(row.message, []).append(_attachment(row))
    return found


def of_ids(connection: Connection, ids: Sequence[str]) -> list[Attachment]:
    rows = connection.execute(select(attachments).where(attachments.c.id.in_(ids)))
    return [_attachment(row) for row in rows]


def paths_of_ids(connection: Connection, ids: Sequence[str]) -> list[tuple[str, str]]:
    rows = connection.execute(
        select(attachments.c.id, attachments.c.path).where(attachments.c.id.in_(ids))
    )
    return [(row.id, str(row.path)) for row in rows]


def _upload(connection: Connection, row: Row[tuple[object, ...]]) -> Upload:
    finished = None
    if row.attachment is not None:
        found = find_attachment(connection, str(row.attachment))
        finished = None if found is None else found[0]
    return Upload(
        id=row.id,
        name=row.name,
        media_type=row.media_type,
        kind=kind_of(str(row.media_type)),
        size=row.size,
        received=row.received,
        state=UploadState.FINISHED if finished is not None else UploadState.RECEIVING,
        expires_at=row.expires_at,
        attachment=finished,
    )


def kind_of(media_type: str) -> AttachmentKind:
    if media_type.startswith("image/"):
        return AttachmentKind.IMAGE
    if media_type.startswith("audio/"):
        return AttachmentKind.RECORDING
    return AttachmentKind.FILE


def start_upload(
    tx: Tx, id_: str, name: str, media_type: str, size: int, expires: datetime
) -> Upload:
    known = tx.execute(select(uploads).where(uploads.c.id == id_)).first()
    if known is None:
        tx.execute(
            insert(uploads).values(
                id=id_, name=name, media_type=media_type, size=size, received=0, expires_at=expires
            )
        )
        known = tx.execute(select(uploads).where(uploads.c.id == id_)).one()
    return _upload(tx.connection, known)


def find_upload(connection: Connection, id_: str) -> Upload | None:
    row = connection.execute(select(uploads).where(uploads.c.id == id_)).first()
    return None if row is None else _upload(connection, row)


def all_uploads(connection: Connection) -> list[Upload]:
    rows = connection.execute(select(uploads).where(uploads.c.attachment.is_(None)))
    return [_upload(connection, row) for row in rows]


def received(tx: Tx, id_: str, total: int) -> None:
    tx.execute(update(uploads).where(uploads.c.id == id_).values(received=total))


def finish_upload(tx: Tx, id_: str, attachment: Attachment, path: str) -> Upload:
    add_attachment(tx, attachment, path)
    tx.execute(update(uploads).where(uploads.c.id == id_).values(attachment=attachment.id))
    return _upload(tx.connection, tx.execute(select(uploads).where(uploads.c.id == id_)).one())


def drop_upload(tx: Tx, id_: str) -> bool:
    return tx.execute(delete(uploads).where(uploads.c.id == id_)).rowcount > 0


def expired_uploads(connection: Connection, now: datetime) -> list[str]:
    gone = (uploads.c.expires_at < now) & uploads.c.attachment.is_(None)
    return list(connection.execute(select(uploads.c.id).where(gone)).scalars())


def _shown(connection: Connection, id_: str) -> ShownFile:
    row = connection.execute(select(shown_files).where(shown_files.c.id == id_)).one()
    versions = connection.execute(
        select(file_versions.c.note, file_versions.c.at, attachments)
        .join(attachments, attachments.c.id == file_versions.c.attachment)
        .where(file_versions.c.file == id_)
        .order_by(file_versions.c.at, literal_column("file_versions.rowid"))
    )
    return ShownFile(
        id=row.id,
        name=row.name,
        versions=tuple(
            FileVersion(version=n, attachment=_attachment(v), note=v.note, at=v.at)
            for n, v in enumerate(versions, start=1)
        ),
        changed_at=row.changed_at,
    )


def shown_file_for(connection: Connection, path: str) -> ShownFile | None:
    row = connection.execute(select(shown_files).where(shown_files.c.path == path)).first()
    return None if row is None else _shown(connection, row.id)


def add_version(
    tx: Tx, file: str, path: str, attachment: Attachment, stored: str, note: str | None
) -> ShownFile:
    add_attachment(tx, attachment, stored)
    known = tx.execute(select(shown_files).where(shown_files.c.id == file)).first()
    if known is None:
        tx.execute(
            insert(shown_files).values(id=file, name=attachment.name, path=path, changed_at=tx.now)
        )
    else:
        tx.execute(update(shown_files).where(shown_files.c.id == file).values(changed_at=tx.now))
    tx.execute(
        insert(file_versions).values(file=file, attachment=attachment.id, note=note, at=tx.now)
    )
    shown = _shown(tx.connection, file)
    tx.change(FileChange(**tx.stamp(), key=file, value=shown))
    return shown


def shown_files_read(connection: Connection) -> tuple[list[ShownFile], int]:
    ids = connection.execute(select(shown_files.c.id).order_by(shown_files.c.changed_at.desc()))
    return [_shown(connection, i) for i in ids.scalars()], cursor(connection)


def find_shown(connection: Connection, id_: str) -> ShownFile | None:
    known = connection.execute(select(shown_files.c.id).where(shown_files.c.id == id_)).first()
    return None if known is None else _shown(connection, id_)
