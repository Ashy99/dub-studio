"""Windows launcher and local editor service."""

import os
import sys


def main():
    # In a windowed build Python has no standard streams. Libraries such as
    # yt-dlp still probe their encoding and terminal capabilities.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf8")
    if sys.argv[1:2] == ["--prepare-import"]:
        from pathlib import Path

        from studio.import_worker import worker_main

        raise SystemExit(worker_main(Path(sys.argv[2])))
    if sys.argv[1:2] == ["--speaker-turns"]:
        import json
        from pathlib import Path

        from studio.analysis import speaker_turns

        audio, segment, embedding, destination = sys.argv[2:6]
        try:
            speaker_count = int(sys.argv[6]) if len(sys.argv) > 6 else None
            payload = {
                "turns": speaker_turns(
                    audio, segment, embedding, speaker_count=speaker_count
                )
            }
        except Exception as exc:
            payload = {"error": str(exc) or type(exc).__name__}
        Path(destination).write_text(json.dumps(payload), encoding="utf8")
        raise SystemExit(int("error" in payload))
    if sys.argv[1:2] == ["--yt-dlp"]:
        import yt_dlp

        yt_dlp.main(sys.argv[2:])
        return
    if sys.argv[1:2] == ["--dialog"]:
        from tkinter import Tk, filedialog

        root = Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if sys.argv[2] == "folder":
            name = filedialog.askdirectory(
                parent=root, title="Choose a Dub Studio library"
            )
        else:
            name = filedialog.askopenfilename(
                parent=root,
                title="Choose a video or song",
                filetypes=[
                    (
                        "Video and audio",
                        "*.mp4 *.mkv *.mov *.webm *.m4a *.wav *.mp3 *.avi *.m4v *.flac *.ogg",
                    ),
                    ("All files", "*.*"),
                ],
            )
        root.destroy()
        from pathlib import Path

        Path(sys.argv[3]).write_text(name, encoding="utf8")
        return
    from studio import server
    from http.server import ThreadingHTTPServer
    import logging
    from logging.handlers import RotatingFileHandler
    from urllib.request import urlopen
    from pathlib import Path

    server.APP.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        handlers=[
            RotatingFileHandler(
                server.APP / "studio.log",
                maxBytes=600000,
                backupCount=2,
                encoding="utf8",
            )
        ],
    )
    state = server.APP / "session.txt"
    # Hold a per-user file lock for the server's lifetime.
    import msvcrt

    guard = (server.APP / "instance.lock").open("a+b")
    guard.seek(0)
    try:
        msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        import time

        for attempt in range(15):
            try:
                url = state.read_text().strip()
                if (
                    url.startswith("http://127.0.0.1:")
                    and urlopen(url + "api/ping", timeout=1).status == 200
                ):
                    server.open_browser(url)
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise RuntimeError(
            "Another Dub Studio instance is starting. Try again in a moment."
        )
    http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    url = f"http://127.0.0.1:{http.server_port}/{server.TOKEN}/"
    state.write_text(url)
    try:
        if "--headless" in sys.argv:
            if sys.stdout:
                print(url, flush=True)
        else:
            server.open_browser(url)
        http.serve_forever()
    finally:
        server.speaker_preview.shutdown()
        http.server_close()
        state.unlink(missing_ok=True)
        guard.close()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    try:
        main()
    except Exception as e:
        if any(
            flag in sys.argv
            for flag in ("--headless", "--yt-dlp", "--dialog", "--speaker-turns", "--prepare-import")
        ):
            raise
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, str(e), "Dub Studio", 0x10)
