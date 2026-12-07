"""Run a preparation and all of its media tools as one cancellable job."""

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from .project import APP, ROOT, library, load


class ImportCancelled(Exception):
    pass


@contextmanager
def _staging_directory(parent):
    folder = tempfile.TemporaryDirectory(dir=parent, prefix=".dubstudio-import-")
    try:
        yield Path(folder.name)
    finally:
        # On Windows, a stopped encoder's final file handle can briefly outlive
        # its process. Retry only these transient filesystem errors.
        deadline = time.monotonic() + 6
        while True:
            try:
                folder.cleanup()
                break
            except OSError as exc:
                if (
                    getattr(exc, "winerror", None) not in (5, 32, 33, 145)
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(0.08)


@contextmanager
def _process_tree(command, env, gate):
    # The worker waits for the gate before launching any tools. This also
    # covers the race between Popen and assignment to a Windows Job Object.
    with ExitStack() as stack:
        group = None
        if os.name == "nt":
            from .windows_job import WindowsJob

            group = stack.enter_context(WindowsJob())
        proc = subprocess.Popen(
            command,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            start_new_session=os.name != "nt",
        )
        try:
            if group:
                group.assign(proc)
            gate.touch()
            yield proc
        finally:
            if group:
                group.stop()
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if proc.poll() is None:
                proc.kill()  # Also releases a worker if its group setup failed.
            proc.wait()


@contextmanager
def prepared_import(options, key, report, cancel_event, *, saved_project=None,
                    preview_only=False, preview_dir=None, caption_range=False):
    """Stage a new import or resume encoding a snapshot of a saved Studio draft."""
    from .native import _game_root
    from .prepare import take_metadata, youtube_id

    if cancel_event.is_set():
        raise ImportCancelled
    target = library().resolve()
    target.mkdir(parents=True, exist_ok=True)
    APP.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        stage = stack.enter_context(_staging_directory(target))
        cache_temp = stack.enter_context(_staging_directory(APP))
        game_stage = None
        staging_error = None
        if options.get("install") is True:
            try:
                game_stage = stack.enter_context(_staging_directory(_game_root(None)))
            except (OSError, ValueError) as exc:
                # The worker returns the normal editable draft + install error.
                staging_error = str(exc)
        source = str(options.get("source", "")).strip()
        info = (
            take_metadata(youtube_id(source))
            if saved_project is None and preview_dir is None and "://" in source
            else None
        )
        if info is not None:
            from yt_dlp import YoutubeDL

            info = YoutubeDL.sanitize_info(info)
        request = dict(
            options=options,
            key=key,
            savedProject=saved_project,
            previewOnly=preview_only,
            captionRange=caption_range,
            previewDir=str(preview_dir) if preview_dir is not None else None,
            metadata=info,
            gameStage=str(game_stage) if game_stage else None,
            stagingError=staging_error,
        )
        (stage / "request.json").write_text(json.dumps(request), encoding="utf8")
        progress = stage / "progress.log"
        progress.touch()
        env = dict(
            os.environ,
            DUBSTUDIO_LIBRARY=str(target),
            DUBSTUDIO_PROJECT_STAGE=str(stage if saved_project is None else target),
            DUBSTUDIO_CACHE_SCRATCH=str(cache_temp),
            TEMP=str(stage),
            TMP=str(stage),
            TMPDIR=str(stage),
        )
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command.append(str(ROOT / "app.py"))
        command.extend(["--prepare-import", str(stage)])
        with _process_tree(command, env, stage / "start") as proc:
            with progress.open("rb") as messages:
                while True:
                    if cancel_event.is_set():
                        raise ImportCancelled
                    # Only consume whole records, even when read during a write.
                    for record in iter(messages.readline, b""):
                        if not record.endswith(b"\n"):
                            messages.seek(-len(record), os.SEEK_CUR)
                            break
                        report(json.loads(record))
                    if proc.poll() is not None:
                        break
                    cancel_event.wait(0.12)
        if cancel_event.is_set():
            raise ImportCancelled
        response = stage / "result.json"
        if not response.is_file():
            raise RuntimeError(
                f"The import worker exited without a result (code {proc.returncode})."
            )
        result = json.loads(response.read_bytes())
        if "error" in result:
            raise RuntimeError(result["error"])
        new_project = stage / key if saved_project is None else None
        yield new_project, result["warnings"], result["game"], game_stage


def worker_main(stage):
    # Starting the countdown here also lets an unassigned worker exit if the
    # editor disappears in the very short window before creating its job object.
    deadline = time.monotonic() + 30
    while not (stage / "start").exists():
        if time.monotonic() > deadline:
            return 1
        time.sleep(0.05)

    from .prepare import prepare, prepare_clip
    from .project import project_dir
    from .server import first_review, name_draft_voices, stage_game_import
    from .tooling import ensure

    def report(message):
        with (stage / "progress.log").open("a", encoding="ascii") as out:
            out.write(json.dumps(str(message)[:1200]) + "\n")

    try:
        args = json.loads((stage / "request.json").read_bytes())
        options, key = args["options"], args["key"]
        project = args["savedProject"]
        warnings = []
        install = options.get("install") is True
        if args.get("captionRange"):
            from .range_captions import transcribe_range
            ensure(report)
            rows = transcribe_range(options, stage, report)
            output = project_dir(key)
            output.mkdir()
            (output / "captions.json").write_text(json.dumps(rows), encoding="utf8")
            (stage / "result.json").write_text('{"warnings":[],"game":null}', encoding="utf8")
            return 0
        if project is None:
            preview_dir = args.get("previewDir")
            needs_youtube = not preview_dir or options.get("useYoutubeCaptions") is True
            ensure(report, needs_youtube and "://" in str(options.get("source", "")))
            if args.get("previewOnly"):
                directory = project_dir(key)
                directory.mkdir()
                with tempfile.TemporaryDirectory(dir=stage) as temp:
                    media = prepare_clip(options, directory, Path(temp), report, args["metadata"],
                                         source_mix=directory / "source-16k.wav")
                (directory / "media.json").write_text(json.dumps(media), encoding="utf8")
                (stage / "result.json").write_text('{"warnings":[],"game":null}', encoding="utf8")
                return 0
            reuse = {"preview_dir": Path(preview_dir)} if preview_dir else {}
            prepare(options, report, project_id=key, metadata=args["metadata"], **reuse)
            if install and options.get("nameVoices") is True:
                try:
                    name_draft_voices(
                        load(key), str(options.get("cast", ""))[:2000], report
                    )
                except Exception as exc:
                    warnings.append(f"Codex naming skipped. {exc}")
            project = load(key)
            install = install and not first_review(project, options)
        game = None
        if install:
            game = stage_game_import(
                project,
                report,
                Path(args["gameStage"]) if args["gameStage"] else None,
                staging_error=args["stagingError"],
                mapping=options.get("castMapping") if args["savedProject"] is not None else None,
            )
        result = {"warnings": warnings, "game": game}
    except Exception as exc:
        result = {"error": str(exc) or type(exc).__name__}
    (stage / "result.json").write_text(json.dumps(result), encoding="utf8")
    return int("error" in result)
