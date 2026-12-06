import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from services.api.app.main import app as fastapi_app  # noqa: E402


class StripApiPrefixMiddleware:
    """ASGI wrapper stripping an optional leading /api prefix before FastAPI routing."""

    def __init__(self, asgi_app):
        self.asgi_app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            path: str = scope.get("path", "")
            if path == "/api" or path.startswith("/api/"):
                stripped = path[4:] or "/"
                scope = dict(scope)
                scope["path"] = stripped
                raw_path = scope.get("raw_path")
                if isinstance(raw_path, (bytes, bytearray)):
                    raw_str = raw_path.decode("latin-1")
                    if raw_str == "/api" or raw_str.startswith("/api/"):
                        scope["raw_path"] = (raw_str[4:] or "/").encode("latin-1")
        await self.asgi_app(scope, receive, send)


app = StripApiPrefixMiddleware(fastapi_app)
