"""The Snipsave server for Android: same engine as server/app, standard-library HTTP.

FastAPI needs compiled parts that don't exist for Android, so this maps the same
routes by hand. It listens on 127.0.0.1 only, and every API call needs the
random token the app passes in, so other apps on the phone can't use it.
"""
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import traceback
import zipfile
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
UPDATES = Path(os.environ["UPDATE_DIR"])
TOKEN = os.environ["APP_TOKEN"]
MAX_BODY = 20_000_000


def version_in(folder: Path) -> tuple:
    try:
        text = (folder / "yt_dlp" / "version.py").read_text("utf-8")
        return tuple(int(n) for n in re.search(r"__version__ = '([\d.]+)'", text).group(1).split("."))
    except (OSError, AttributeError, ValueError):
        return ()


def promote_update() -> None:
    ready = UPDATES / "next"
    if ready.is_dir():
        shutil.rmtree(UPDATES / "current", ignore_errors=True)
        os.replace(ready, UPDATES / "current")


def pick_engine() -> None:
    """Use a downloaded yt-dlp when it is newer than the bundled one and loads."""
    sys.path.insert(0, str(ROOT))
    packages = ROOT / "packages"
    sys.path.insert(1, str(packages))
    updated = UPDATES / "current"
    if version_in(updated) > version_in(packages):
        sys.path.insert(1, str(updated))
        try:
            import yt_dlp.YoutubeDL  # noqa: F401
            return
        except Exception:  # noqa: BLE001 - a broken update must not break the app
            traceback.print_exc()
            sys.path.remove(str(updated))
            for name in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
                del sys.modules[name]
    shutil.rmtree(updated, ignore_errors=True)


promote_update()
pick_engine()
import httpx  # noqa: E402
import yt_dlp  # noqa: E402

from app import clean, jobs, sources  # noqa: E402


def update_engine() -> None:
    """Fetch the newest yt-dlp from PyPI once a day; it is used from the next launch."""
    stamp = UPDATES / "checked"
    if stamp.exists() and time.time() - stamp.stat().st_mtime < 86400:
        return
    UPDATES.mkdir(parents=True, exist_ok=True)

    def release(name: str, version: str = "") -> dict:
        path = f"{name}/{version}/json" if version else f"{name}/json"
        return httpx.get(f"https://pypi.org/pypi/{path}", timeout=30).raise_for_status().json()

    def unpack(data: dict, target: Path) -> None:
        wheel = next(f for f in data["urls"] if f["filename"].endswith("-none-any.whl"))
        body = httpx.get(wheel["url"], timeout=120).raise_for_status().content
        if hashlib.sha256(body).hexdigest() != wheel["digests"]["sha256"]:
            raise ValueError("checksum mismatch")
        zipfile.ZipFile(io.BytesIO(body)).extractall(target)

    latest = release("yt-dlp")
    needs = re.search(r">=\s*3\.(\d+)", latest["info"].get("requires_python") or "")
    newest = tuple(int(n) for n in re.findall(r"\d+", latest["info"]["version"]))
    current = tuple(int(n) for n in re.findall(r"\d+", yt_dlp.version.__version__))
    if newest > current and not (needs and int(needs.group(1)) > sys.version_info.minor):
        fresh = UPDATES / "new"
        shutil.rmtree(fresh, ignore_errors=True)
        unpack(latest, fresh)
        for requirement in latest["info"].get("requires_dist") or []:
            pinned = re.match(r"yt-dlp-ejs==([\d.]+)", requirement)
            if pinned:
                unpack(release("yt-dlp-ejs", pinned.group(1)), fresh)
                break
        # Not "current": the running copy may still be importing files from there.
        shutil.rmtree(UPDATES / "next", ignore_errors=True)
        os.replace(fresh, UPDATES / "next")
    stamp.touch()


