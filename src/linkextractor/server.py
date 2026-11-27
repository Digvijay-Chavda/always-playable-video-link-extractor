from __future__ import annotations

import asyncio
from pathlib import Path

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from .pipeline import Pipeline
from .settings import Settings

ALLOWED_HEADERS = {"referer", "cookie", "authorization"}   # caller's own session only


def create_app(settings: Settings | None = None, max_concurrent: int = 4) -> Starlette:
    base = settings or Settings()
    sem = asyncio.Semaphore(max_concurrent)

    async def index(request):
        html = (Path(__file__).parent / "web" / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(html, headers={"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})

    async def health(request):
        return JSONResponse({"ok": True})

    async def api_extract(request):
        try:
            body = await request.json()
            url = str(body["url"]).strip()
        except Exception:
            return JSONResponse({"error": "JSON body with 'url' required"}, status_code=400)
        if len(url) > 4096:
            return JSONResponse({"error": "url too long"}, status_code=400)
        hdrs = {k: v for k, v in (body.get("headers") or {}).items() if k.lower() in ALLOWED_HEADERS}
        s = Settings(**{**base.__dict__, "headers": {**base.headers, **hdrs},
                        "strategy": "first_success" if body.get("fast") else base.strategy,
                        "enable_browser": False})   # browser mode is CLI-only on a shared server
        async with sem:
            res = await run_in_threadpool(Pipeline(s).run, url)
        return JSONResponse(res.to_dict())

    return Starlette(routes=[Route("/", index), Route("/api/health", health),
                             Route("/api/extract", api_extract, methods=["POST"])])
