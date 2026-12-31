"""Build the optional watermark remover for Windows and every Android processor: python cleaner/build.py

Each device needs two files from cleaner/dist: its own (our library and ONNX Runtime) and the model all of them share.
server/app/cleaner.json records their checksums. The apps download them from the GitHub release "cleaner-N" when someone asks
for the remover, and accept only those exact files.
Changed something here? Raise VERSION: apps already installed keep asking for the files they know.
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = 2
HERE = Path(__file__).resolve().parent
TOOLS = HERE / "build"
NEEDS = ["ziglang==0.17.1", "onnx==1.23.2", "onnxruntime==1.23.2", "numpy==2.2.6"]
SOURCES = {
    "lama.onnx": ("https://huggingface.co/opencv/inpainting_lama/resolve/aee6d22f0a13e5e35af1c9a1c3afd62841fc6f3f/inpainting_lama_2025jan.onnx",
                  "7df918ac3921d3daf0aae1d219776cf0dc4e4935f035af81841b40adcf74fdf2"),
    "android.aar": ("https://repo1.maven.org/maven2/com/microsoft/onnxruntime/onnxruntime-android/1.23.2/onnxruntime-android-1.23.2.aar",
                    "82048d1f462218adae4ba76477089ab0ba76093d84f733540066db1a8ba6b827"),
    "windows.whl": ("onnxruntime==1.23.2", "0be6a37a45e6719db5120e9986fcd30ea205ac8103fd1fb74b6c33348327a0cc"),
    "msvc.whl": ("msvc-runtime==14.42.34433", "89574bc376a48e349f97b6dde289367b0a32dedaf3774ef64ed4330e9823e09c"),
}
TARGETS = {
    "windows-x64": ("x86_64-windows-gnu", "x86_64_v2", "clean.dll", "windows.whl", "onnxruntime/capi/onnxruntime.dll"),
    "android-arm64": ("aarch64-linux-musl", "generic", "clean.so", "android.aar", "jni/arm64-v8a/libonnxruntime.so"),
    "android-arm": ("arm-linux-musleabi", "cortex_a7", "clean.so", "android.aar", "jni/armeabi-v7a/libonnxruntime.so"),
    "android-x64": ("x86_64-linux-musl", "x86_64_v2", "clean.so", "android.aar", "jni/x86_64/libonnxruntime.so"),
}
CREDITS = """The watermark remover of Snipsave (https://github.com/Likhithmessi10/Snipsave), GPL-3.0, uses:

LaMa, by Samsung Research: resolution-robust large mask inpainting. Apache License 2.0, https://github.com/advimman/lama
  Converted by OpenCV (https://huggingface.co/opencv/inpainting_lama), then made smaller and faster by cleaner/model.py.
ONNX Runtime, (c) Microsoft Corporation. MIT License, https://github.com/microsoft/onnxruntime
Windows only: Microsoft Visual C++ Runtime, (c) Microsoft Corporation, redistributed under its license terms.
"""
digest = lambda data: hashlib.sha256(data).hexdigest()
TOOLS.mkdir(exist_ok=True)


def tools() -> dict:
    """Python packages this needs, private to this folder unless the Python in use already has them."""
    try:
        import numpy, onnx, onnxruntime, ziglang  # noqa
    except ImportError:
        if not (TOOLS / "ziglang").is_dir():
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", str(TOOLS), *NEEDS], check=True)
    return {**os.environ, "PYTHONPATH": str(TOOLS)}


def fetch(name: str) -> Path:
    where, wanted = SOURCES[name]
    path = TOOLS / name
    if not path.exists() or digest(path.read_bytes()) != wanted:
        if where.startswith("https:"):
            data = urllib.request.urlopen(where, timeout=60).read()
        else:
            folder = TOOLS / "wheel"
            subprocess.run([sys.executable, "-m", "pip", "download", "--quiet", "--disable-pip-version-check", "--no-deps", "--only-binary=:all:",
                            "--platform", "win_amd64", "--python-version", "310", "-d", str(folder), where], check=True)
            data = next(folder.glob(where.split("==")[0].replace("-", "_") + "-*.whl")).read_bytes()
        if digest(data) != wanted:
            raise SystemExit(f"{name} isn't the file this was written for.")
        path.write_bytes(data)
    return path


def bundle(name: str, parts: dict) -> dict:
    """A zip that comes out the same every time, and what the apps need to know about it."""
    path = dist / f"cleaner-{name}.zip"
    with zipfile.ZipFile(path, "w") as pack:
        for part, data in {**parts, "CREDITS.txt": CREDITS.encode()}.items():
            pack.writestr(zipfile.ZipInfo(part), data, zipfile.ZIP_DEFLATED, 9)
    data = path.read_bytes()
    print(f"{path.name}  {len(data) / 1e6:.1f} MB")
    return {"file": path.name, "size": len(data), "sha256": digest(data), "parts": {part: digest(data) for part, data in parts.items()}}


env = tools()
dist = HERE / "dist"
dist.mkdir(exist_ok=True)
for old in dist.iterdir():
    old.unlink()
headers = TOOLS / "headers"
headers.mkdir(exist_ok=True)
(headers / "string.h").write_text("")     # nothing here uses libc, but ONNX Runtime's header asks for these
(headers / "stdlib.h").write_text("#include <stddef.h>\n")
with zipfile.ZipFile(fetch("android.aar")) as pack:
    for name in ("onnxruntime_c_api.h", "onnxruntime_ep_c_api.h"):
        (headers / name).write_bytes(pack.read("headers/" + name))
devices = {}
for name, (target, processor, ours, source, runtime) in TARGETS.items():
    out = TOOLS / f"{name}-{ours}"
    # Android runs these from 16 KB memory pages on newer phones.
    extra = [] if ours.endswith("dll") else ["-fPIC", "-Wl,-z,max-page-size=16384", "-Wl,-soname," + ours]
    if name == "android-arm":
        extra += ["-mfloat-abi=softfp"]
    subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", target, f"-mcpu={processor}", "-O3", "-s", "-shared", "-nostdlib",
                    "-ffreestanding", "-fno-sanitize=undefined", "-fvisibility=hidden", "-fno-exceptions", "-fno-unwind-tables",
                    "-fno-asynchronous-unwind-tables", "-Wall", "-I", str(headers), *extra, "-o", str(out), str(HERE / "clean.c"), str(HERE / "paint.c"),
                    "-lcompiler_rt"], check=True, env=env)
    with zipfile.ZipFile(fetch(source)) as pack:
        parts = {ours: out.read_bytes(), Path(runtime).name: pack.read(runtime)}
    if name.startswith("windows"):
        with zipfile.ZipFile(fetch("msvc.whl")) as pack:
            for part in ("msvcp140.dll", "msvcp140_1.dll"):
                parts[part] = pack.read(next(n for n in pack.namelist() if n.endswith("data/data/" + part)))
    devices[name] = bundle(name, parts)
small = TOOLS / "small.onnx"
subprocess.run([sys.executable, str(HERE / "model.py"), str(fetch("lama.onnx")), str(small), str(TOOLS / "work")], check=True, env=env)
model = bundle("model", {"model.onnx": small.read_bytes()})
about = HERE.parent / "server" / "app" / "cleaner.json"
about.write_text(json.dumps({"version": VERSION, "model": model, "files": devices}, indent=1) + "\n", "utf-8", newline="\n")
