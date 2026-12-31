"""Pack the engine, its pure-Python packages and the web app into the APK's assets."""
import hashlib, shutil, subprocess, sys, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BUILD = HERE.parent / "build" / "engine"
ASSETS = HERE.parent / "app" / "src" / "main" / "assets"

shutil.rmtree(BUILD, ignore_errors=True)
packages = BUILD / "packages"
subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", str(packages),
                "--python-version", "3.12", "--implementation", "py", "--abi", "none", "--platform", "any",
                "--only-binary", ":all:", "yt-dlp", "yt-dlp-ejs", "httpx", "requests", "websockets"], check=True)
for extra in ("bin", "share"):
    shutil.rmtree(packages / extra, ignore_errors=True)
shutil.copytree(ROOT / "web", BUILD / "web", ignore=shutil.ignore_patterns("site"))
(BUILD / "app").mkdir()
for name in ("__init__.py", "sources.py", "jobs.py", "clean.py", "cleaner.json"):
    shutil.copy(ROOT / "server" / "app" / name, BUILD / "app" / name)
shutil.copy(HERE / "phone_server.py", BUILD)

ASSETS.mkdir(parents=True, exist_ok=True)
target = ASSETS / "engine.zip"
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(BUILD.rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            archive.write(path, path.relative_to(BUILD).as_posix())
digest = hashlib.sha256(target.read_bytes()).hexdigest()
(ASSETS / "engine.id").write_text(digest)  # the app unpacks again when this changes
print(f"engine.zip {target.stat().st_size // 1024} KB")
