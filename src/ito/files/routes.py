from typing import Annotated, cast

from fastapi import APIRouter, Header, Path, Query, Request, Response, status
from fastapi.responses import FileResponse

from ito.core.problems import NotFoundError
from ito.files import store
from ito.files.files import Files
from ito.files.models import (
    AttachmentRead,
    FilesRead,
    FinishUpload,
    NewUpload,
    RecordingsRead,
    ShownFile,
    Upload,
    UploadsRead,
)
from ito.http.auth import Authorized
from ito.http.deps import StoreDep
from ito.http.problems import problems

router = APIRouter(prefix="/v1", tags=["files"], dependencies=[Authorized])


def _files(request: Request) -> Files:
    return cast("Files", request.app.state.files)


@router.put(
    "/attachments/{attachment}",
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": AttachmentRead, "description": "Already received: nothing changed."},
        **problems(400, 401, 413, 422),
    },
    openapi_extra={
        "requestBody": {"content": {"*/*": {"schema": {"type": "string", "format": "binary"}}}}
    },
)
async def put_attachment(
    attachment: Annotated[
        str,
        Path(
            pattern=r"^[A-Za-z0-9_-]{1,64}$",
            description="The app's own id for it, such as a UUID.",
        ),
    ],
    request: Request,
    response: Response,
    name: Annotated[str, Query(min_length=1, max_length=200)],
    content_type: Annotated[str, Header()] = "application/octet-stream",
) -> AttachmentRead:
    """Send an attachment's bytes as the body, up to 50 MB for a photo and 500 MB for a file.

    The id is the app's own, so sending it again changes nothing. Larger files, such as long
    recordings, go in pieces through uploads.
    """
    saved, fresh = await _files(request).receive(attachment, name, content_type, request.stream())
    if not fresh:
        response.status_code = status.HTTP_200_OK
    return AttachmentRead(attachment=saved)


@router.get("/attachments/{attachment}", response_class=FileResponse, responses=problems(401, 404))
async def get_attachment(attachment: str, request: Request, db: StoreDep) -> FileResponse:
    """Download an attachment's bytes. A Range header gets part of them."""
    found = await db.read(store.find_attachment, attachment)
    if found is None:
        raise NotFoundError("There's no such attachment.")
    meta, stored = found
    path = _files(request).path(stored)
    return FileResponse(path, media_type=meta.media_type, filename=meta.name)


@router.get("/uploads", responses=problems(401))
async def list_uploads(db: StoreDep) -> UploadsRead:
    """List uploads still arriving, so the app can resume them."""
    return UploadsRead(uploads=tuple(await db.read(store.all_uploads)))


@router.post(
    "/uploads", status_code=status.HTTP_201_CREATED, responses=problems(400, 401, 413, 422)
)
async def start_upload(new: NewUpload, request: Request) -> Upload:
    """Start a large upload, such as a recording up to 4 GB; starting it again resumes it."""
    return await _files(request).start_upload(new)


@router.get("/uploads/{upload}", responses=problems(401, 404))
async def get_upload(upload: str, db: StoreDep) -> Upload:
    """How much of an upload has arrived."""
    found = await db.read(store.find_upload, upload)
    if found is None:
        raise NotFoundError("There's no such upload.")
    return found


@router.put(
    "/uploads/{upload}",
    responses=problems(400, 401, 404, 409, 422),
    openapi_extra={
        "requestBody": {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
async def put_piece(
    upload: str,
    request: Request,
    offset: Annotated[int, Query(ge=0, description="Where this piece starts: what's arrived.")],
) -> Upload:
    """Send the next piece of an upload, from `offset`."""
    return await _files(request).append(upload, offset, request.stream())


@router.delete(
    "/uploads/{upload}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(401, 404)
)
async def cancel_upload(upload: str, request: Request) -> None:
    """Abandon an upload and what's arrived of it."""
    await _files(request).cancel(upload)


@router.post("/uploads/{upload}/finish", responses=problems(400, 401, 404, 409, 422))
async def finish_upload(upload: str, given: FinishUpload, request: Request) -> Upload:
    """Finish an upload, checked against its SHA-256; it becomes an attachment."""
    return await _files(request).finish(upload, given.sha256)


@router.get("/files", responses=problems(401))
async def list_files(db: StoreDep) -> FilesRead:
    """Files Kumo showed you in the chat, each with every version, newest first."""
    files, cursor = await db.read(store.shown_files_read)
    return FilesRead(files=tuple(files), cursor=cursor)


@router.get("/files/{file}", responses=problems(401, 404))
async def get_file(file: str, db: StoreDep) -> ShownFile:
    """One file Kumo showed you, with every version."""
    found = await db.read(store.find_shown, file)
    if found is None:
        raise NotFoundError("There's no such file.")
    return found


@router.get("/recordings", responses=problems(401))
async def list_recordings(db: StoreDep) -> RecordingsRead:
    """Your recordings, newest first. They're kept, not transcribed, until voice comes back."""
    found, cursor = await db.read(store.recordings)
    return RecordingsRead(recordings=tuple(found), cursor=cursor)


@router.delete(
    "/recordings/{attachment}", status_code=status.HTTP_204_NO_CONTENT, responses=problems(401, 404)
)
async def delete_recording(attachment: str, request: Request) -> None:
    """Delete a recording and its bytes."""
    await _files(request).remove(attachment)
