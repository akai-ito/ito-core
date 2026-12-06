from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field

from ito.core.models import Model, Moment


class AttachmentKind(StrEnum):
    """A photo, a file, or a voice recording. Apps show a file for a kind they don't know."""

    IMAGE = "image"
    FILE = "file"
    RECORDING = "recording"


class Attachment(Model):
    """Bytes sent with a message, or a version of a file Kumo showed you. They never change."""

    id: str
    name: str
    media_type: str
    kind: AttachmentKind
    size: int
    at: Moment
    width: Annotated[int | None, Field(description="A photo's width in pixels, when known.")] = None
    height: Annotated[int | None, Field(description="A photo's height in pixels.")] = None


class AttachmentRead(Model):
    attachment: Attachment


class NewUpload(Model):
    """A large file sent in pieces, such as a long recording; it resumes from what arrived."""

    id: Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    media_type: Annotated[str, Field(min_length=3, max_length=100)]
    size: Annotated[int, Field(strict=False, ge=1, le=4 * 1024**3)]


class UploadState(StrEnum):
    RECEIVING = "receiving"
    FINISHED = "finished"


class Upload(Model):
    id: str
    name: str
    media_type: str
    kind: AttachmentKind
    size: int
    received: int
    state: UploadState
    expires_at: Moment
    attachment: Attachment | None


class UploadsRead(Model):
    uploads: tuple[Upload, ...]


class FinishUpload(Model):
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class FileVersion(Model):
    version: Annotated[int, Field(description="Its number, counting the first shown as 1.")]
    attachment: Attachment
    note: str | None
    at: Moment


class ShownFile(Model):
    """A file Kumo showed you in the chat, such as a PDF it made, with every version shown."""

    id: str
    name: str
    versions: tuple[FileVersion, ...]
    changed_at: Moment


class FilesRead(Model):
    files: tuple[ShownFile, ...]
    cursor: int


class RecordingsRead(Model):
    """Your recordings. They're kept, not transcribed, until voice comes back."""

    recordings: tuple[Attachment, ...]
    cursor: int


class AttachmentPut(Model):
    id: int
    at: Moment
    kind: Literal["attachment"] = "attachment"
    op: Literal["put"] = "put"
    key: str
    value: Attachment


class AttachmentDelete(Model):
    id: int
    at: Moment
    kind: Literal["attachment"] = "attachment"
    op: Literal["delete"] = "delete"
    key: str


type AttachmentChange = Annotated[AttachmentPut | AttachmentDelete, Field(discriminator="op")]


class FileChange(Model):
    id: int
    at: Moment
    kind: Literal["file"] = "file"
    op: Literal["put"] = "put"
    key: str
    value: ShownFile
