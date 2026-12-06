"""Session-owned, cancellable previews of the actual crop used by an import."""

from dataclasses import dataclass, field
import json
import logging
from pathlib import Path
import threading
import time

from .import_worker import ImportCancelled, prepared_import
from .prepare import clip_request
from .project import uid


@dataclass
class Preview:
    key: str
    request: tuple
    stop: threading.Event = field(default_factory=threading.Event)
    status: str = "working"
    message: str = "Preparing video…"
    directory: Path | None = None
    duration: float = 0
    claimed: bool = False
    last_used: float = field(default_factory=time.monotonic)
    thread: threading.Thread | None = None


lock = threading.Lock()
entries = {}


def start(options):
    source, begin, length, language = key = clip_request(options)
    options = dict(source=source, start=begin, length=length, language=language, install=False)
    entry = Preview(uid(), key)

    def report(message):
        with lock:
            entry.message = str(message)[:1200]

    def worker():
        try:
            with prepared_import(options, entry.key, report, entry.stop, preview_only=True) as staged:
                directory = staged[0]
                duration = json.loads((directory / "media.json").read_bytes())["duration"]
                with lock:
                    entry.directory = directory
                    entry.duration = duration
                    entry.status = "ready"
                # The visible preview or its queued import owns these files.
                while not entry.stop.wait(15):
                    with lock:
                        if not entry.claimed and time.monotonic() - entry.last_used > 7200:
                            entry.stop.set()
        except ImportCancelled:
            pass
        except Exception as exc:
            logging.getLogger("dubstudio").exception("Speaker preview failed")
            with lock:
                entry.status = "failed"
                entry.message = str(exc)[:1200] or "Could not prepare the speaker preview."
        finally:
            with lock:
                entry.directory = None
                if entry.stop.is_set():
                    entries.pop(entry.key, None)

    with lock:
        for old in list(entries.values()):
            if old.status == "failed":
                entries.pop(old.key)
        if sum(not x.claimed and not x.stop.is_set() for x in entries.values()) >= 10:
            raise ValueError("Close an open speaker preview before starting another.")
        entries[entry.key] = entry
        entry.thread = threading.Thread(target=worker, name="Dub speaker preview", daemon=True)
        entry.thread.start()
    return {"preview": entry.key}


def _get(key):
    entry = entries.get(key)
    if entry is None or entry.stop.is_set():
        raise ValueError("This speaker preview has closed. Reopen it to continue.")
    entry.last_used = time.monotonic()
    return entry


def status(key):
    with lock:
        entry = _get(key)
        return dict(status=entry.status, message=entry.message, duration=entry.duration)


def video(key):
    with lock:
        entry = _get(key)
        if entry.status != "ready":
            raise ValueError("The preview video is still being prepared.")
        return entry.directory / "clip.mp4"


def claim(key, options):
    with lock:
        entry = _get(key)
        if entry.request != clip_request(options):
            raise ValueError("The source or crop changed. Mark speakers on the new selection.")
        if entry.status != "ready" or entry.claimed:
            raise ValueError("This preview is unavailable. Open a new speaker preview.")
        entry.claimed = True
        return entry


def discard(key):
    with lock:
        entry = entries.get(key)
        if entry and not entry.claimed:
            entry.stop.set()
            if entry.status == "failed":
                entries.pop(key, None)
    return {"ok": True}


def unclaim(entry):
    with lock:
        entry.claimed = False
        entry.last_used = time.monotonic()


def shutdown():
    with lock:
        threads = []
        for entry in entries.values():
            entry.stop.set()
            threads.append(entry.thread)
    for thread in threads:
        thread.join(timeout=12)
