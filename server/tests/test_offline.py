"""Fast checks that need no network."""
import base64
import struct
import subprocess
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import jobs, main, sources, stream
from app.sources import SourceError


@pytest.mark.parametrize("text,expected", [
    ("https://youtu.be/abc", "https://youtu.be/abc"),
    ("Look at this https://x.com/a/status/1?s=20 wow", "https://x.com/a/status/1?s=20"),
    ("youtube.com/watch?v=abc", "https://youtube.com/watch?v=abc"),
])
def test_clean_url(text, expected):
    assert sources.clean_url(text) == expected


def test_clean_url_rejects_words():
    with pytest.raises(SourceError):
        sources.clean_url("hello there")


def test_link_parsing():
    assert sources.platform_of("https://m.youtube.com/watch?v=1") == "youtube"
    assert sources.platform_of("https://notyoutube.com/") == "other"
    assert sources.tweet_id("https://x.com/a/status/123/video/1") == "123"
    assert sources.instagram_code("https://www.instagram.com/user/reel/Ab-_9/?x=1") == "Ab-_9"
    assert sources.start_offset("https://youtu.be/a?t=1m30s") == 90
    assert sources.start_offset("https://youtu.be/a?t=45") == 45


def test_internal_addresses_are_refused():
    for url in ("http://127.0.0.1:8000/x.mp4", "http://192.168.1.1/a.mp4", "http://localhost/a.m3u8"):
        with pytest.raises(SourceError):
            sources.extract(url)


def test_phone_uses_quickjs_only_after_a_failure(monkeypatch):
    calls = []

    def fake(url, **extra):
        calls.append(extra)
        if "js_runtimes" not in extra:
            raise SourceError("no formats")
        return {"id": "1"}

    monkeypatch.setenv("QUICKJS", "/qjs")
    monkeypatch.setattr(sources, "_extract", fake)
    url = "https://youtu.be/needs-js"
    assert sources.extract(url) == {"id": "1"}
    assert sources.js_options(url) and len(calls) == 2
    sources.extract(url)
    assert len(calls) == 3
    sources._needs_js.clear()


def test_qualities_prefer_h264_and_use_short_side():
    fmt = dict(protocol="https", acodec="none", ext="mp4")
    info = {"duration": 10, "formats": [
        dict(fmt, width=1080, height=1920, vcodec="vp9", filesize=5),
        dict(fmt, width=1080, height=1920, vcodec="avc1", filesize=9),
        dict(fmt, width=1440, height=2560, vcodec="vp9", filesize=20),
        dict(protocol="https", vcodec="none", acodec="mp4a", filesize=1, ext="m4a")]}
    assert sources.quality_list(info) == [
        {"height": 1440, "size": 21, "h264": False}, {"height": 1080, "size": 10, "h264": True}]


def test_instagram_album_takes_largest_images():
    node = {"display_url": "small", "dimensions": {"width": 1080, "height": 1350}, "is_video": False,
            "display_resources": [{"src": "s", "config_width": 640}, {"src": "l", "config_width": 1080}]}
    parsed = sources.parse_instagram({"owner": {"username": "me"}, "edge_sidecar_to_children": {
        "edges": [{"node": node}, {"node": dict(node, is_video=True, video_url="v")}]}})
    assert [i["type"] for i in parsed["items"]] == ["image", "video"]
    assert parsed["items"][0]["url"] == "l"


def test_instagram_single_photo_comes_from_the_markup():
    page = ('<div data-media-type="GraphImage"><img class="EmbeddedMediaImage" alt="x" src="https://c/s.jpg?a=1&amp;b=2" '
            'srcset="https://c/big.jpg?a=1&amp;b=2 1440w,https://c/m.jpg 720w,https://c/crop.jpg 1440w" /></div>'
            '<div class="Caption"><a class="CaptionUsername" href="#">nasa</a><br /><br />Hello &amp; hi<br />more'
            '<div class="CaptionComments"></div></div>')
    parsed = sources.parse_embed_page(page)
    assert parsed["items"][0]["url"] == "https://c/big.jpg?a=1&b=2"
    assert (parsed["title"], parsed["author"], parsed["thumb"]) == ("Hello & hi", "nasa", "https://c/m.jpg")
    assert sources.parse_embed_page("<html>login</html>") is None
    assert sources.parse_embed_page(page.replace("GraphImage", "GraphVideo")) is None


