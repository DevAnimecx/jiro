"""Jiro Workbench: the offline-first, self-contained browser UI.

The Workbench is plain HTML/CSS/JS packaged inside Jiro and served from the
same process as the API. There is no Node build, no CDN, no remote font and no
inline script, so it runs on an air-gapped LAN under the server's
``Content-Security-Policy: default-src 'self'``.
"""

from .api import router

__all__ = ["router"]
