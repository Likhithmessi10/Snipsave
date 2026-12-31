"""The optional watermark remover: fetching it, and using it on a saved video or photo.

ffmpeg cuts the marked areas out of the video as small raw pictures, the add-on (cleaner/) rebuilds them, and a
second ffmpeg lays them back over the original.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from . import jobs, sources
from .sources import SourceError

ABOUT = json.loads((Path(__file__).parent / "cleaner.json").read_text("utf-8"))
HOME = os.environ.get("CLEANER_URL", f"https://github.com/Likhithmessi10/Snipsave/releases/download/cleaner-{ABOUT['version']}/")
VIDEOS, PHOTOS = {".mp4", ".webm", ".mkv", ".mov"}, {".jpg", ".jpeg", ".png", ".webp"}
SAMPLES = 16            # frames compared to find a mark's shape
CHUNK = 8               # frames worked on together
TILE = 240_000          # pixels rebuilt per area and frame; larger areas are worked on smaller
MAX_AREAS = 6
ID = re.compile(r"[0-9a-f]{32}")
_fetching = threading.Lock()


# ------------------------------------------------------------------- the add-on

def _device() -> str | None:
    small, machine = struct.calcsize("P") == 4, platform.machine().lower()
    if sys.platform == "win32":
        return "windows-x64" if machine in ("amd64", "x86_64") and not small else None
    if machine in ("aarch64", "arm64", "armv8l", "armv7l", "arm"):
        return "android-arm" if small else "android-arm64"
    return "android-x64" if machine == "x86_64" and not small else None


def _home() -> Path:
    return Path(os.environ["UPDATE_DIR"]).parent / "cleaner"


def _folder() -> Path:
    return _home() / str(ABOUT["version"])


def _packs() -> list[dict]:
    """The two downloads this device needs, or none if it isn't supported."""
    own = ABOUT["files"].get(_device() or "")
    return [own, ABOUT["model"]] if own else []


def _installed() -> bool:
    return bool(_packs()) and all((_folder() / part).exists() for pack in _packs() for part in pack["parts"])


_getting: dict = {}      # {"done": bytes, "stop": bool} while the add-on downloads
_problem = ""


def status() -> dict:
    ready, size = _installed(), sum(pack["size"] for pack in _packs())
    return {"available": bool(size), "installed": ready, "size": size, "older": not ready and _home().is_dir() and any(_home().iterdir()) and not _getting,
            "progress": min(_getting["done"] / size, .99) if _getting else None, "problem": _problem}


def install() -> dict:
    """Start the download; status() tells how it goes."""
    global _problem
    if not _packs():
        raise SourceError("The watermark remover doesn't run on this device.")
    with _fetching:
        if not _getting and not _installed():
            _problem = ""
            _getting.update(done=0, stop=False)
            threading.Thread(target=_get, daemon=True).start()
    return status()


def _get() -> None:
    global _problem
    fresh = _home() / "new"
    try:
        shutil.rmtree(fresh, ignore_errors=True)
        fresh.mkdir(parents=True)
        if shutil.disk_usage(fresh).free < 400_000_000:
            raise SourceError("There isn't enough free space. Free up about 400 MB and try again.")
        for pack in _packs():
            _fetch(pack, fresh)
        shutil.rmtree(_folder(), ignore_errors=True)
        fresh.rename(_folder())
        for old in _home().iterdir():
            if old != _folder():
                shutil.rmtree(old, ignore_errors=True) if old.is_dir() else _delete(old)
    except SourceError as exc:
        _problem = str(exc)
    except httpx.HTTPError:
        _problem = "The watermark remover couldn't be downloaded. Check your connection and try again."
    except (OSError, zipfile.BadZipFile):
        _problem = "The watermark remover couldn't be saved. Check your free space and try again."
    finally:
        shutil.rmtree(fresh, ignore_errors=True)
        _getting.clear()


def _fetch(pack: dict, folder: Path) -> None:
    file, seen = folder / pack["file"], hashlib.sha256()
    with httpx.stream("GET", HOME + pack["file"], timeout=httpx.Timeout(30, connect=25), follow_redirects=True) as answer, open(file, "wb") as out:
        answer.raise_for_status()
        for piece in answer.iter_bytes(1 << 16):
            if _getting["stop"]:
                raise SourceError("")
            out.write(piece)
            seen.update(piece)
            _getting["done"] += len(piece)
    if seen.hexdigest() != pack["sha256"]:
        raise SourceError("The watermark remover arrived damaged. Try again.")
    with zipfile.ZipFile(file) as opened:
        for part in pack["parts"]:
            opened.extract(part, folder)
    _delete(file)


