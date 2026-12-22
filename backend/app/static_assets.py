"""Serving the built frontend's /assets files."""
from __future__ import annotations

from pathlib import Path

from starlette.middleware.gzip import GZipMiddleware
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp


class _HashedFiles(StaticFiles):
    """Vite puts a content hash in every asset name, so a name's content never
    changes and a browser need not ask again. (index.html, which names the
    current files, is served elsewhere and never cached.)"""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def hashed_assets(directory: Path) -> ASGIApp:
    """The asset files, compressed. Only these: captured samples barely
    compress and are fetched many times a second."""
    return GZipMiddleware(_HashedFiles(directory=directory), minimum_size=1024)
