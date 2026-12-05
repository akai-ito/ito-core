import asyncio
import hashlib
import mimetypes
import re
import shutil
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path

import httpx

from ito.core.clock import Clock
from ito.core.ids import Ids
from ito.core.problems import (
    ConflictError,
    InvalidError,
    ItoError,
    NotFoundError,
    ProblemCode,
    UpstreamError,
)
from ito.files import store
from ito.files.media import dimensions
from ito.files.models import Attachment, AttachmentKind, NewUpload, ShownFile, Upload
from ito.store.database import Store

megabyte = 1024 * 1024
limits = {
    AttachmentKind.IMAGE: 50 * megabyte,
    AttachmentKind.FILE: 500 * megabyte,
    AttachmentKind.RECORDING: 4 * 1024 * megabyte,
}
# Why: an upload left half-sent for a day is abandoned; its pieces go.
upload_life = timedelta(days=1)
ok_status = 200


class TooLargeError(ItoError):
    status = 413
    code = ProblemCode.TOO_LARGE


def safe_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.\- ]+", "_", Path(name).name).strip(" .") or "file"
    return cleaned[:120]


def _too_large(kind: AttachmentKind) -> TooLargeError:
    return TooLargeError(
        f"That's larger than Ito keeps for a {kind}: {limits[kind] // megabyte} MB."
    )


