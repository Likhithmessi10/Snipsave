"""Website downloads: sent to the visitor while they arrive, never written to disk."""
from __future__ import annotations

import os
import struct
import subprocess
import threading
import time
import uuid
import zipfile
from typing import Iterator

import httpx

from . import jobs, sources
from .sources import SourceError

CHUNK = 256 * 1024
OPEN_SECONDS = 60   # how long an opened download waits for the browser to collect it
MAX_DOWNLOADS = int(os.environ.get("MAX_DOWNLOADS", "8"))
PER_VISITOR = int(os.environ.get("PER_VISITOR", "3"))
X264 = [*jobs.X264, "-g", "60"]  # a key frame every second or two, so data flows early
MP4 = ["-movflags", "+frag_keyframe+empty_moov+default_base_moof", "-f", "mp4", "pipe:1"]
MP3 = ["-vn", "-c:a", "libmp3lame", "-b:a", "192k", "-write_xing", "0", "-f", "mp3", "pipe:1"]
TYPES = {".mp4": "video/mp4", ".mp3": "audio/mpeg", ".zip": "application/zip", ".jpg": "image/jpeg",
         ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".heic": "image/heic"}


class Download:
    def __init__(self, request: dict, visitor: str):
        self.id, self.visitor = uuid.uuid4().hex, visitor
        self.state, self.error = "opening", None      # opening | ready | sending | done | error
        self.sent, self.total, self.touched = 0, None, time.time()
        self.filename = "video.mp4"
        self._closers: list = []
        self._source: Iterator[bytes] | None = None
        self._request = request

    @property
    def active(self) -> bool:
        return self.state in ("opening", "ready", "sending")

    def view(self) -> dict:
        return {"id": self.id, "state": self.state, "sent": self.sent, "total": self.total,
                "error": self.error, "filename": self.filename, "url": f"/api/downloads/{self.id}/file"}

    def open(self) -> None:
        """Get the first data. Problems found here can still be shown on the page."""
        try:
            self._source = self._start()
            self.state, self.touched = "ready", time.time()
        except Exception as exc:
            self.fail(exc)
            raise SourceError(self.error) from exc
        finally:
            self._request = {}  # the drawn post can be large

    def read(self) -> bytes:
        """The next piece, or nothing at the end."""
        chunk = next(self._source, b"")
        self.sent += len(chunk)
        self.touched = time.time()
        return chunk

    def fail(self, exc: Exception) -> None:
        self.state = "error"
        self.error = str(exc) if isinstance(exc, SourceError) else sources.friendly_error(exc)
        self.close()

    def close(self) -> None:
        while self._closers:
            try:
                self._closers.pop()()
            except Exception:  # noqa: BLE001 - already finished
                pass

    # -------------------------------------------------------- what to send

    def _start(self) -> Iterator[bytes]:
        request = self._request
        jobs.validate(request)
        probe = sources.get_probe(request["probe_id"])
        kind, index, height = request["kind"], request.get("item") or 0, request.get("height")
        name = jobs.safe_name(probe["title"])
        if kind == "zip":
            self.filename = f"{name}.zip"
            return self._album(probe, height)
        item = probe["items"][index]
        if len(probe["items"]) > 1:
            name += f" {index + 1}"
        if kind == "image":
            chunks = self._fetch(item["url"])
            head = next(chunks, b"")
            self.filename = name + jobs.content_ext(head, jobs.image_ext(item["url"]))
            return _join(head, chunks)

        clip = None
        if request.get("start") is not None:
            clip = (request["start"], min(request["end"], item.get("duration") or request["end"]))
            name += f" [{jobs.stamp(clip[0])}-{jobs.stamp(clip[1])}]"
        seconds = clip[1] - clip[0] if clip else item.get("duration")
        self.filename = f"{name}.mp4"
        if kind == "tweet_video":
            self.filename = f"{name} (post).mp4"
            png, args = jobs.post_video(request, item, clip, X264)
            return self._ffmpeg([*args, *MP4], seconds, png)
        if kind == "video" and not clip and item["source"] == "direct":
            return self._fetch(jobs._variant(item, height)["url"])

        audio = kind == "audio"
        if audio:
            self.filename = f"{name}.mp3"
        encode = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", *X264, *jobs.AAC]
        for attempt in range(5):
            try:
                # The first try reuses the links found when the page looked the video up.
                inputs = jobs._streams(probe, item, height, audio_only=audio, known=not attempt)
                if audio:
                    output = MP3
                else:
                    # Copying is quick and exact. A format that doesn't fit in an MP4 is converted.
                    convert = clip or (attempt > 1 and probe["platform"] != "youtube")
                    # Segmented streams carry AAC in a form MP4 can't hold as it is.
                    copy = ["-c", "copy", *(["-bsf:a", "aac_adtstoasc"] if ".m3u8" in inputs[-1]["url"] and attempt < 4 else [])]
                    output = ["-map", "0:v:0", "-map", f"{len(inputs) - 1}:a:0?",
                              *(encode if convert else copy), *MP4]
                return self._ffmpeg(jobs._cut(inputs, clip, output), None if audio else seconds)
            except SourceError:
                self.close()
                if attempt == 4:
                    raise
        raise AssertionError("unreachable")

    def _fetch(self, url: str, count_total: bool = True) -> Iterator[bytes]:
        # Without compression the size the site reports is the size of the file.
        manager = httpx.stream("GET", url, headers={"User-Agent": sources.UA, "Accept-Encoding": "identity"},
                               timeout=30, follow_redirects=True)
        response = manager.__enter__()
        self._closers.append(lambda: manager.__exit__(None, None, None))
        if response.status_code >= 400:
            raise SourceError("The site refused the download. Fetch the link again.")
        if count_total and "content-encoding" not in response.headers:
            self.total = int(response.headers.get("content-length") or 0) or None
        return response.iter_bytes(CHUNK)

    def _ffmpeg(self, args: list[str], seconds: float | None, card: bytes | None = None) -> Iterator[bytes]:
        process = subprocess.Popen(
            [os.environ.get("FFMPEG", "ffmpeg"), "-hide_banner", "-loglevel", "error", *args],
            stdin=subprocess.PIPE if card else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self._closers.append(process.kill)
        said: list[bytes] = []

        def listen() -> None:
            for line in process.stderr:
                said.append(line[-400:])
                del said[:-3]

        def feed() -> None:
            try:
                process.stdin.write(card)
                process.stdin.close()
            except OSError:
                pass  # ffmpeg stopped early; its exit code tells the story

        listener = threading.Thread(target=listen, daemon=True)
        listener.start()
        if card:
            threading.Thread(target=feed, daemon=True).start()
        watchdog = threading.Timer(jobs.STALL_SECONDS, process.kill)
        watchdog.start()

        def check() -> None:
            if process.wait() and self.state != "error":  # a cancelled download was stopped on purpose
                listener.join(2)
                raise SourceError(jobs.ffmpeg_message([line.decode(errors="replace") for line in said]))

        # ffmpeg writes a header before any picture, so wait for more than that.
        head = b""
        try:
            while len(head) < 64 * 1024:
                piece = process.stdout.read1(CHUNK)
                if not piece:
                    check()
                    break
                head += piece
        finally:
            watchdog.cancel()
        if not head:
            raise SourceError("Processing the video failed: no output")
        if seconds:
            head = with_duration(head, seconds)

        def rest() -> Iterator[bytes]:
            while piece := process.stdout.read1(CHUNK):
                yield piece
            check()

        return _join(head, rest())

    def _album(self, probe: dict, height: int | None) -> Iterator[bytes]:
        if any(item["source"] != "direct" for item in probe["items"]):
            raise SourceError("This post can't be saved as an album.")
        out = _Outbox()

        def parts() -> Iterator[bytes]:
            with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as archive:
                for number, item in enumerate(probe["items"], 1):
                    image = item["type"] == "image"
                    url = item["url"] if image else jobs._variant(item, height)["url"]
                    chunks = self._fetch(url, count_total=False)
                    head = next(chunks, b"")
                    ending = jobs.content_ext(head, jobs.image_ext(url)) if image else ".mp4"
                    with archive.open(f"{number:02d}{ending}", "w", force_zip64=True) as entry:
                        for chunk in _join(head, chunks):
                            entry.write(chunk)
                            yield out.take()
                    self.close()
            yield out.take()

        body = parts()
        return _join(next(body), body)


class _Outbox:
    """A write-only file for zipfile that hands over what was written."""

    def __init__(self):
        self.data = bytearray()

    def write(self, data) -> int:
        self.data += data
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = bytes(self.data)
        self.data.clear()
        return data


def _join(head: bytes, rest: Iterator[bytes]) -> Iterator[bytes]:
    if head:
        yield head
    for chunk in rest:
        if chunk:
            yield chunk


def with_duration(head: bytes, seconds: float) -> bytes:
    """Add the length (an `mehd` box) to a streamed MP4, so players show it from the start."""
    moov, mvhd, mvex = (head.find(name) - 4 for name in (b"moov", b"mvhd", b"mvex"))
    if min(moov, mvhd, mvex) < 0 or head[mvhd + 8] != 0:
        return head
    timescale = struct.unpack_from(">I", head, mvhd + 20)[0]
    box = struct.pack(">I4sII", 16, b"mehd", 0, min(round(seconds * timescale), 0xFFFFFFFF))
    out = bytearray(head)
    for start in (moov, mvex):
        struct.pack_into(">I", out, start, struct.unpack_from(">I", out, start)[0] + len(box))
    out[mvex + 8:mvex + 8] = box
    return bytes(out)


# ------------------------------------------------------------------- registry

_downloads: dict[str, Download] = {}
_lock = threading.Lock()


def sweep() -> None:
    now = time.time()
    for download in list(_downloads.values()):
        idle = now - download.touched
        if download.state == "ready" and idle > OPEN_SECONDS:
            download.fail(SourceError("The download wasn't collected in time. Try again."))
        if download.state == "sending" and idle > 900:
            download.fail(SourceError("The download stopped moving."))
        if not download.active and idle > 300:
            _downloads.pop(download.id, None)


def create(request: dict, visitor: str) -> Download:
    sweep()
    with _lock:
        active = [d for d in _downloads.values() if d.active]
        if len(active) >= MAX_DOWNLOADS:
            raise SourceError("The website is busy. Try again in a minute.")
        if sum(d.visitor == visitor for d in active) >= PER_VISITOR:
            raise SourceError(f"You already have {PER_VISITOR} downloads running. Wait for one to finish.")
        download = Download(request, visitor)
        _downloads[download.id] = download
    download.open()
    return download


def get(download_id: str) -> Download | None:
    return _downloads.get(download_id)


def close_all() -> None:
    for download in _downloads.values():
        download.close()
