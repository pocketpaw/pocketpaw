# avatar_static.py — the StaticFiles app behind the public /uploads/avatars mount.
#
# Agent profile pictures are served from our own origin with no auth, and
# StaticFiles picks Content-Type from the file extension. The upload route now
# derives the extension from the checked image type, but files written before
# that fix can be .svg or .html, which would run as script here. So this mount
# serves raster image extensions only (anything else is a 404, whatever is on
# disk) and sends nosniff so a browser never reinterprets the bytes.

from __future__ import annotations

from pathlib import PurePosixPath

from starlette.exceptions import HTTPException
from starlette.staticfiles import StaticFiles

_IMAGE_SUFFIXES = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})


class AvatarStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        if PurePosixPath(path).suffix.lower() not in _IMAGE_SUFFIXES:
            raise HTTPException(status_code=404)
        response = await super().get_response(path, scope)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