class Fail(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    # ------------------------------------------------------------- plumbing
    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self.close_connection = True
            raise Fail(413, "That request is too large.")
        data = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(data, dict):
            raise ValueError
        return data

    def handle_request(self):
        url = urlparse(self.path)
        self.started = False
        try:
            if url.path.startswith("/api/"):
                cookie = SimpleCookie(self.headers.get("Cookie", "")).get("app")
                if not cookie or not hmac.compare_digest(cookie.value, TOKEN):
                    self.close_connection = True
                    raise Fail(403, "Not allowed.")
                self.api(url.path.split("/")[2:], parse_qs(url.query))
            elif self.command == "GET":
                self.static(url.path)
            else:
                raise Fail(405, "Not allowed.")
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:  # noqa: BLE001
            if self.started:
                self.close_connection = True
            elif isinstance(exc, Fail):
                self.reply({"detail": str(exc)}, exc.status)
            elif isinstance(exc, sources.SourceError):
                self.reply({"detail": str(exc)}, 422)
            elif isinstance(exc, (ValueError, KeyError, TypeError)):
                self.reply({"detail": "That request wasn't understood."}, 400)
            else:
                traceback.print_exc()
                self.reply({"detail": "Something went wrong. Try again."}, 500)

    do_GET = do_POST = do_DELETE = handle_request

    # --------------------------------------------------------------- routes
    def api(self, parts, query):
        method = self.command
        if method == "POST" and parts == ["probe"]:
            return self.reply(sources.public_view(sources.probe(str(self.body()["url"])[:4000])))
        if method == "POST" and parts == ["jobs"]:
            return self.reply(jobs.submit(self.job_request(self.body())).view())
        if method == "GET" and len(parts) == 3 and parts[0] == "media":
            return self.media(parts[1], parts[2], int((query.get("item") or ["0"])[0]))
        if parts == ["cleaner"]:
            return self.reply({"GET": clean.status, "POST": clean.install, "DELETE": clean.uninstall}[method]())
        if method == "POST" and parts == ["files"]:
            return self.receive((query.get("name") or [""])[0])
        if len(parts) == 3 and parts[0] == "files":
            source = clean.get(parts[1])
            if method == "GET" and parts[2] == "frame":
                return self.picture(source.frame(float((query.get("t") or ["0"])[0])))
            if method == "POST" and parts[2] in ("preview", "clean"):
                wanted = self.body()
                if parts[2] == "preview":
                    return self.picture(clean.preview(source, wanted.get("areas"), float(wanted.get("t") or 0)))
                return self.reply(clean.submit(source, wanted.get("areas")).view())
        if len(parts) >= 2 and parts[0] == "jobs":
            job = jobs.get(parts[1])
            if not job:
                raise Fail(404, "That download has expired.")
            if len(parts) == 2 and method == "GET":
                return self.reply(job.view())
            if len(parts) == 2 and method == "DELETE":
                job.cancel.set()
                return self.reply(job.view())
            if parts[2:] == ["file"] and method == "GET" and job.status == "done" and job.file.exists():
                return self.send_file(job.file)
        raise Fail(404, "Not found.")

    def receive(self, name):
        """A saved file from the app itself, sent as it is."""
        try:
            source = clean.receive(name, self.rfile, int(self.headers.get("Content-Length") or 0))
        except Exception:
            self.close_connection = True   # part of the file may still be on its way
            raise
        self.reply(source.view())

    def picture(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    @staticmethod
    def job_request(data: dict) -> dict:
        def number(key):
            value = data.get(key)
            return None if value is None else float(value)

        if data["kind"] not in ("video", "audio", "image", "zip", "tweet_video"):
            raise ValueError
        height = number("height")
        return {"probe_id": str(data["probe_id"]), "kind": data["kind"], "item": int(data.get("item") or 0),
                "height": int(height) if height else None, "start": number("start"), "end": number("end"),
                "card": data.get("card"), "hole": data.get("hole")}

    def media(self, probe_id, what, index):
        found = sources.get_probe(probe_id)
        item = found["items"][index] if 0 <= index < len(found["items"]) else {}
        preview = item.get("preview") or {}
        url, headers = {
            "thumb": (found.get("thumb"), {}), "avatar": (found.get("avatar"), {}),
            "item-thumb": (item.get("thumb"), {}), "preview": (preview.get("url"), preview.get("headers") or {}),
        }.get(what, (None, {}))
        if not url:
            raise Fail(404, "Nothing to show.")
        outgoing = {"User-Agent": sources.UA, **headers}
        if self.headers.get("Range"):
            outgoing["Range"] = self.headers["Range"]
        with httpx.stream("GET", url, headers=outgoing, timeout=30, follow_redirects=True) as upstream:
            kind = upstream.headers.get("content-type", "")
            if upstream.status_code >= 400 or not kind.startswith(("image/", "video/", "application/octet-stream")):
                raise Fail(502, "The site refused the preview.")
            self.started = True
            self.send_response(upstream.status_code)
            for name in ("content-type", "content-length", "content-range", "accept-ranges", "content-encoding"):
                if name in upstream.headers:
                    self.send_header(name, upstream.headers[name])
            self.send_header("Cache-Control", "private, max-age=1800")
            self.send_header("X-Content-Type-Options", "nosniff")
            if "content-length" not in upstream.headers:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            for chunk in upstream.iter_raw():
                self.wfile.write(chunk)

    def static(self, path):
        web = ROOT / "web"
        target = (web / (path.lstrip("/") or "index.html")).resolve()
        if web not in target.parents or not target.is_file():
            raise Fail(404, "Not found.")
        self.send_file(target)

    def send_file(self, path: Path):
        kinds = {".js": "text/javascript", ".webmanifest": "application/manifest+json"}
        kind = kinds.get(path.suffix) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.started = True
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with open(path, "rb") as source:
            shutil.copyfileobj(source, self.wfile, 256 * 1024)


def main():
    def background():
        try:
            update_engine()
        except Exception:  # noqa: BLE001 - offline is normal; try again next launch
            traceback.print_exc()
        while True:
            jobs.sweep()
            clean.sweep()
            time.sleep(60)

    jobs.sweep()
    # A steady port keeps the page's saved library, which browsers store per address.
    try:
        server = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "47821"))), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=background, daemon=True).start()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"READY {server.server_address[1]} yt-dlp {yt_dlp.version.__version__}", flush=True)
    sys.stdin.read()  # ends when the app's process does
    jobs.cancel_all()
    os._exit(0)


if __name__ == "__main__":
    main()
