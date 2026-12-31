"""Build the optional watermark remover for Windows and every Android processor: python cleaner/build.py

One small library per device goes to cleaner/dist, and server/app/cleaner.json records their checksums. The apps
download the one they need from the GitHub release "cleaner-N" when someone asks for it, and accept only that exact file.
Changed clean.c? Raise VERSION: apps already installed keep asking for the file they know.
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

VERSION = 1
HERE = Path(__file__).resolve().parent
TOOLS = HERE / "build"
ZIG = "ziglang==0.17.1"
TARGETS = {
    "windows-x64": ("x86_64-windows-gnu", "x86_64_v2", "dll"),
    "android-arm64": ("aarch64-linux-musl", "generic", "so"),
    "android-arm": ("arm-linux-musleabi", "cortex_a7", "so"),
    "android-x64": ("x86_64-linux-musl", "x86_64_v2", "so"),
}

if not importlib.util.find_spec("ziglang") and not (TOOLS / "ziglang").is_dir():   # a compiler for all of them, private to this folder
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "--target", str(TOOLS), ZIG], check=True)
dist = HERE / "dist"
dist.mkdir(exist_ok=True)
files = {}
for name, (target, processor, ending) in TARGETS.items():
    out = dist / f"cleaner-{name}.{ending}"
    # Android runs these from 16 KB memory pages on newer phones.
    extra = [] if ending == "dll" else ["-fPIC", "-Wl,-z,max-page-size=16384", "-Wl,-soname," + out.name]
    subprocess.run([sys.executable, "-m", "ziglang", "cc", "-target", target, f"-mcpu={processor}", "-O3", "-s", "-shared", "-nostdlib",
                    "-ffreestanding", "-fno-sanitize=undefined", "-fvisibility=hidden", "-fno-exceptions", "-fno-unwind-tables",
                    "-fno-asynchronous-unwind-tables", "-Wall", *extra, "-o", str(out), str(HERE / "clean.c"), "-lcompiler_rt"],
                   check=True, env={**os.environ, "PYTHONPATH": str(TOOLS)})
    data = out.read_bytes()
    files[name] = {"file": out.name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    print(f"{out.name}  {len(data) / 1000:.0f} KB")
for spare in [*dist.glob("*.pdb"), *dist.glob("*.lib")]:
    spare.unlink()
about = HERE.parent / "server" / "app" / "cleaner.json"
about.write_text(json.dumps({"version": VERSION, "files": files}, indent=1) + "\n", "utf-8", newline="\n")
