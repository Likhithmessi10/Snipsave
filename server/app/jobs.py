"""Background downloads: whole files, exact clips, audio, albums and tweet videos."""
from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
import uuid
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import yt_dlp

from . import sources
from .sources import SourceError

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
KEEP_SECONDS = int(os.environ.get("KEEP_MINUTES", "60")) * 60
MAX_ACTIVE = int(os.environ.get("MAX_QUEUE", "12"))
STALL_SECONDS = 90  # give up when ffmpeg produces nothing for this long
MAX_CARD_BYTES = 12 * 1024 * 1024
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
AAC = ["-c:a", "aac", "-b:a", "192k"]


class Cancelled(Exception):
    pass


class Stalled(SourceError):
    pass


@dataclass
class Job:
    request: dict
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: str = "queued"          # queued | running | done | error | cancelled
    stage: str = "Waiting"
    progress: float | None = None   # 0..1, None while unknown
    error: str | None = None
    file: Path | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    work: Callable[[Job], Path] | None = None   # what to do instead of a download
    after: Callable[[], None] | None = None

    @property
    def folder(self) -> Path:
        return DATA / self.id

    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled

    def view(self) -> dict:
        return {"id": self.id, "status": self.status, "stage": self.stage, "progress": self.progress,
                "error": self.error, "filename": self.file.name if self.file else None,
                "size": self.file.stat().st_size if self.file and self.file.exists() else None}


_jobs: dict[str, Job] = {}
_pool = ThreadPoolExecutor(max_workers=int(os.environ.get("WORKERS", "2")))


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def submit(request: dict) -> Job:
    validate(request)
    return _start(Job(request))


def submit_work(work: Callable[[Job], Path], after: Callable[[], None]) -> Job:
    """A job that isn't a download. after() runs however it ends."""
    return _start(Job({}, work=work, after=after))


def _start(job: Job) -> Job:
    if sum(j.status in ("queued", "running") for j in _jobs.values()) >= MAX_ACTIVE:
        raise SourceError("The server is busy. Try again in a minute.")
    _jobs[job.id] = job
    _pool.submit(_run, job)
    return job


def validate(request: dict) -> None:
    probe = sources.get_probe(request["probe_id"])
    kind, index = request["kind"], request.get("item") or 0
    if kind != "zip":
        if not 0 <= index < len(probe["items"]):
            raise SourceError("That item isn't in this post.")
        item = probe["items"][index]
        if (kind == "image") != (item["type"] == "image"):
            raise SourceError("That format isn't available for this item.")
    start, end = request.get("start"), request.get("end")
    if (start is None) != (end is None):
        raise SourceError("A clip needs both a start and an end.")
    if start is not None:
        duration = probe["items"][index].get("duration")
        if start < 0 or end - start < 0.1:
            raise SourceError("The clip's end must come after its start.")
        if duration and start >= duration:
            raise SourceError("The clip starts after the video ends.")
    if kind == "tweet_video":
        decode_card(request.get("card") or "", request.get("hole") or {})


def _run(job: Job) -> None:
    try:
        job.check()
        job.status, job.stage = "running", "Starting"
        job.folder.mkdir(parents=True, exist_ok=True)
        job.file = (job.work or _produce)(job)
        job.status, job.stage, job.progress = "done", "Ready", 1.0
    except Cancelled:
        job.status, job.stage = "cancelled", "Cancelled"
    except Exception as exc:  # noqa: BLE001 - the user must always get an answer
        if job.cancel.is_set():
            job.status, job.stage = "cancelled", "Cancelled"
        else:
            job.status = "error"
            job.error = str(exc) if isinstance(exc, SourceError) else sources.friendly_error(exc)
    finally:
        job.finished = time.time()
        if job.after:
            job.after()
        if job.status != "done":
            shutil.rmtree(job.folder, ignore_errors=True)