def uninstall() -> dict:
    global _problem
    _problem = ""
    if _getting:
        _getting["stop"] = True
        return status()
    with _fetching:
        if any(source.busy for source in _open.values()):
            raise SourceError("Wait until the watermark is removed, then try again.")
        _unload()
        shutil.rmtree(_home(), ignore_errors=True)
    return status()


class Tool:
    """The add-on's library, and the network it runs."""

    def __init__(self):
        folder, whole, any_ = _folder(), ctypes.c_int, ctypes.c_void_p
        for pack in _packs():   # checked again because these files are about to run
            for part, wanted in pack["parts"].items():
                with open(folder / part, "rb") as file:
                    if _digest(file) != wanted:
                        raise SourceError("The watermark remover is damaged. Uninstall it in Settings, then get it again.")
        parts = _packs()[0]["parts"]
        self.libraries = []
        for part in sorted(parts, key=lambda name: (not name.startswith("msvcp140."), not name.startswith("msvcp"), "onnx" not in name)):
            self.libraries.append(ctypes.CDLL(str(folder / part)))
        runtime, tool = self.libraries[-2:]
        tool.find.argtypes, tool.find.restype = [any_, whole, whole, whole, any_, any_, any_], whole
        tool.space.argtypes, tool.space.restype = [whole, whole], whole
        tool.prepare.argtypes, tool.prepare.restype = [any_, whole, whole, any_], whole
        tool.fill.argtypes, tool.fill.restype = [any_, any_, any_, whole], None
        path = ctypes.c_wchar_p if sys.platform == "win32" else ctypes.c_char_p
        tool.brain_open.argtypes, tool.brain_open.restype = [any_, any_, path, whole], ctypes.c_char_p
        tool.brain_close.argtypes, tool.brain_close.restype = [any_], None
        tool.paint_space.argtypes, tool.paint_space.restype = [whole, whole], whole
        tool.paint_prepare.argtypes, tool.paint_prepare.restype = [any_, any_, whole, whole, any_], None
        tool.paint_room.argtypes, tool.paint_room.restype = [any_, whole], whole
        tool.paint.argtypes, tool.paint.restype = [any_, any_, any_, whole, whole, whole, any_], whole
        runtime.OrtGetApiBase.restype = any_
        self.runtime, self.library = runtime, tool
        self.brain, self.used, self.failed = None, time.time(), False
        self.lock = threading.Lock()

    def think(self):
        """The network, ready to paint; None if this device can't hold it, so the simpler filling takes over."""
        with self.lock:
            self.used = time.time()
            if not self.brain and not self.failed:
                _full_speed()
                brain, model = ctypes.create_string_buffer(self.library.brain_size()), str(_folder() / "model.onnx")
                threads = max(1, min((os.cpu_count() or 2) - 1, 8 if sys.platform == "win32" else 4))   # one core stays free, so the device still responds
                wrong = self.library.brain_open(brain, self.runtime.OrtGetApiBase(), model if sys.platform == "win32" else os.fsencode(model), threads)
                if wrong:
                    self.failed = True
                    self.library.brain_close(brain)
                    print("CLEANER", wrong.decode(errors="replace"), file=sys.stderr, flush=True)
                else:
                    self.brain = brain
            return self.brain

    def rest(self) -> None:
        with self.lock:
            if self.brain:
                self.library.brain_close(self.brain)
                self.brain = None


def _digest(file) -> str:
    seen = hashlib.sha256()
    while piece := file.read(1 << 20):
        seen.update(piece)
    return seen.hexdigest()


def _full_speed() -> None:
    """Windows runs programs without a window on its slow cores, which makes this take more than twice as long."""
    if sys.platform != "win32":
        return
    class Throttling(ctypes.Structure):
        _fields_ = [("version", ctypes.c_ulong), ("control", ctypes.c_ulong), ("state", ctypes.c_ulong)]
    wish, kernel = Throttling(1, 1, 0), ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.SetProcessInformation(ctypes.c_void_p(kernel.GetCurrentProcess()), 4, ctypes.byref(wish), ctypes.sizeof(wish))


