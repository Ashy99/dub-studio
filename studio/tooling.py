"""Install the pinned media binaries in the user's cache on first use."""

from pathlib import Path
import hashlib
import os
import shutil
import tempfile
import threading
import zipfile
from urllib.request import Request, urlopen
from .project import APP, tool

repository = "https://github.com/"
FFMPEG = (
    repository
    + "GyanD/codexffmpeg/releases/download/8.0.1/ffmpeg-8.0.1-essentials_build.zip",
    "e2aaeaa0fdbc397d4794828086424d4aaa2102cef1fb6874f6ffd29c0b88b673",
)
DENO = (
    repository
    + "denoland/deno/releases/download/v2.9.8/deno-x86_64-pc-windows-msvc.zip",
    "cba84b26e0df5ae7f74fc66b86a95b866872a86292ebd84fa1e959927edd93bf",
)
_lock = threading.Lock()


def install(archive, names):
    folder = APP / "tools"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.environ.get("DUBSTUDIO_CACHE_SCRATCH", folder)) as scratch:
        scratch = Path(scratch)
        target = scratch / "download.zip"
        with (
            urlopen(
                Request(archive[0], headers={"User-Agent": "DubStudio/0.2"}), timeout=60
            ) as response,
            target.open("wb") as file,
        ):
            shutil.copyfileobj(response, file)
        with target.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != archive[1]:
                raise ValueError("Media tool download failed its integrity check.")
        with zipfile.ZipFile(target) as z:
            for name in names:
                member = next(m for m in z.infolist() if Path(m.filename).name == name)
                with z.open(member) as src, (scratch / name).open("wb") as out:
                    shutil.copyfileobj(src, out)
        for name in names:
            os.replace(scratch / name, folder / name)


def ensure(report, youtube=False):
    with _lock:
        try:
            tool("ffmpeg")
            tool("ffprobe")
        except RuntimeError:
            report("Setting up FFmpeg for this computer")
            install(FFMPEG, ["ffmpeg.exe", "ffprobe.exe"])
        if youtube and not shutil.which("node") and not shutil.which("deno"):
            if not (APP / "tools" / "deno.exe").is_file():
                report("Setting up the YouTube JavaScript runtime")
                install(DENO, ["deno.exe"])
            os.environ["PATH"] = (
                str(APP / "tools") + os.pathsep + os.environ.get("PATH", "")
            )