def _produce(job: Job) -> Path:
    request = job.request
    probe = sources.get_probe(request["probe_id"])
    kind, height = request["kind"], request.get("height")
    if kind == "zip":
        return _album(job, probe)

    item = probe["items"][request.get("item") or 0]
    name = safe_name(probe["title"])
    if len(probe["items"]) > 1:
        name += f" {(request.get('item') or 0) + 1}"

    if kind == "image":
        job.stage = "Downloading"
        return name_by_content(_fetch(job, item["url"], job.folder / (name + image_ext(item["url"]))))

    clip = None
    if request.get("start") is not None:
        end = min(request["end"], item.get("duration") or request["end"])
        clip = (request["start"], end)
        name += f" [{stamp(clip[0])}-{stamp(clip[1])}]"

    if kind == "tweet_video":
        return _tweet_video(job, item, clip, job.folder / f"{name} (post).mp4")
    if kind == "audio":
        return _audio(job, probe, item, clip, job.folder / f"{name}.mp3")

    target = job.folder / f"{name}.mp4"
    if clip:
        job.stage = "Cutting the clip"

        def cut() -> Path:
            inputs = _streams(probe, item, height)
            return _ffmpeg(job, _cut(inputs, clip, ["-map", "0:v:0", "-map", f"{len(inputs) - 1}:a:0?",
                                                   "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                                                   *X264, *AAC, "-movflags", "+faststart"]),
                           target, clip[1] - clip[0])
        return _retry(job, cut)
    if item["source"] == "direct":
        job.stage = "Downloading"
        return _fetch(job, _variant(item, height)["url"], target)
    return _retry(job, lambda: _ytdlp(job, probe["url"], target, sources.format_options(height)))


# ------------------------------------------------------------- building blocks

def _retry(job: Job, work, attempts: int = 5) -> Path:
    """Repeat with freshly issued links.

    Sites tie media links to the address that asked for them, and mobile and shared
    connections can change address between the lookup and the download.
    """
    for left in range(attempts - 1, -1, -1):
        try:
            return work()
        except (SourceError, yt_dlp.utils.YoutubeDLError) as exc:
            job.check()
            refused = isinstance(exc, SourceError) or "403" in str(exc)
            if not left or isinstance(exc, Stalled) or not refused:
                raise
            time.sleep(1)
    raise AssertionError("unreachable")


def _variant(item: dict, height: int | None) -> dict:
    """Largest variant not above the requested height."""
    variants = item["variants"]
    return next((v for v in variants if not height or v["height"] <= height), variants[-1])


def _streams(probe: dict, item: dict, height: int | None, audio_only: bool = False,
             known: bool = False) -> list[dict]:
    """URLs ffmpeg can read: [video+audio] or [video, audio]."""
    if item["source"] == "direct":
        return [{"url": _variant(item, height)["url"], "headers": {}}]
    options = sources.clip_options(probe["platform"], height, audio_only)
    info = sources.reselect(probe, **options) if known else None
    info = info or sources.extract(probe["url"], **options)
    chosen = info.get("requested_formats") or [info]
    return [{"url": f["url"], "headers": f.get("http_headers") or {}} for f in chosen]


def _cut(inputs: list[dict], clip: tuple[float, float] | None, output: list[str]) -> list[str]:
    args: list[str] = []
    for stream in inputs:
        if clip:
            args += ["-ss", f"{clip[0]:.3f}"]
        if stream["headers"]:
            args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in stream["headers"].items())]
        if ".m3u8" in stream["url"]:
            # By default a refused segment is skipped, leaving a gap in the clip.
            args += ["-seg_max_retry", "10"]
            if os.environ.get("OLD_FFMPEG"):
                # 7.1.1 wrongly rejects YouTube's audio segments over their file extension.
                args += ["-extension_picky", "0"]
        elif stream["url"].startswith("http"):
            args += ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"]
        args += ["-i", stream["url"]]
    if clip:
        args += ["-t", f"{clip[1] - clip[0]:.3f}"]
    return args + output


def _ffmpeg(job: Job, args: list[str], target: Path, seconds: float | None) -> Path:
    job.progress = 0.0 if seconds else None
    command = [os.environ.get("FFMPEG", "ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
               *args, "-progress", "pipe:1", "-nostats", str(target)]
    log = job.folder / "ffmpeg.log"
    with open(log, "wb") as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True)
        # A watcher rather than a check in the read loop: ffmpeg prints nothing while it connects.
        finished, stalled = threading.Event(), threading.Event()
        moved = [time.monotonic(), 0]  # when output last grew, and how far it had got

        def watch() -> None:
            while not finished.wait(0.3):
                if time.monotonic() - moved[0] > STALL_SECONDS:
                    stalled.set()
                if job.cancel.is_set() or stalled.is_set():
                    process.kill()
                    return

        threading.Thread(target=watch, daemon=True).start()
        try:
            for line in process.stdout:
                match = re.match(r"out_time_us=(\d+)", line)
                if match and int(match.group(1)) > moved[1]:
                    moved[:] = [time.monotonic(), int(match.group(1))]
                    if seconds:
                        job.progress = min(moved[1] / 1e6 / seconds, 0.99)
            code = process.wait()
        finally:
            finished.set()
    job.check()
    if stalled.is_set():
        raise Stalled("The video stopped arriving. Try again, or choose 1080p or lower: "
                          "clips above that need a recent ffmpeg on the server.")
    if code or not target.exists() or not target.stat().st_size:
        raise SourceError(ffmpeg_message(log.read_text(errors="replace").strip().splitlines()))
    return target