def test_instagram_share_links_are_resolved(monkeypatch):
    monkeypatch.setattr(sources, "resolve_share", lambda url: "https://www.instagram.com/p/REALCODE1/")
    seen = []
    monkeypatch.setattr(sources, "_instagram_embed", lambda code: seen.append(code) or {"items": [{"type": "image"}]})
    sources.probe_instagram("https://www.instagram.com/share/p/BAxyz")
    assert seen == ["REALCODE1"]


def test_public_view_hides_media_urls():
    probe = {"id": "1", "thumb": "https://secret", "items": [
        {"type": "image", "source": "direct", "url": "https://secret", "thumb": "https://secret"}]}
    assert "secret" not in str(sources.public_view(probe))


def test_safe_name():
    assert jobs.safe_name('a/b\\c:"d"\n<e>.') == "abcd e"
    assert jobs.safe_name("...") == "video"
    assert jobs.stamp(3725) == "1.02.05"


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.0.0.5", "::1"])
def test_private_addresses_are_refused(monkeypatch, address):
    monkeypatch.setattr(sources.socket, "getaddrinfo", lambda *a: [(0, 0, 0, "", (address, 0))])
    with pytest.raises(sources.SourceError, match="private network"):
        sources.probe("https://sneaky.example/video")


@pytest.mark.parametrize("title", ["\U0001d401" * 90, "\U0001f6a8" * 90, "\u0939\u093f" * 45])
def test_names_fit_the_byte_limit(title):
    assert 0 < len(jobs.safe_name(title).encode()) <= 140


def test_decorative_letters_become_plain():
    assert jobs.safe_name("\U0001f6a8 \U0001d401\U0001d400\U0001d40b\U0001d403\U0001d404 stays") == "\U0001f6a8 BALDE stays"


def test_images_are_named_by_content(tmp_path):
    photo = tmp_path / "a.b.png"
    photo.write_bytes(b"\xff\xd8\xff" + b"0" * 20)
    assert jobs.name_by_content(photo).name == "a.b.jpg"


# ---------------------------------------------------------- jobs on local files

def register(item):
    probe = {"id": "p", "url": "x", "title": "Test", "items": [item], "created": time.time()}
    sources._probes["p"] = probe


@pytest.fixture(scope="module")
def clip_source(tmp_path_factory):
    path = tmp_path_factory.mktemp("media") / "in.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x180:d=6:r=30", "-f", "lavfi",
                    "-i", "sine=d=6", "-pix_fmt", "yuv420p", str(path)], check=True)
    variant = {"height": 180, "url": str(path)}
    return {"source": "direct", "type": "video", "duration": 6, "variants": [variant]}


def seconds(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", str(path)]))


def finish(job, limit=30):
    end = time.time() + limit
    while job.status in ("queued", "running") and time.time() < end:
        time.sleep(0.05)
    return job


def test_exact_clip(clip_source, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "DATA", tmp_path)
    register(clip_source)
    job = finish(jobs.submit({"probe_id": "p", "kind": "video", "start": 1.3, "end": 3.8}))
    assert job.status == "done", job.error
    assert seconds(job.file) == pytest.approx(2.5, abs=0.1)


def test_stalled_ffmpeg_gives_up(clip_source, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "DATA", tmp_path)
    monkeypatch.setattr(jobs, "STALL_SECONDS", 1)
    monkeypatch.setattr(jobs, "_cut", lambda *a: ["-re", "-f", "lavfi", "-i", "anullsrc", "-ss", "60", "-f", "null"])
    register(clip_source)
    job = finish(jobs.submit({"probe_id": "p", "kind": "video", "start": 1, "end": 3}), 15)
    assert job.status == "error" and "stopped arriving" in job.error


def test_retry_gets_fresh_links(monkeypatch):
    monkeypatch.setattr(jobs.time, "sleep", lambda _: None)
    results = [SourceError("403"), SourceError("403"), "file"]

    def work():
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    assert jobs._retry(jobs.Job({}), work) == "file"
    results[:] = [jobs.Stalled("slow"), "file"]
    with pytest.raises(jobs.Stalled):
        jobs._retry(jobs.Job({}), work)


def png(width, height):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color=white:s={width}x{height}",
                                   "-frames:v", "1", "-pix_fmt", "rgba", "-f", "image2pipe", "-c:v", "png", "-"])
    return "data:image/png;base64," + base64.b64encode(raw).decode()


