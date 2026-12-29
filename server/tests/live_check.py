"""Real downloads against a running server: python tests/live_check.py [http://localhost:8000]"""
import json, os, subprocess, sys, tempfile, time, zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
YT, SHORT = "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "https://youtu.be/jNQXAC9IVRw"
LIMIT = int(os.environ.get("LIMIT", "80"))  # seconds per case, queueing included
X = "https://x.com/SpaceX/status/1732824684683784516"
PHOTO, PHOTOS = "https://www.instagram.com/p/DhV6BgVjfta/?igsh=abc", "https://www.instagram.com/p/DaDJji0DY_x/"
REEL, ALBUM = "https://www.instagram.com/reel/Chunk8-jurw/", "https://www.instagram.com/p/BtOvDOfhvRr/"
CASES = [
    ("youtube clip 1080", YT, dict(kind="video", height=1080, start=300, end=310), 10),
    ("youtube clip 4K", YT, dict(kind="video", height=2160, start=60.5, end=63.5), 3),
    ("youtube full 360", YT, dict(kind="video", height=360), None),
    ("youtube short best", SHORT, dict(kind="video"), None),
    ("youtube mp3", SHORT, dict(kind="audio"), None),
    ("youtube mp3 clip", YT, dict(kind="audio", start=100, end=108), 8),
    ("x full 360", X, dict(kind="video", height=360), None),
    ("x clip 1080", X, dict(kind="video", height=1080, start=20, end=25), 5),
    ("instagram reel", REEL, dict(kind="video"), None),
    ("instagram reel clip", REEL, dict(kind="video", start=1, end=4), 3),
    ("instagram photo", PHOTO, dict(kind="image"), None),
    ("instagram photos one", PHOTOS, dict(kind="image", item=3), None),
    ("instagram photos all", PHOTOS, dict(kind="zip"), None),
    ("instagram album", ALBUM, dict(kind="zip"), None),
]
if os.environ.get("ONLY"):
    CASES = [c for c in CASES if any(word in c[0] for word in os.environ["ONLY"].split(","))]
http = httpx.Client(base_url=BASE, timeout=90, headers={"Cookie": os.environ.get("COOKIE", "")})
folder = Path(tempfile.mkdtemp())


def case(entry):
    name, url, body, want = entry
    began = time.time()
    probe = http.post("/api/probe", json={"url": url})
    if probe.status_code != 200:
        return False, f"{name}: probe {probe.text}"
    probe = probe.json()
    if not os.environ.get("COOKIE"):  # the website; the Android app's engine needs a cookie and uses jobs
        answer = http.post("/api/downloads", json={"probe_id": probe["id"], **body})
        if answer.status_code != 200:
            return False, f"{name}: {answer.text}"
        opened, began_file = answer.json(), time.time() - began
        path = folder / (name.replace(" ", "_") + Path(opened["filename"]).suffix)
        path.write_bytes(http.get(opened["url"]).content)
        return check(name, path, body, want, f"started {began_file:.0f}s, took {time.time() - began:.0f}s", opened["filename"])
    job = http.post("/api/jobs", json={"probe_id": probe["id"], **body}).json()
    while job.get("status") in ("queued", "running"):
        if time.time() - began > LIMIT:
            http.delete(f"/api/jobs/{job['id']}")
            return False, f"{name}: not finished after {LIMIT}s; {job['stage']} {job['progress']}"
        time.sleep(0.5)
        job = http.get(f"/api/jobs/{job['id']}").json()
    if job.get("status") != "done":
        return False, f"{name}: {job}"
    path = folder / (name.replace(" ", "_") + Path(job["filename"]).suffix)
    path.write_bytes(http.get(f"/api/jobs/{job['id']}/file").content)
    return check(name, path, body, want, f"{time.time() - began:.0f}s", job["filename"])


def check(name, path, body, want, took, filename):
    if path.suffix == ".zip":
        return True, f"{name}: {took} {[(i.filename, i.file_size) for i in zipfile.ZipFile(path).infolist()]}"
    data = json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    streams = [(s["codec_name"], s.get("width"), s.get("height")) for s in data["streams"]]
    if body["kind"] == "image":
        return streams[0][1] >= 1080, f"{name}: {took} {streams} {path.stat().st_size // 1024} KB  {filename}"
    length = float(data["format"]["duration"])
    ok = want is None or abs(length - want) < 0.25
    return ok, f"{name}: {took} {length:.1f}s {streams} {path.stat().st_size // 1024} KB  {filename}"


passed = 0
with ThreadPoolExecutor(int(os.environ.get("PARALLEL", "6"))) as pool:
    for future in as_completed([pool.submit(case, entry) for entry in CASES]):
        try:
            ok, line = future.result()
        except Exception as exc:  # keep reporting the other cases
            ok, line = False, repr(exc)
        passed += ok
        print("PASS" if ok else "FAIL", line, flush=True)
print(f"{passed}/{len(CASES)} passed")
sys.exit(passed != len(CASES))