def ffmpeg_message(lines: list[str]) -> str:
    # Drop URLs: signed media addresses are noise to a reader.
    last = re.sub(r"https?://\S+", "the media server", lines[-1].strip()) if lines else "no output"
    return f"Processing the video failed: {last[:200]}"


def _fetch(job: Job, url: str, target: Path, share: tuple[float, float] = (0.0, 1.0)) -> Path:
    base, span = share
    with httpx.stream("GET", url, headers={"User-Agent": sources.UA}, timeout=30,
                      follow_redirects=True) as response:
        if response.status_code >= 400:
            raise SourceError("The site refused the download. Fetch the link again.")
        total, done = int(response.headers.get("content-length") or 0), 0
        with open(target, "wb") as out:
            for chunk in response.iter_bytes(256 * 1024):
                job.check()
                out.write(chunk)
                done += len(chunk)
                if total:
                    job.progress = base + span * min(done / total, 1)
    return target


def _ytdlp(job: Job, url: str, target: Path, options: dict) -> Path:
    done: dict[str, int] = {}
    expected: dict[str, float] = {}

    def on_progress(event: dict) -> None:
        job.check()
        info = event.get("info_dict") or {}
        parts = info.get("requested_formats") or [info]
        for part in parts:
            size = part.get("filesize") or part.get("filesize_approx")
            if size:
                expected.setdefault(part.get("format_id"), size)
        key = info.get("format_id")
        total = event.get("total_bytes") or event.get("total_bytes_estimate")
        if total:
            expected[key] = total
        done[key] = event.get("downloaded_bytes") or 0
        job.stage = "Downloading"
        overall = sum(expected.values())
        if overall:
            job.progress = max(job.progress or 0, min(sum(done.values()) / overall, 0.99))

    def on_postprocess(event: dict) -> None:
        job.check()
        if event.get("status") == "started":
            job.stage = "Finishing"

    template = str(job.folder / "media.%(ext)s")
    settings = sources.ydl_options(outtmpl=template, progress_hooks=[on_progress],
                                   postprocessor_hooks=[on_postprocess],
                                   **sources.js_options(url), **options)
    # Seed both stream sizes so the bar doesn't fill once per stream.
    with yt_dlp.YoutubeDL(settings) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("entries") is not None:
            info = next(e for e in info["entries"] if e)
        for part in info.get("requested_formats") or [info]:
            size = part.get("filesize") or part.get("filesize_approx")
            if size:
                expected[part.get("format_id")] = size
        job.check()
        ydl.process_info(info)
    produced = [p for p in job.folder.iterdir() if p.stem == "media" and p.suffix != ".part"]
    if not produced:
        raise SourceError("The download finished without a file.")
    result = max(produced, key=lambda p: p.stat().st_size)
    return result.rename(target.with_suffix(result.suffix))


def _audio(job: Job, probe: dict, item: dict, clip, target: Path) -> Path:
    job.stage = "Extracting audio"
    if item["source"] == "ytdlp" and not clip:
        return _retry(job, lambda: _ytdlp(job, probe["url"], target, {
            "format": "ba/b",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                "preferredquality": "0"}]}))
    seconds = clip[1] - clip[0] if clip else item.get("duration")
    return _retry(job, lambda: _ffmpeg(
        job, _cut(_streams(probe, item, None, audio_only=True), clip, ["-vn", "-c:a", "libmp3lame", "-q:a", "0"]),
        target, seconds))


def _album(job: Job, probe: dict) -> Path:
    if any(item["source"] != "direct" for item in probe["items"]):
        raise SourceError("This post can't be saved as an album.")
    job.stage = "Downloading album"
    count, name = len(probe["items"]), safe_name(probe["title"])
    target = job.folder / f"{name}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as archive:
        for i, item in enumerate(probe["items"]):
            image = item["type"] == "image"
            url = item["url"] if image else _variant(item, job.request.get("height"))["url"]
            part = job.folder / f"{i + 1:02d}{image_ext(url) if image else '.mp4'}"
            _fetch(job, url, part, (i / count, 1 / count))
            part = name_by_content(part) if image else part
            archive.write(part, part.name)
            part.unlink()
    return target


# ----------------------------------------------------------- video inside tweet