def test_clip_inside_post(clip_source, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "DATA", tmp_path)
    register(clip_source)
    job = finish(jobs.submit({"probe_id": "p", "kind": "tweet_video", "start": 1, "end": 3,
                              "card": png(400, 500), "hole": {"x": 40, "y": 100, "w": 320, "h": 180}}))
    assert job.status == "done", job.error
    assert seconds(job.file) == pytest.approx(2, abs=0.1)


@pytest.mark.parametrize("change", [
    {"start": 5, "end": 2}, {"start": 1}, {"start": 9, "end": 12}, {"item": 4}, {"kind": "image"},
    {"kind": "tweet_video", "card": "nope", "hole": {}},
])
def test_bad_requests(clip_source, change):
    register(clip_source)
    with pytest.raises(SourceError):
        jobs.submit({"probe_id": "p", "kind": "video", **change})


def test_card_header_is_checked():
    fake = b"\x89PNG\r\n\x1a\n" + b"\0" * 8 + struct.pack(">II", 90000, 90000)
    with pytest.raises(SourceError):
        jobs.decode_card("data:image/png;base64," + base64.b64encode(fake).decode(), {"x": 0, "y": 0, "w": 20, "h": 20})


# ------------------------------------------------------- website: straight through

def fetch(client, **body):
    opened = client.post("/api/downloads", json={"probe_id": "p", "kind": "video", **body})
    assert opened.status_code == 200, opened.text
    response = client.get(opened.json()["url"])
    assert client.get(f"/api/downloads/{opened.json()['id']}").json()["state"] == "done"
    assert client.get(opened.json()["url"]).status_code == 410
    return response


def test_clip_is_streamed_and_not_stored(clip_source, tmp_path, monkeypatch):
    monkeypatch.setattr(jobs, "DATA", tmp_path / "data")
    register(clip_source)
    with TestClient(main.app) as client:
        response = fetch(client, start=1.3, end=3.8)
        path = tmp_path / "a.mp4"
        path.write_bytes(response.content)
        assert seconds(path) == pytest.approx(2.5, abs=0.1) and b"mehd" in response.content[:4000]
        assert "Test%20%5B0.01-0.03%5D.mp4" in response.headers["content-disposition"]
        response = fetch(client, kind="audio", start=1, end=3)
        path.with_suffix(".mp3").write_bytes(response.content)
        assert seconds(path.with_suffix(".mp3")) == pytest.approx(2, abs=0.15)
        response = fetch(client, kind="tweet_video", start=1, end=3, card=png(400, 500),
                         hole={"x": 40, "y": 100, "w": 320, "h": 180})
        path.write_bytes(response.content)
        assert seconds(path) == pytest.approx(2, abs=0.1)
        assert client.get("/").status_code == 200
    assert not (tmp_path / "data").exists()


def test_broken_source_is_reported_before_the_file(clip_source):
    register({**clip_source, "variants": [{"height": 180, "url": "missing.mp4"}]})
    with TestClient(main.app) as client:
        answer = client.post("/api/downloads", json={"probe_id": "p", "kind": "video", "start": 1, "end": 2})
        assert answer.status_code == 422 and "failed" in answer.json()["detail"]