class Files:
    def __init__(self, db: Store, clock: Clock, ids: Ids, workspace: Path) -> None:
        self._store = db
        self._clock = clock
        self._ids = ids
        self.workspace = workspace

    def path(self, stored: str) -> Path:
        return self.workspace / stored

    async def receive(
        self, id_: str, name: str, media_type: str, chunks: AsyncIterator[bytes]
    ) -> tuple[Attachment, bool]:
        known = await self._store.read(store.find_attachment, id_)
        if known is not None:
            return known[0], False
        kind = store.kind_of(media_type)
        stored = f"uploads/{id_}/{safe_name(name)}"
        target = self.path(stored)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            size = await _write_all(target, chunks, limits[kind], kind)
        except BaseException:
            shutil.rmtree(target.parent, ignore_errors=True)
            raise
        attachment = Attachment(
            id=id_,
            name=safe_name(name),
            media_type=media_type,
            kind=kind,
            size=size,
            at=self._clock.now(),
        )
        attachment = await _sized(attachment, target)
        return await self._store.write(store.add_attachment, attachment, stored), True

    async def start_upload(self, new: NewUpload) -> Upload:
        kind = store.kind_of(new.media_type)
        if new.size > limits[kind]:
            raise _too_large(kind)
        expires = self._clock.now() + upload_life
        return await self._store.write(
            store.start_upload, new.id, safe_name(new.name), new.media_type, new.size, expires
        )

    def _part(self, id_: str) -> Path:
        return self.workspace / "uploads" / ".parts" / id_

    async def append(self, id_: str, offset: int, chunks: AsyncIterator[bytes]) -> Upload:
        upload = await self._store.read(store.find_upload, id_)
        if upload is None:
            message = "There's no such upload."
            raise NotFoundError(message)
        if upload.attachment is not None:
            return upload
        if offset != upload.received:
            message = f"The upload has {upload.received} bytes: send from there."
            raise ConflictError(message)
        part = self._part(id_)
        part.parent.mkdir(parents=True, exist_ok=True)
        total = upload.received
        with part.open("ab") as out:
            out.truncate(upload.received)
            async for chunk in chunks:
                total += len(chunk)
                if total > upload.size:
                    message = "That's more than the upload said it would be."
                    raise ConflictError(message)
                await asyncio.to_thread(out.write, chunk)
        await self._store.write(store.received, id_, total)
        found = await self._store.read(store.find_upload, id_)
        if found is None:
            message = "There's no such upload."
            raise NotFoundError(message)
        return found

    async def finish(self, id_: str, sha256: str) -> Upload:
        upload = await self._store.read(store.find_upload, id_)
        if upload is None:
            message = "There's no such upload."
            raise NotFoundError(message)
        if upload.attachment is not None:
            return upload
        if upload.received != upload.size:
            message = f"The upload has {upload.received} of {upload.size} bytes."
            raise ConflictError(message)
        part = self._part(id_)
        digest = await asyncio.to_thread(_sha256, part)
        if digest != sha256:
            part.unlink(missing_ok=True)
            await self._store.write(store.received, id_, 0)
            message = "The upload's bytes don't match its checksum: send it again."
            raise ConflictError(message)
        stored = f"uploads/{id_}/{upload.name}"
        target = self.path(stored)
        target.parent.mkdir(parents=True, exist_ok=True)
        part.replace(target)
        attachment = Attachment(
            id=id_,
            name=upload.name,
            media_type=upload.media_type,
            kind=upload.kind,
            size=upload.size,
            at=self._clock.now(),
        )
        attachment = await _sized(attachment, target)
        return await self._store.write(store.finish_upload, id_, attachment, stored)

    async def cancel(self, id_: str) -> None:
        if not await self._store.write(store.drop_upload, id_):
            message = "There's no such upload."
            raise NotFoundError(message)
        self._part(id_).unlink(missing_ok=True)

    async def fetch(self, url: str) -> Attachment:
        if not url.startswith(("https://", "http://")):
            message = f"{url} isn't a web address."
            raise InvalidError(message)
        try:
            async with (
                httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client,
                client.stream("GET", url, headers={"User-Agent": "Ito"}) as answer,
            ):
                if answer.status_code != ok_status:
                    message = f"The picture didn't come: {answer.status_code}."
                    raise UpstreamError(message)
                media_type = answer.headers.get("content-type", "").split(";")[0].strip()
                if not media_type.startswith("image/"):
                    message = f"That's {media_type or 'not a picture'}, not a picture."
                    raise InvalidError(message)
                name = Path(httpx.URL(url).path).name or "picture"
                saved, _ = await self.receive(
                    self._ids.new("p"), name, media_type, answer.aiter_bytes()
                )
        except httpx.HTTPError as failed:
            message = f"The picture didn't come: {failed}"
            raise UpstreamError(message) from failed
        return saved

    async def remove(self, id_: str) -> None:
        stored = await self._store.write(store.remove_attachment, id_)
        if stored is None:
            message = "There's no such attachment."
            raise NotFoundError(message)
        shutil.rmtree(self.path(stored).parent, ignore_errors=True)

    async def show(self, given: str, note: str | None) -> tuple[ShownFile, Attachment, bool]:
        source = (self.workspace / given).resolve()
        if not source.is_relative_to(self.workspace.resolve()) or not source.is_file():
            message = f"There's no file {given} in your workspace."
            raise NotFoundError(message)
        relative = str(source.relative_to(self.workspace.resolve()))
        known = await self._store.read(store.shown_file_for, relative)
        digest = await asyncio.to_thread(_sha256, source)
        if known is not None and known.versions:
            last = known.versions[-1].attachment
            found = await self._store.read(store.find_attachment, last.id)
            if (
                found is not None
                and await asyncio.to_thread(_sha256, self.path(found[1])) == digest
            ):
                return known, last, False
        media_type = _media_type(source.name)
        kind = store.kind_of(media_type)
        size = source.stat().st_size
        if size > limits[kind]:
            raise _too_large(kind)
        id_ = self._ids.new("f")
        stored = f"shown/{id_}/{safe_name(source.name)}"
        target = self.path(stored)
        target.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copyfile, source, target)
        target.chmod(0o444)
        attachment = Attachment(
            id=id_,
            name=safe_name(source.name),
            media_type=media_type,
            kind=kind,
            size=size,
            at=self._clock.now(),
        )
        attachment = await _sized(attachment, target)
        file = known.id if known is not None else self._ids.new("sf")
        shown = await self._store.write(store.add_version, file, relative, attachment, stored, note)
        return shown, shown.versions[-1].attachment, known is None


async def _sized(attachment: Attachment, path: Path) -> Attachment:
    if attachment.kind is not AttachmentKind.IMAGE:
        return attachment
    found = await asyncio.to_thread(dimensions, path, attachment.media_type)
    if found is None:
        return attachment
    return attachment.model_copy(update={"width": found[0], "height": found[1]})


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(megabyte), b""):
            digest.update(block)
    return digest.hexdigest()


async def _write_all(
    target: Path, chunks: AsyncIterator[bytes], limit: int, kind: AttachmentKind
) -> int:
    size = 0
    with target.open("wb") as out:
        async for chunk in chunks:
            size += len(chunk)
            if size > limit:
                raise _too_large(kind)
            await asyncio.to_thread(out.write, chunk)
    return size


def _media_type(name: str) -> str:
    guessed, _ = mimetypes.guess_type(name)
    return guessed or "application/octet-stream"