def decode_card(data_url: str, hole: dict) -> tuple[bytes, int, int, dict]:
    """The browser draws the post as a PNG with a transparent window for the video."""
    prefix = "data:image/png;base64,"
    if not data_url.startswith(prefix) or len(data_url) > MAX_CARD_BYTES * 4 // 3:
        raise SourceError("The post image is missing or too large.")
    try:
        png = base64.b64decode(data_url[len(prefix):], validate=True)
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            raise ValueError
        width, height = struct.unpack(">II", png[16:24])
        box = {k: int(hole[k]) for k in ("x", "y", "w", "h")}
    except (binascii.Error, ValueError, KeyError, TypeError, struct.error) as exc:
        raise SourceError("The post image is damaged.") from exc
    inside = (box["x"] >= 0 and box["y"] >= 0 and box["w"] >= 16 and box["h"] >= 16
              and box["x"] + box["w"] <= width and box["y"] + box["h"] <= height)
    if width > 2400 or height > 6000 or width % 2 or height % 2 or not inside:
        raise SourceError("The post image has an unusable size.")
    return png, width, height, box


def post_video(request: dict, item: dict, clip, x264: list[str], card: str = "pipe:0") -> tuple[bytes, list[str]]:
    """The post image and the ffmpeg arguments that place the video in it."""
    if item["source"] != "direct":
        raise SourceError("The post's text couldn't be read, so only the plain video is available.")
    png, width, height, box = decode_card(request["card"], request["hole"])
    inputs = _streams(item=item, probe={}, height=request.get("height"))
    graph = (f"[0:v]scale={box['w']}:{box['h']}:flags=lanczos,setsar=1,"
             f"pad={width}:{height}:{box['x']}:{box['y']}:black[base];"
             f"[base][1:v]overlay=0:0,format=yuv420p[v]")
    # -t must follow every input, or ffmpeg applies it to the card instead of the output.
    args = _cut(inputs, clip, [])
    limit = []
    if clip:
        args, limit = args[:-2], args[-2:]
    if card == "pipe:0":
        args += ["-f", "image2pipe", "-c:v", "png"]
    return png, args + ["-i", card, *limit, "-filter_complex", graph, "-map", "[v]", "-map", "0:a:0?", *x264, *AAC]


def _tweet_video(job: Job, item: dict, clip, target: Path) -> Path:
    card = job.folder / "card.png"
    png, args = post_video(job.request, item, clip, X264, str(card))
    card.write_bytes(png)
    job.request["card"] = ""  # free the memory
    job.stage = "Putting the video in the post"
    result = _ffmpeg(job, args + ["-movflags", "+faststart"], target,
                     clip[1] - clip[0] if clip else item.get("duration"))
    card.unlink(missing_ok=True)
    return result


# --------------------------------------------------------------------- helpers

def safe_name(title: str) -> str:
    """Plain letters instead of decorative ones, and short enough for every phone and computer."""
    name = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", title))
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f#%]', "", name).strip(" .")
    # Android and Linux allow 255 bytes, not letters: an emoji takes 4 and a Hindi letter 3.
    # The rest is room for clip times, numbering and temporary endings.
    name = name[:80].encode()[:140].decode(errors="ignore")
    return name.strip(" .\u200d") or "video"


def stamp(seconds: float) -> str:
    whole = int(seconds)
    hours, minutes, secs = whole // 3600, whole % 3600 // 60, whole % 60
    return f"{hours}.{minutes:02d}.{secs:02d}" if hours else f"{minutes}.{secs:02d}"


def image_ext(url: str) -> str:
    match = re.search(r"\.(jpe?g|png|webp|heic)(?:$|\?)", url.lower())
    return "." + match.group(1) if match else ".jpg"


def content_ext(head: bytes, otherwise: str) -> str:
    return (".jpg" if head.startswith(b"\xff\xd8") else ".png" if head.startswith(b"\x89PNG")
            else ".webp" if head[8:12] == b"WEBP" else ".heic" if head[4:8] == b"ftyp" else otherwise)


def name_by_content(path: Path) -> Path:
    """Instagram serves JPEGs from .png and .webp addresses; galleries trust the extension."""
    with open(path, "rb") as file:
        kind = content_ext(file.read(12), path.suffix)
    return path if kind == path.suffix else path.rename(path.with_suffix(kind))


def sweep() -> None:
    """Drop finished jobs and any folder left by an earlier run."""
    now = time.time()
    for job in list(_jobs.values()):
        if job.finished and now - job.finished > KEEP_SECONDS:
            shutil.rmtree(job.folder, ignore_errors=True)
            _jobs.pop(job.id, None)
    if DATA.is_dir():
        for folder in DATA.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", folder.name) and folder.name not in _jobs:
                shutil.rmtree(folder, ignore_errors=True)


def cancel_all() -> None:
    for job in _jobs.values():
        job.cancel.set()