def test_leaving_early_frees_the_slot(clip_source, monkeypatch):
    register(clip_source)
    download = stream.create({"probe_id": "p", "kind": "video", "start": 0, "end": 5}, "leaver")

    async def gone(message):
        if message["type"] == "http.response.body":
            raise OSError("visitor left")

    async def run():
        response = await main.download_file(download.id)
        await response({"type": "http", "asgi": {"spec_version": "2.4"}}, None, gone)

    with pytest.raises(Exception):
        main.asyncio.run(run())
    assert download.state == "error" and not download.active


def test_visitor_limit(monkeypatch):
    monkeypatch.setattr(stream.Download, "open", lambda self: None)
    monkeypatch.setattr(stream, "_downloads", {})
    for _ in range(stream.PER_VISITOR):
        stream.create({}, "a")
    with pytest.raises(SourceError, match="already have"):
        stream.create({}, "a")
    stream.create({}, "b")


def test_android_app_comes_from_the_latest_release(monkeypatch):
    replies = []

    def answer(request):
        replies.append(str(request.url))
        return main.httpx.Response(200, json={"version": "1.4", "versionCode": 5, "files": {"arm64-v8a": {"size": 7}}})

    with TestClient(main.app) as client:
        main.app.state.http = main.httpx.AsyncClient(transport=main.httpx.MockTransport(answer))
        for _ in range(2):
            assert client.get("/api/app").json() == {"version": "1.4", "files": {"snipsave.apk": 7}}
        assert replies == [f"{main.RELEASES}/update.json"]  # asked once, then remembered
        sent = client.get("/download/snipsave.apk", follow_redirects=False)
        assert sent.status_code == 302 and sent.headers["location"].endswith("/latest/download/Snipsave.apk")
        assert client.get("/download/other.apk").status_code == 404


def test_no_android_app_before_the_first_release():
    with TestClient(main.app) as client:
        main.app.state.http = main.httpx.AsyncClient(transport=main.httpx.MockTransport(lambda _: main.httpx.Response(404)))
        assert client.get("/api/app").json() == {}


# ------------------------------------------------------------ watermark remover

@pytest.fixture
def remover(tmp_path, monkeypatch):
    """The add-on as built by cleaner/build.py, installed from a pretend GitHub."""
    from app import clean
    built = Path(__file__).parents[2] / "cleaner" / "dist"
    if not built.is_dir() or not clean._entry():
        pytest.skip("run cleaner/build.py first")
    monkeypatch.setenv("UPDATE_DIR", str(tmp_path / "updates"))
    monkeypatch.setattr(jobs, "DATA", tmp_path / "work")
    jobs.DATA.mkdir()
    fetched = []

    def get(url, **_):
        fetched.append(url)
        return httpx.Response(200, content=(built / url.rsplit("/", 1)[1]).read_bytes(), request=httpx.Request("GET", url))

    monkeypatch.setattr(clean.httpx, "get", get)
    clean.fetched = fetched
    yield clean
    clean._open.clear()
    clean.uninstall()


def marked(tmp_path, name, *more):
    """Moving stripes with a white block that stays put, and the same without the block."""
    made = []
    for mark in ("", ",drawbox=x=200:y=40:w=60:h=30:color=white:t=fill"):
        path = tmp_path / f"{'marked' if mark else 'plain'}{name}"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "gradients=s=320x180:d=3:r=30:speed=0.05:c0=navy:c1=teal:x0=0:y0=0:x1=320:y1=180:seed=4",
                        *(["-f", "lavfi", "-i", "sine=d=3"] if not more else []), "-vf", "format=yuv420p" + mark, *(more or ["-c:a", "aac", "-shortest"]), str(path)], check=True)
        made.append(path)
    return made


def pixels(path):
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "crop=60:30:200:40", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])


def opened(clean, path):
    with open(path, "rb") as body:
        return clean.receive(path.name, body, path.stat().st_size)