_loaded = None


def _tool() -> Tool:
    global _loaded
    with _fetching:
        if not _loaded:
            if not _installed():
                raise SourceError("Get the watermark remover in Settings first.")
            _loaded = Tool()
        _loaded.used = time.time()
        return _loaded


def _unload() -> None:
    global _loaded
    if not _loaded:
        return
    _loaded.rest()
    if sys.platform == "win32":   # Windows can't delete a library in use
        free = ctypes.windll.kernel32.FreeLibrary
        free.argtypes = [ctypes.c_void_p]
        for library in reversed(_loaded.libraries):
            free(library._handle)
    _loaded = None


def _delete(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


# ------------------------------------------------------------- the file to clean

def _ffmpeg(*args) -> list[str]:
    return [os.environ.get("FFMPEG", "ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *map(str, args)]


def _run(*args, timeout: float = 90) -> bytes:
    try:
        done = subprocess.run(_ffmpeg(*args), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise SourceError("Reading the file took too long.") from exc
    if done.returncode:
        raise SourceError(jobs.ffmpeg_message(done.stderr.decode(errors="replace").strip().splitlines()))
    return done.stdout


class Source:
    """A copy of a saved file, kept while someone marks the watermarks in it."""

    def __init__(self, name: str):
        self.id = uuid.uuid4().hex
        self.name = Path(name)
        self.kind = self.name.suffix.lower()
        if self.kind not in VIDEOS | PHOTOS:
            raise SourceError("Watermarks can be removed from videos and photos only.")
        self.photo = self.kind in PHOTOS
        self.folder = jobs.DATA / f"edit-{self.id}"
        self.path = self.folder / f"source{self.kind}"
        self.busy = 0
        self.used = time.time()
        self.sampled = threading.Event()
        self.duration, self.rate, self.full, self.aac = 0.0, "25", False, True
        self.width = self.height = 0

    def read(self) -> None:
        """Learn what the file is. ffmpeg describes a file on its way to complaining that there's no output."""
        said = subprocess.run([os.environ.get("FFMPEG", "ffmpeg"), "-hide_banner", "-nostdin", "-i", str(self.path)],
                              capture_output=True, timeout=60).stderr.decode(errors="replace")
        picture = re.search(r"Stream #\S+.*?: Video: (.*)", said)
        if not picture:
            raise SourceError("That file has no picture in it.")
        self.full = "yuvj" in picture[1] or "(pc" in picture[1]
        sound = re.search(r"Stream #\S+.*?: Audio: (\w+)", said)
        self.aac = bool(sound and sound[1] == "aac")
        length = re.search(r"Duration: (\d+):(\d+):([\d.]+)", said)
        if length and not self.photo:
            self.duration = int(length[1]) * 3600 + int(length[2]) * 60 + float(length[3])
        rate = re.search(r"([\d.]+) fps", picture[1])
        exact = {"23.98": "24000/1001", "29.97": "30000/1001", "59.94": "60000/1001"}
        if rate and 1 <= float(rate[1]) <= 120:
            self.rate = exact.get(rate[1], rate[1])
        # Measured on a decoded frame, which has any rotation applied.
        head = _run("-i", self.path, "-frames:v", 1, "-an", "-f", "image2pipe", "-c:v", "png", "-")[:24]
        self.width, self.height = struct.unpack(">II", head[16:24])
        if min(self.width, self.height) < 64:
            raise SourceError("That picture is too small.")
        threading.Thread(target=self._sample, daemon=True).start()

    def _sample(self) -> None:
        """Keep a few frames from all over the video, to compare."""
        def one(n: int) -> None:
            step = self.duration / SAMPLES
            quick = ["-noaccurate_seek"] if step > 10 else []   # long videos: the nearest whole frame will do
            try:
                _run(*quick, "-ss", f"{(n + .5) * step:.3f}", "-i", self.path, "-frames:v", 1, "-an", "-q:v", 2, self.folder / f"s{n:02d}.jpg")
            except (SourceError, OSError):
                pass   # the others are enough
        try:
            if not self.photo:
                with ThreadPoolExecutor(3) as pool:
                    list(pool.map(one, range(SAMPLES)))
        finally:
            self.sampled.set()

    def view(self) -> dict:
        return {"id": self.id, "width": self.width, "height": self.height, "duration": self.duration, "photo": self.photo}

    def at(self, seconds: float) -> list:
        return [] if self.photo else ["-ss", f"{max(0.0, min(seconds, self.duration - .1)):.3f}"]

    def frame(self, seconds: float) -> bytes:
        self.used = time.time()
        return _run(*self.at(seconds), "-i", self.path, "-frames:v", 1, "-an", "-vf", FIT, "-q:v", 3, "-f", "image2pipe", "-c:v", "mjpeg", "-")


# Big enough for any phone, small enough to scrub through.
FIT = "scale='min(1600,iw)':'min(1600,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
_open: dict[str, Source] = {}


def receive(name: str, body, length: int) -> Source:
    """Take the file from the app. Only one is open at a time."""
    if length <= 0:
        raise SourceError("That file is empty.")
    source = Source(name)
    if shutil.disk_usage(jobs.DATA.parent if jobs.DATA.parent.exists() else Path.cwd()).free < length * 2.5:
        raise SourceError("There isn't enough free space for this.")
    source.folder.mkdir(parents=True)
    try:
        with open(source.path, "wb") as out:
            while length:
                chunk = body.read(min(length, 1 << 20))
                if not chunk:
                    raise SourceError("The file didn't arrive whole. Try again.")
                out.write(chunk)
                length -= len(chunk)
        source.read()
    except BaseException:
        shutil.rmtree(source.folder, ignore_errors=True)
        raise
    _open[source.id] = source
    sweep(source)
    return source


def get(source_id: str) -> Source:
    source = _open.get(source_id)
    if not source:
        raise SourceError("That file was closed. Open it again from your library.")
    return source


def sweep(current: Source | None = None) -> None:
    if _loaded and time.time() - _loaded.used > 90 and not any(source.busy for source in _open.values()):
        _loaded.rest()   # the network holds a few hundred MB
    for source in list(_open.values()):
        if not source.busy and source.sampled.is_set() and (current and source is not current or time.time() - source.used > 3600):
            _open.pop(source.id, None)
            shutil.rmtree(source.folder, ignore_errors=True)
    if jobs.DATA.is_dir():
        for folder in jobs.DATA.glob("edit-*"):
            # A file still arriving isn't in the list yet, so only old strangers go.
            if folder.name[5:] not in _open and time.time() - folder.stat().st_mtime > 3600:
                shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------- cleaning

class Area:
    """One marked rectangle, and the piece of picture around it that its filling is made from."""

    def __init__(self, source: Source, box: dict):
        values = [float(box[key]) for key in ("x", "y", "w", "h")]   # shares of the picture, 0 to 1
        if not all(0 <= v <= 1 for v in values):
            raise ValueError
        wide, high = source.width, source.height
        x, y = int(values[0] * wide), int(values[1] * high)
        w, h = min(round(values[2] * wide), wide - x), min(round(values[3] * high), high - y)
        if w < 4 or h < 4:
            raise SourceError("Draw a bigger box around the watermark.")
        if w * h > wide * high * .4:
            raise SourceError("That box covers too much of the picture. Draw it closer around the watermark.")
        edge = max(48, min(max(w, h) // 2, 160))
        self.w, self.h = min(max(w + 2 * edge, 256), wide), min(max(h + 2 * edge, 256), high)
        self.x = min(max(x + w // 2 - self.w // 2, 0), wide - self.w) // 2 * 2
        self.y = min(max(y + h // 2 - self.h // 2, 0), high - self.h) // 2 * 2
        self.w, self.h = max(self.w // 2 * 2, 2), max(self.h // 2 * 2, 2)
        k = min(1.0, (TILE / (self.w * self.h)) ** .5)
        self.tw, self.th = max(int(self.w * k) // 2 * 2, 32), max(int(self.h * k) // 2 * 2, 32)
        left, top = int((x - self.x) * self.tw / self.w), int((y - self.y) * self.th / self.h)
        self.box = (left, top, min(round(w * self.tw / self.w) + 1, self.tw - left), min(round(h * self.th / self.h) + 1, self.th - top))
        self.cut = f"crop={self.w}:{self.h}:{self.x}:{self.y}"

    def prepare(self, source: Source, tool: Tool, brain) -> None:
        size, frames = self.tw * self.th, b""
        source.sampled.wait(120)
        if len(list(source.folder.glob("s*.jpg"))) >= 5:
            frames = _run("-f", "image2", "-pattern_type", "sequence", "-i", source.folder / "s%02d.jpg", "-vf",
                          f"{self.cut},scale={self.tw}:{self.th}:flags=area,format=rgb24", "-f", "rawvideo", "-")
        count = len(frames) // (size * 3)
        mask, spare = ctypes.create_string_buffer(size), ctypes.create_string_buffer(size * 5)
        library = tool.library
        self.exact = library.find(frames, count, self.tw, self.th, (ctypes.c_int * 4)(*self.box), mask, spare)
        if brain:
            self.memory = ctypes.create_string_buffer(library.paint_space(self.tw, self.th))
            library.paint_prepare(self.memory, brain, self.tw, self.th, mask)
            self.room = ctypes.create_string_buffer(library.paint_room(self.memory, CHUNK))
        else:
            self.memory = ctypes.create_string_buffer(library.space(self.tw, self.th))
            library.prepare(self.memory, self.tw, self.th, mask)


def _areas(source: Source, boxes) -> list[Area]:
    if not isinstance(boxes, list) or not boxes:
        raise SourceError("Draw a box around the watermark first.")
    if len(boxes) > MAX_AREAS:
        raise SourceError(f"Mark up to {MAX_AREAS} places at a time.")
    return [Area(source, box) for box in boxes]


def _graphs(source: Source, areas: list[Area], finish: str) -> tuple[str, str, int, int]:
    """Filters that stack the pieces into one picture, and that put the finished ones back."""
    wide, high = max(a.tw for a in areas), sum(a.th for a in areas)
    steady = "" if source.photo else f"fps={source.rate}:start_time=0,"
    many = len(areas)
    # The same colour rules both ways, so the filling matches what surrounds it.
    out = f"{steady}split={many}" + "".join(f"[i{n}]" for n in range(many))
    out += "".join(f";[i{n}]{a.cut},scale={a.tw}:{a.th}:flags=area:in_color_matrix=bt709,format=rgb24,pad={wide}:{a.th}[o{n}]" for n, a in enumerate(areas))
    out += ";" + "".join(f"[o{n}]" for n in range(many)) + (f"vstack=inputs={many}" if many > 1 else "null")

    colour = "format=rgba" if source.photo else f"out_color_matrix=bt709:out_range={'pc' if source.full else 'tv'},format=yuva420p"
    base = "format=rgb24" if source.photo else f"{steady}format={'yuvj420p' if source.full else 'yuv420p'}"
    back = f"[0:v]{base}[v0];[1:v]split={many}" + "".join(f"[p{n}]" for n in range(many))
    top = 0
    for n, a in enumerate(areas):
        size = f"scale={a.w}:{a.h}:flags=bicubic" + ("," if source.photo else ":") + colour
        back += (f";[p{n}]crop={a.tw}:{a.th}:0:{top},{size}[c{n}];[v{n}][c{n}]overlay={a.x}:{a.y}:eof_action=pass:"
                 f"format={'rgb' if source.photo else 'yuv420'}[v{n + 1}]")
        top += a.th
    return out, back + f";[v{many}]{finish}[v]", wide, high


def _clean(source: Source, areas: list[Area], start: list, limit: list, finish: str, output: list, each=None) -> None:
    """Run both ffmpegs with the add-on between them. each(n) is called after every frame."""
    tool = _tool()
    brain = tool.think()
    source.used = time.time()
    with ThreadPoolExecutor(min(len(areas), os.cpu_count() or 1)) as pool:
        list(pool.map(lambda area: area.prepare(source, tool, brain), areas))
        cut, back, wide, high = _graphs(source, areas, finish)
        log = source.folder / f"{uuid.uuid4().hex}.log"
        with open(log, "wb") as errors:
            reader = subprocess.Popen(_ffmpeg(*start, "-i", source.path, *limit, "-an", "-filter_complex", cut, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"),
                                      stdout=subprocess.PIPE, stderr=errors)
            writer = subprocess.Popen(_ffmpeg(*start, "-i", source.path, "-f", "rawvideo", "-pix_fmt", "rgba", "-video_size", f"{wide}x{high}",
                                              "-framerate", source.rate, "-i", "pipe:0", *limit, "-filter_complex", back, "-map", "[v]", *output),
                                      stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors)
            whole, count = wide * high * 3, 0
            out = ctypes.create_string_buffer(whole // 3 * 4 * CHUNK)
            tops = [sum(a.th for a in areas[:n]) for n in range(len(areas))]

            def rebuild(area: Area, top: int, frames: int, here: int) -> None:
                start, to = here + top * wide * 3, ctypes.addressof(out) + top * wide * 4
                if brain:
                    if not tool.library.paint(area.memory, start, to, wide, whole, frames, area.room):
                        raise SourceError("The watermark couldn't be removed. Your device may be low on memory: close other apps and try again.")
                else:
                    for n in range(frames):
                        tool.library.fill(area.memory, start + n * whole, to + n * (whole // 3 * 4), wide)

            try:
                while True:
                    picture = reader.stdout.read(whole * CHUNK)
                    frames = len(picture) // whole
                    if not frames:
                        break
                    here = ctypes.cast(picture, ctypes.c_void_p).value
                    if brain:      # one at a time: the network already uses every fast core, and its memory
                        for area, top in zip(areas, tops):
                            rebuild(area, top, frames, here)
                    else:
                        list(pool.map(lambda pair: rebuild(*pair, frames, here), zip(areas, tops)))
                    tool.used = time.time()
                    try:
                        writer.stdin.write(memoryview(out)[:frames * (whole // 3 * 4)])
                    except OSError:   # it had enough, or it failed: its exit code tells which
                        break
                    count += frames
                    if each:
                        each(count)
                try:
                    writer.stdin.close()
                except OSError:
                    pass
                while writer.poll() is None:
                    if each:
                        each(count)
                    time.sleep(.05)
            finally:
                for process in (reader, writer):
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                reader.stdout.close()
        said = log.read_text(errors="replace").strip().splitlines()
        _delete(log)
        if writer.returncode or not count:
            raise SourceError(jobs.ffmpeg_message(said))


def preview(source: Source, boxes, seconds: float) -> bytes:
    """One finished frame, to look at before doing them all."""
    areas = _areas(source, boxes)
    source.busy += 1
    target = source.folder / f"{uuid.uuid4().hex}.jpg"
    try:
        _clean(source, areas, source.at(seconds), [] if source.photo else ["-frames:v", 1], FIT, ["-an", "-frames:v", 1, "-q:v", 3, target])
        return target.read_bytes()
    finally:
        source.busy -= 1
        _delete(target)


def submit(source: Source, boxes) -> jobs.Job:
    areas = _areas(source, boxes)
    _tool()
    source.busy += 1
    try:
        return jobs.submit_work(lambda job: _work(job, source, areas), lambda: _release(source))
    except BaseException:
        source.busy -= 1
        raise


def _release(source: Source) -> None:
    source.busy -= 1
    source.used = time.time()


def _work(job: jobs.Job, source: Source, areas: list[Area]) -> Path:
    job.stage = "Finding the watermark"
    while not source.sampled.wait(.2):
        job.check()
    ending = ".mp4" if not source.photo else ".png" if source.kind == ".webp" else source.kind
    stem = source.name.stem
    target = job.folder / f"{stem if stem.endswith('(clean)') else stem + ' (clean)'}{ending}"
    number = _number(source.rate)
    frames = max(1, round(source.duration * number))
    began = []

    def each(count: int) -> None:
        job.check()
        source.used = time.time()
        began or began.append(time.monotonic())
        job.progress = min(count / frames, .99)
        spent = time.monotonic() - began[0]
        if spent > 4:
            left = spent / count * max(frames - count, 0)
            job.stage = "A few seconds left ·" if left < 20 else f"About {max(1, round(left / 60))} min left ·"
        elif not source.photo:
            job.stage = "Removing"

    if source.photo:
        output = ["-frames:v", 1, "-update", 1, *(["-q:v", 2] if ending in (".jpg", ".jpeg") else [])]
        finish = "null"
    else:
        output = ["-map", "0:a?", *jobs.X264, *(["-c:a", "copy"] if source.aac else jobs.AAC), "-movflags", "+faststart"]
        if source.full:
            output[output.index("yuv420p")] = "yuvj420p"
        finish = "scale=trunc(iw/2)*2:trunc(ih/2)*2"
    _clean(source, areas, [], [], finish, [*output, target], each)
    return target


def _number(rate: str) -> float:
    top, _, bottom = rate.partition("/")
    return float(top) / float(bottom or 1)
