"""An explicitly retained, bounded raster. Never resolves files or URLs."""

from __future__ import annotations

import base64
import binascii
import re
from io import BytesIO

from PIL import Image

URI = "data:image/jpeg;base64,"
INLINE_MARKER = "<!--historical-inline-emphasis-->"
MAX_RASTER = 200_000
MAX_WIDTH = 800
MAX_HEIGHT = 480
_PREFIX = "历史静态原图"
_MARKDOWN = re.compile(r"!\[(历史静态原图[^\]\r\n]{0,180})\]\((data:image/jpeg;base64,[A-Za-z0-9+/=]+)\)")


def raster_bytes(value: object) -> bytes | None:
    if not isinstance(value, str) or not value.startswith(URI) or len(value) > len(URI) + 4*((MAX_RASTER+2)//3):
        return None
    try:
        data = base64.b64decode(value[len(URI):], validate=True)
        if len(data) > MAX_RASTER or not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
            return None
        with Image.open(BytesIO(data), formats=("JPEG",)) as im:
            if not 0 < im.width <= MAX_WIDTH or not 0 < im.height <= MAX_HEIGHT:
                return None
            im.verify()
        return data
    except (OSError, ValueError, SyntaxError, binascii.Error):
        return None


def image_markdown(uri: object, caption: object) -> str:
    if raster_bytes(uri) is None:
        return ""
    clean = re.sub(r"[\[\]\r\n]", " ", str(caption or "")).strip()[:150]
    return f"![{_PREFIX} · {clean}]({uri})"


def parse_image(line: str) -> tuple[str,str,bytes] | None:
    if not line.startswith("!["+_PREFIX) or len(line) > len(URI) + 4*((MAX_RASTER+2)//3) + 192:
        return None
    m = _MARKDOWN.fullmatch(line)
    if not m:
        return None
    caption, uri = m.groups()
    data = raster_bytes(uri)
    return (caption, uri, data) if data is not None else None