BLOCK = [{"x": 190 / 320, "y": 30 / 180, "w": 80 / 320, "h": 50 / 180}]


def ended(job):
    for _ in range(600):
        if job.status not in ("queued", "running"):
            return job
        time.sleep(0.05)
    raise AssertionError("still running")


def test_remover_is_only_there_when_asked_for(remover, tmp_path):
    assert remover.status()["available"] and not remover.status()["installed"] and not remover.fetched
    source = opened(remover, marked(tmp_path, ".mp4")[1])
    with pytest.raises(SourceError, match="Settings"):
        remover.submit(source, BLOCK)
    assert remover.install()["installed"] and remover.install()["installed"] and len(remover.fetched) == 1
    remover._tool()
    assert not remover.uninstall()["installed"]


def test_damaged_remover_is_refused(remover, monkeypatch):
    monkeypatch.setattr(remover.httpx, "get", lambda url, **_: httpx.Response(200, content=b"no", request=httpx.Request("GET", url)))
    with pytest.raises(SourceError, match="damaged"):
        remover.install()
    assert not remover.status()["installed"]


def test_watermark_is_removed_from_video(remover, tmp_path):
    plain, stamped = marked(tmp_path, ".mp4")
    remover.install()
    source = opened(remover, stamped)
    assert (source.width, source.height, source.rate) == (320, 180, "30") and 2.9 < source.duration < 3.2
    assert source.frame(1)[:2] == b"\xff\xd8" and remover.preview(source, BLOCK, 1)[:2] == b"\xff\xd8"
    job = ended(remover.submit(source, BLOCK + [{"x": .1, "y": .6, "w": .1, "h": .1}]))
    assert job.status == "done", job.error
    assert job.file.name == "marked (clean).mp4" and not source.busy
    before, after, truth = pixels(stamped), pixels(job.file), pixels(plain)
    assert len(after) == len(truth)            # not a frame lost
    off = [sum(abs(a - b) for a, b in zip(x[::7], truth[::7])) / len(truth[::7]) for x in (before, after)]
    assert off[0] > 100 and off[1] < 6, off
    said = subprocess.run(["ffmpeg", "-i", str(job.file)], capture_output=True, text=True).stderr
    assert "Audio: aac" in said


@pytest.mark.parametrize("ending", [".jpg", ".png", ".webp"])
def test_watermark_is_removed_from_photos(remover, tmp_path, ending):
    plain, stamped = marked(tmp_path, ending, "-frames:v", "1", "-update", "1")
    remover.install()
    job = ended(remover.submit(opened(remover, stamped), BLOCK))
    assert job.status == "done", job.error
    assert job.file.name == f"marked (clean){'.png' if ending == '.webp' else ending}"
    after, truth = pixels(job.file), pixels(plain)
    assert sum(abs(a - b) for a, b in zip(after, truth)) / len(truth) < 8


def test_unusable_marks_are_explained(remover, tmp_path):
    remover.install()
    source = opened(remover, marked(tmp_path, ".mp4")[1])
    for boxes in (None, [], BLOCK * 7, [{"x": 0, "y": 0, "w": 1, "h": 1}], [{"x": .5, "y": .5, "w": .001, "h": .1}]):
        with pytest.raises(SourceError):
            remover.submit(source, boxes)
    with pytest.raises(ValueError):
        remover.submit(source, [{"x": -1, "y": 0, "w": .1, "h": .1}])
    with pytest.raises(SourceError, match="videos and photos"):
        remover.receive("song.mp3", None, 5)


def test_stopping_the_remover_leaves_nothing(remover, tmp_path):
    remover.install()
    source = opened(remover, marked(tmp_path, ".mp4")[1])
    job = remover.submit(source, BLOCK)
    job.cancel.set()
    assert ended(job).status == "cancelled" and not job.folder.exists()
    source.sampled.wait(20)
    source.used = 0
    remover.sweep()
    assert not source.folder.exists()
