"""Build release/Snipsave-Setup.exe: python desktop/build.py [--update-url URL] [--out FILE] [--version 1.4 --code 5]

The version comes from android/app/build.gradle, so both apps always share one.
Parts are fetched once into desktop/build/cache and checked against the checksums below.
"""
import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CACHE = HERE / "build" / "cache"
FILES = HERE / "build" / "app"
PARTS = {
    "python.zip": ("https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip", "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3"),
    "webview2.zip": ("https://www.nuget.org/api/v2/package/Microsoft.Web.WebView2/1.0.4443.33", "a570cb0767db31c525040c4f889aa32cedbd71ff92d5fc2e0e98b85f9530d44b"),
    "qjs.exe": ("https://github.com/quickjs-ng/quickjs/releases/download/v0.19.0/qjs-windows-x86_64.exe",
                "b1315b129faab4fd7fa466946289f33446917476e86cbb5ad523124318e6628c"),
    "ffmpeg.zip": ("https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip",
                   "b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd"),
    "pip.whl": ("https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl",
                "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"),
    "inno.exe": ("https://github.com/jrsoftware/issrc/releases/download/is-7_1_1/innosetup-7.1.1-x64.exe",
                 "8a5a6711c3766a6e5fb74f280ba0e3551e719ce94538d901fdbd1f8f9920b3f0"),
}
UPDATE_URL = "https://github.com/Likhithmessi10/Snipsave/releases/latest/download/update.json"


def part(name: str) -> Path:
    url, wanted = PARTS[name]
    path = CACHE / name
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        print("Fetching", url)
        fresh = path.with_suffix(".new")
        with urllib.request.urlopen(url, timeout=120) as source, open(fresh, "wb") as target:
            shutil.copyfileobj(source, target)
        fresh.replace(path)
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual != wanted:
        path.unlink()
        sys.exit(f"{name} doesn't match its checksum. Run this again; if it keeps failing, don't use it.")
    return path


def take(archive: Path, picks: dict) -> None:
    """Copy single files out of an archive, found by the end of their path."""
    with zipfile.ZipFile(archive) as source:
        for ending, target in picks.items():
            name = next(n for n in source.namelist() if n.endswith(ending))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read(name))


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--update-url", default=UPDATE_URL)
    options.add_argument("--out", type=Path, default=ROOT / "release" / "Snipsave-Setup.exe")
    options.add_argument("--version")
    options.add_argument("--code", type=int)
    given = options.parse_args()
    gradle = (ROOT / "android" / "app" / "build.gradle").read_text("utf-8")
    version = given.version or re.search(r"versionName '([^']+)'", gradle).group(1)
    code = given.code or int(re.search(r"versionCode (\d+)", gradle).group(1))

    shutil.rmtree(FILES, ignore_errors=True)
    engine = FILES / "engine"
    with zipfile.ZipFile(part("python.zip")) as python:
        python.extractall(engine / "python")
    take(part("ffmpeg.zip"), {"bin/ffmpeg.exe": engine / "ffmpeg.exe", "/LICENSE": engine / "ffmpeg-license.txt"})
    shutil.copy(part("qjs.exe"), engine / "qjs.exe")
    # pip runs on the bundled Python, so it picks exactly the packages that Python needs.
    pip = "import sys; sys.path.insert(0, sys.argv.pop(1)); from pip._internal.cli.main import main; sys.exit(main())"
    subprocess.run([str(engine / "python" / "python.exe"), "-X", "utf8", "-c", pip, str(part("pip.whl")), "install", "--quiet",
                    "--disable-pip-version-check", "--target", str(engine / "packages"), "--only-binary", ":all:", "--no-compile",
                    "yt-dlp[default,curl-cffi]", "httpx"], check=True, timeout=300)
    shutil.rmtree(engine / "packages" / "bin", ignore_errors=True)
    shutil.copytree(ROOT / "web", engine / "web", ignore=shutil.ignore_patterns("site", "sw.js"))
    (engine / "app").mkdir()
    for name in ("__init__.py", "sources.py", "jobs.py", "clean.py", "cleaner.json"):
        shutil.copy(ROOT / "server" / "app" / name, engine / "app" / name)
    shutil.copy(ROOT / "android" / "engine" / "phone_server.py", engine)

    take(part("webview2.zip"), {
        "lib/net462/Microsoft.Web.WebView2.Core.dll": FILES / "Microsoft.Web.WebView2.Core.dll",
        "lib/net462/Microsoft.Web.WebView2.WinForms.dll": FILES / "Microsoft.Web.WebView2.WinForms.dll",
        "runtimes/win-x64/native/WebView2Loader.dll": FILES / "WebView2Loader.dll",
    })
    numbers = ".".join((version.split(".") + ["0", "0", "0"])[:4])
    about = HERE / "build" / "Build.cs"
    about.write_text(
        "namespace Snipsave { static class Build {\n"
        f'    public const string FileVersion = "{numbers}";\n    public const int Code = {code};\n'
        f'    public const string UpdateUrl = "{given.update_url}";\n'
        f"    public const bool Testing = {str(given.update_url != UPDATE_URL).lower()};\n}} }}\n", "utf-8")
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    subprocess.run([str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize", "/warnaserror", "/nowarn:162",
                    f"/out:{FILES / 'Snipsave.exe'}", f"/win32icon:{HERE / 'snipsave.ico'}", f"/win32manifest:{HERE / 'app.manifest'}",
                    "/r:System.Web.Extensions.dll", f"/r:{FILES / 'Microsoft.Web.WebView2.Core.dll'}",
                    f"/r:{FILES / 'Microsoft.Web.WebView2.WinForms.dll'}", str(HERE / "Snipsave.cs"), str(about)], check=True)

    inno = HERE / "build" / "inno"
    if not (inno / "ISCC.exe").exists():  # a private copy of the installer maker, not installed on this PC
        subprocess.run([str(part("inno.exe")), "/PORTABLE=1", "/VERYSILENT", "/SUPPRESSMSGBOXES", "/CURRENTUSER", f"/DIR={inno}"], check=True)
    given.out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([str(inno / "ISCC.exe"), "/Q", f"/DVersion={version}", f"/DFiles={FILES}", f"/O{given.out.parent}",
                    f"/F{given.out.stem}", str(HERE / "installer.iss")], check=True)
    print(f"{given.out.name} {version}  {given.out.stat().st_size / 1e6:.0f} MB")


if __name__ == "__main__":
    main()
