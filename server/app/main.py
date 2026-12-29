"""HTTP API plus the static web app."""
from __future__ import annotations

import asyncio
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import jobs, sources, stream

WEB = Path(os.environ.get("WEB_DIR", Path(__file__).resolve().parents[2] / "web"))
# The Android app is published on GitHub, where installed copies also look for updates.
RELEASES = os.environ.get("RELEASES_URL", "https://github.com/Likhithmessi10/Snipsave/releases/latest/download")
APKS = {"snipsave.apk": ("Snipsave.apk", "arm64-v8a"), "snipsave-old-phones.apk": ("Snipsave-old-phones.apk", "armeabi-v7a")}


@asynccontextmanager
async def lifespan(app: FastAPI):
    async def sweeper():
        while True:
            await run_in_threadpool(stream.sweep)
            await asyncio.sleep(20)

    app.state.android = {"app": {}, "until": 0.0}
    app.state.http = httpx.AsyncClient(timeout=30, follow_redirects=True)
    task = asyncio.create_task(sweeper())
    yield
    task.cancel()
    stream.close_all()
    await app.state.http.aclose()


app = FastAPI(title="Snipsave", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(sources.SourceError)
async def source_error(_: Request, exc: sources.SourceError):
    return JSONResponse({"detail": str(exc)}, 422)


class ProbeRequest(BaseModel):
    url: str = Field(max_length=4000)


class Hole(BaseModel):
    x: int
    y: int
    w: int
    h: int


class DownloadRequest(BaseModel):
    probe_id: str
    kind: Literal["video", "audio", "image", "zip", "tweet_video"]
    item: int = 0
    height: int | None = Field(default=None, ge=1, le=10000)
    start: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    end: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    card: str | None = Field(default=None, max_length=17_000_000)
    hole: Hole | None = None


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/app")
async def android_app(request: Request):
    """The newest published Android app, or {} when there is none."""
    known = request.app.state.android
    if time.monotonic() > known["until"]:
        known["until"] = time.monotonic() + 60  # wait a little before retrying a failure
        try:
            answer = await request.app.state.http.get(f"{RELEASES}/update.json", timeout=10)
            if answer.status_code == 404:
                known["app"] = {}
            else:
                about = answer.raise_for_status().json()
                sizes = {name: about["files"][abi]["size"] for name, (_, abi) in APKS.items() if abi in about["files"]}
                known["app"] = {"version": about["version"], "files": sizes}
            known["until"] = time.monotonic() + 600
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            pass  # keep offering what we knew
    return known["app"]


@app.get("/download/{name}")
def download_app(name: str):
    if name not in APKS:
        raise HTTPException(404, "That file isn't here.")
    return RedirectResponse(f"{RELEASES}/{APKS[name][0]}", 302)


@app.post("/api/probe")
def probe(body: ProbeRequest):
    return sources.public_view(sources.probe(body.url))


async def _relay(request: Request, url: str, headers: dict | None = None) -> StreamingResponse:
    """Stream a media URL we extracted. Sites block embedding their files elsewhere."""
    outgoing = {"User-Agent": sources.UA, **(headers or {})}
    if "range" in request.headers:
        outgoing["Range"] = request.headers["range"]
    client: httpx.AsyncClient = request.app.state.http
    try:
        upstream = await client.send(client.build_request("GET", url, headers=outgoing), stream=True)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "The site didn't answer.") from exc
    kind = upstream.headers.get("content-type", "")
    if upstream.status_code >= 400 or not kind.startswith(("image/", "video/", "application/octet-stream")):
        await upstream.aclose()
        raise HTTPException(502, "The site refused the preview.")

    async def body():
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()

    passed = {k: upstream.headers[k] for k in
              ("content-type", "content-length", "content-range", "accept-ranges", "content-encoding")
              if k in upstream.headers}
    passed.update({"Cache-Control": "private, max-age=1800", "X-Content-Type-Options": "nosniff",
                   "Content-Security-Policy": "sandbox"})
    return StreamingResponse(body(), upstream.status_code, headers=passed)


@app.get("/api/media/{probe_id}/{what}")
async def media(probe_id: str, what: str, request: Request, item: int = 0):
    found = sources.get_probe(probe_id)
    if what in ("thumb", "avatar"):
        url, headers = found.get(what), None
    elif what in ("item-thumb", "preview") and 0 <= item < len(found["items"]):
        entry = found["items"][item]
        preview = entry.get("preview") or {}
        url, headers = ((entry.get("thumb"), None) if what == "item-thumb"
                        else (preview.get("url"), preview.get("headers")))
    else:
        url, headers = None, None
    if not url:
        raise HTTPException(404, "Nothing to show.")
    return await _relay(request, url, headers)


@app.post("/api/downloads")
def open_download(body: DownloadRequest, request: Request):
    """Starts fetching. The answer comes once data flows, so the file link then starts at once."""
    return stream.create(body.model_dump(), request.client.host if request.client else "").view()


def _download(download_id: str) -> stream.Download:
    found = stream.get(download_id)
    if not found:
        raise HTTPException(404, "That download has ended. Start it again.")
    return found


@app.get("/api/downloads/{download_id}")
def download_status(download_id: str):
    return _download(download_id).view()


class Passing(StreamingResponse):
    """Frees the source as soon as the visitor has the file, cancels, or loses the connection."""

    def __init__(self, download: stream.Download, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.download = download

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            if self.download.state == "sending":
                self.download.fail(sources.SourceError("The download was cancelled."))
            self.download.close()


@app.get("/api/downloads/{download_id}/file")
async def download_file(download_id: str):
    download = _download(download_id)
    if download.state != "ready":
        raise HTTPException(410, "That download was already used. Start it again.")
    download.state = "sending"

    async def body():
        try:
            while True:
                task = asyncio.ensure_future(run_in_threadpool(download.read))
                try:
                    chunk = await asyncio.wait_for(asyncio.shield(task), jobs.STALL_SECONDS)
                except asyncio.TimeoutError:
                    raise sources.SourceError("The video stopped arriving. Try again.") from None
                if not chunk:
                    break
                yield chunk
            download.state = "done"
        except Exception as exc:  # breaks the connection, so the browser marks the file as failed
            download.fail(exc)
            raise

    headers = {"Content-Disposition": f"attachment; filename*=UTF-8''{quote(download.filename, safe='')}",
               "Cache-Control": "no-store", "X-Accel-Buffering": "no", "X-Content-Type-Options": "nosniff"}
    if download.total:
        headers["Content-Length"] = str(download.total)
    return Passing(download, body(), headers=headers,
                   media_type=stream.TYPES.get(Path(download.filename).suffix, "application/octet-stream"))


if WEB.is_dir():
    app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
