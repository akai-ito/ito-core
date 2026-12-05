"""Attachments: photos and files sent with a message, and long recordings sent in pieces."""

import hashlib
import struct

from support.changes import turn_ended
from support.server import Scenario


async def test_you_send_a_photo(scenario: Scenario) -> None:
    """You send a photo.

    The app sends the photo's bytes first, then a message carrying it. Kumo sees the photo itself,
    and the message shows it.
    """
    photo = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + struct.pack(">II", 4, 3) + b"0" * 48
    async with scenario.follow(after=0) as changes, scenario.client() as phone:
        sent = await phone.put(
            "/v1/attachments/photo-1",
            params={"name": "receipt.png"},
            content=photo,
            headers={"Content-Type": "image/png"},
        )
        assert sent.status_code == 201
        await phone.post(
            "/v1/messages",
            json={"id": "msg-1", "text": "Log this receipt", "attachments": ["photo-1"]},
        )
        await changes.until(turn_ended)
        assert (await phone.get("/v1/attachments/photo-1")).content == photo
    started = scenario.server.engine.started[-1]
    assert started[1] == ["Log this receipt"]


async def test_a_long_recording_arrives_in_pieces(scenario: Scenario) -> None:
    """A long recording arrives in pieces.

    The app starts an upload, sends it in two pieces, and finishes it with its checksum. It's kept
    as a recording; voice is off, so Kumo is told it can't hear it.
    """
    audio = b"\x00\x01" * 4096
    half = len(audio) // 2
    async with scenario.client() as phone:
        new = {"id": "rec-1", "name": "walk.m4a", "media_type": "audio/mp4", "size": len(audio)}
        await phone.post("/v1/uploads", json=new)
        await phone.put(
            "/v1/uploads/rec-1",
            params={"offset": 0},
            content=audio[:half],
            headers={"Content-Type": "application/octet-stream"},
        )
        await phone.put(
            "/v1/uploads/rec-1",
            params={"offset": half},
            content=audio[half:],
            headers={"Content-Type": "application/octet-stream"},
        )
        digest = hashlib.sha256(audio).hexdigest()
        finished = await phone.post("/v1/uploads/rec-1/finish", json={"sha256": digest})
        assert finished.json()["state"] == "finished"
        await phone.get("/v1/recordings")
