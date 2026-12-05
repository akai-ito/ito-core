import struct
from pathlib import Path

# Why: a photo's size is read from its header, as main did, so the chat lays it out at its real
# aspect before it loads; a JPEG's frame header can sit behind a large EXIF block.
head_bytes = 1024 * 1024
_frames = set(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_fourteen_bits = 0x3FFF


def _jpeg(data: bytes) -> tuple[int, int] | None:
    offset = 2
    while offset + 9 <= len(data) and data[offset] == 0xFF:
        marker = data[offset + 1]
        if marker in _frames:
            height, width = struct.unpack_from(">HH", data, offset + 5)
            return width, height
        offset += 2 + struct.unpack_from(">H", data, offset + 2)[0]
    return None


def _webp(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        width = int.from_bytes(data[24:27], "little") + 1
        return width, int.from_bytes(data[27:30], "little") + 1
    if chunk == b"VP8 " and len(data) >= 30:
        width, height = struct.unpack_from("<HH", data, 26)
        return width & _fourteen_bits, height & _fourteen_bits
    if chunk == b"VP8L" and len(data) >= 25:
        bits = struct.unpack_from("<I", data, 21)[0]
        return (bits & _fourteen_bits) + 1, ((bits >> 14) & _fourteen_bits) + 1
    return None


def _header(data: bytes, media_type: str) -> tuple[int, int] | None:
    match media_type.lower():
        case "image/jpeg" if data[:2] == b"\xff\xd8":
            return _jpeg(data)
        case "image/png" if len(data) >= 24 and data[1:4] == b"PNG":
            width, height = struct.unpack_from(">II", data, 16)
            return width, height
        case "image/gif" if len(data) >= 10 and data[:3] == b"GIF":
            width, height = struct.unpack_from("<HH", data, 6)
            return width, height
        case "image/webp" if len(data) >= 16 and data[8:12] == b"WEBP":
            return _webp(data)
        case _:
            return None


def dimensions(path: Path, media_type: str) -> tuple[int, int] | None:
    with path.open("rb") as source:
        data = source.read(head_bytes)
    found = _header(data, media_type)
    return found if found is not None and found[0] > 0 and found[1] > 0 else None
