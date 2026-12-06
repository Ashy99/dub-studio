from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, unquote
import copy
import json
import logging
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from functools import lru_cache
from .import_worker import ImportCancelled, prepared_import
from . import speaker_preview
from .analysis import cached_transcription_model, transcription_mode

from .project import (
    ROOT,
    APP,
    apply_line_review,
    apply_track_names,
    apply_voice_cast,
    library,
    load,
    project_dir,
    role,
    save,
    uid,
    uncertain_lines,
    unnamed_tracks,
)

log = logging.getLogger("dubstudio")
lock = threading.RLock()
dialog_lock = threading.Lock()
pending = {}
editor_writes = {}
import_requests = {}
BUSY_STATUSES = {"queued", "working", "cancelling"}
windows = set()
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Dub media")
TOKEN = secrets.token_urlsafe(32)
HTML = ROOT / "web"


def command(*args):
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(ROOT / "app.py"), *args]


def open_browser(url):
    choices = [
        Path(os.environ.get(k, "."))
        / "Microsoft"
        / "Edge"
        / "Application"
        / "msedge.exe"
        for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
    ]
    edge = next((x for x in choices if x.is_file()), None)
    if edge:
        subprocess.Popen(
            [
                str(edge),
                "--app=" + url,
                "--no-first-run",
                "--user-data-dir=" + str(APP / "browser"),
            ],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    else:
        webbrowser.open(url)


def dialog(kind):
    with dialog_lock:
        import tempfile

        with tempfile.TemporaryDirectory() as temp:
            answer = Path(temp) / "selection.txt"
            r = subprocess.run(
                command("--dialog", kind, str(answer)),
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if r.returncode:
                raise ValueError("The file picker could not open.")
            return answer.read_text(encoding="utf8")


@dataclass
class ImportRequest:
    options: dict
    saved_draft: bool = False
    editable: bool = True
    stop: threading.Event = field(default_factory=threading.Event)
    preview: speaker_preview.Preview | None = None


def cancel_import(key, *, edit=False):
    with lock:
        current = pending.get(key, {})
        request = import_requests.get(key)
        if current.get("status") == "cancelled" and not request and not edit:
            return {"status": "cancelled"}
        # Pending import reviews survive a restart, including the source settings.
        awaiting_review = current.get("nameTracks") or current.get("reviewLines")
        if request is None and (not current or awaiting_review):
            try:
                project = load(key)
            except FileNotFoundError:
                project = {}
            review = saved_review(project)
            if review:
                current = pending.setdefault(key, review_job(project, review))
                request = import_requests[key] = ImportRequest(
                    review.get("options", {}), saved_draft=True, editable="options" in review
                )
        if current.get("status") == "attention" and (current.get("mapCast") or "captionRows" in current):
            if edit:
                raise ValueError("This item has no import settings to edit.")
            current.pop("mapCast", None)
            current.pop("captionRows", None)
            current.update(status="cancelled", message="Cancelled.", canCancel=False, canEdit=False)
            return {"status": "cancelled"}
        if not request or not (current.get("canCancel") or current.get("status") in ("cancelled", "cancelling")):
            raise ValueError(
                "This import has already finished. Check its result in the queue."
            )
        if edit and not request.editable:
            raise ValueError("This item has no import settings to edit.")
        if current.get("canCancel"):
            if request.saved_draft:
                clear_import_review(key)
            request.stop.set()
            stopping = current["status"] == "working"
            if request.preview and not stopping:
                request.preview.stop.set()
            current.pop("nameTracks", None)
            current.pop("reviewLines", None)
            current.update(
                status="cancelling" if stopping else "cancelled",
                message="Stopping this import…" if stopping else "Import cancelled.",
                canCancel=False,
                canEdit=request.editable,
            )
        result = {"status": current["status"]}
        if request.editable:
            options = copy.deepcopy(request.options)
            options.pop("allowMediumDownload", None)
            result["options"] = options
        return result


def job(fn, title, *, key=None, before_queue=None, import_request=None):
    key = key or uid()
    with lock:
        if sum(j["status"] in BUSY_STATUSES for j in pending.values()) >= 10:
            raise ValueError("There are ten jobs waiting. Try again when one finishes.")
        if before_queue:
            before_queue()
        pending[key] = dict(
            id=key, status="queued", message=title, title=title, seconds=0
        )
        if import_request:
            import_requests[key] = import_request
            options = import_request.options
            source = str(options.get("source", ""))
            label = options.get("sourceTitle") or (
                source if "://" in source else Path(source).name
            )
            pending[key].update(canCancel=True, canEdit=import_request.editable, sourceLabel=str(label)[:250])
            if options.get("identify", True):
                pending[key]["speakerCount"] = options.get("speakerCount")
        for old in list(pending)[:-50]:
            if pending[old]["status"] in ("ready", "failed", "attention", "cancelled"):
                del pending[old]
                import_requests.pop(old, None)

    def report(message):
        with lock:
            if not import_request or not import_request.stop.is_set():
                pending[key]["message"] = str(message)[:1200]

    def worker():
        started = time.monotonic()
        with lock:
            if import_request and import_request.stop.is_set():
                return
            current = pending[key]
            current["status"] = "working"
        try:
            result = {"status": "ready", **fn(report)}
        except ImportCancelled:
            result = {"status": "cancelled", "message": "Import cancelled."}
        except Exception as e:
            log.exception("Media job failed")
            result = {"status": "failed", "message": str(e)[-1400:] or type(e).__name__}
            if import_request and import_request.saved_draft:
                try:
                    draft = load(key)
                    if review := saved_review(draft):
                        result = {
                            **review_job(draft, review),
                            "warnings": [*review["warnings"], result["message"]],
                            "reviewSubmitted": None,
                        }
                except (OSError, ValueError, KeyError):
                    pass  # Keep the original failure if the draft is unavailable.
        with lock:
            if import_request:
                if import_request.preview:
                    import_request.preview.stop.set()
                    import_request.preview = None
                if import_request.stop.is_set():
                    errors = [result["message"]] if result.get("status") == "failed" else []
                    result = {
                        "status": "cancelled",
                        "message": "Import cancelled.",
                        "canEdit": import_request.editable,
                    }
                    if errors:
                        result["warnings"] = errors
                elif import_requests.get(key) is import_request:
                    import_requests.pop(key, None)
                current["canCancel"] = False
                current["canEdit"] = False
            current.update(result, seconds=round(time.monotonic() - started, 1))

    executor.submit(worker)
    return {"job": key}


def open_demo():
    source = ROOT / "demo"
    p = json.loads((source / "project.json").read_text(encoding="utf8"))
    directory = project_dir(p["id"])
    with lock:
        if not (directory / "project.json").is_file():
            directory.mkdir(parents=True, exist_ok=True)
            for f in source.iterdir():
                if f.suffix.lower() in (".mp4", ".wav"):
                    shutil.copyfile(f, directory / f.name)
            save(p)
    return {"id": p["id"]}


@lru_cache(maxsize=256)
def project_summary(file, modified_ns):
    p = json.loads(file.read_text(encoding="utf8"))
    summary = {k: p[k] for k in ("id", "title", "duration", "importReview", "trackNameReview") if k in p}
    summary["characters"] = len(p.get("roles", []))
    summary["lines"] = len(p.get("cues", []))
    return summary


def preferred_transcription_mode():
    try:
        mode = (APP / "transcription-mode.txt").read_text(encoding="ascii").strip()
        return transcription_mode({"transcriptionMode": mode})
    except (OSError, ValueError):
        return "fast"


def remember_transcription_mode(mode):
    target = APP / "transcription-mode.txt"
    temp = APP / (".transcription-mode-" + uid() + ".tmp")
    try:
        APP.mkdir(parents=True, exist_ok=True)
        try:
            temp.write_text(mode, encoding="ascii")
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not remember the transcription mode.", exc_info=True)


def inventory():
    root = library()
    root.mkdir(parents=True, exist_ok=True)
    projects = []
    reviews = {}
    for file in sorted(
        root.glob("*/project.json"), key=lambda x: x.stat().st_mtime, reverse=True
    ):
        if not re.fullmatch(r"[0-9a-f]{32}", file.parent.name):
            continue
        try:
            p = project_summary(file, file.stat().st_mtime_ns).copy()
            review = saved_review(p)
            if review:
                reviews[p["id"]] = review_job(p, review)
            p.pop("trackNameReview", None)
            p.pop("importReview", None)
            projects.append(p)
        except (OSError, KeyError, ValueError):
            continue
    with lock:
        # Saved reviews reappear after a restart or a return to this library.
        reviews.update(
            {
                k: v
                for k, v in pending.items()
                if not (v.get("nameTracks") or v.get("reviewLines")) or k in reviews
            }
        )
        jobs = [{k: copy.deepcopy(v) for k, v in item.items() if k != "captionRows"}
                for item in reviews.values()]
    return dict(projects=projects, jobs=jobs, folder=str(root),
                transcriptionMode=preferred_transcription_mode())


def safe_save(p, write_id=None):
    # Media identity comes from the importer. Only the editing surface can change.
    with lock:
        original = load(p["id"])
        if "revision" in p and p["revision"] != original.get("revision", 0):
            raise ValueError(
                "This project changed in another window. Reopen the project to continue."
            )
        for k in ("roles", "cues", "guide", "backing"):
            original[k] = p[k]
        original["revision"] = original.get("revision", 0) + 1
        save(original)
        editor_writes.pop(p["id"], None)
        if isinstance(write_id, str) and re.fullmatch(r"[a-fA-F0-9-]{36}", write_id):
            if len(editor_writes) >= 128:
                editor_writes.pop(next(iter(editor_writes)))
            editor_writes[p["id"]] = (original["revision"], write_id)
    return {"ok": True, "revision": original["revision"]}


def recover_line_edits(data):
    """Apply last-second inspector edits only to fields whose baseline still matches."""
    key, edits = data["project"], data.get("edits")
    if not isinstance(edits, list) or len(edits) > 6000:
        raise ValueError("Invalid line edits.")
    with lock:
        project = load(key)
        revision = project.get("revision", 0)
        own_write = editor_writes.get(key) == (revision, data.get("writeId"))
        roles = {r["id"] for r in project["roles"]}
        cues = {c["id"]: c for c in project["cues"]}
        changed = 0
        for edit in edits:
            if not isinstance(edit, list) or len(edit) not in (4, 5):
                raise ValueError("Invalid line edit.")
            cid, field, before, after, *sent = edit
            if not isinstance(cid, str) or field not in ("text", "review", "role"):
                raise ValueError("Invalid line field.")
            if field == "review":
                if not isinstance(after, bool):
                    raise ValueError("Invalid review flag.")
            elif not isinstance(after, str):
                raise ValueError("Invalid line value.")
            if field == "role" and after not in roles:
                continue
            cue = cues.get(cid)
            if cue is None or cue.get(field) == after:
                continue
            if cue.get(field) != before and not (own_write and sent and cue.get(field) == sent[0]):
                continue
            cue[field] = after
            if field == "role":
                cue.pop("timelineSlot", None)
            elif field == "review" and not after:
                cue.pop("reviewReason", None)
            changed += 1
        if changed:
            project["revision"] = revision + 1
            save(project)
            editor_writes.pop(key, None)
        return {"ok": True, "changed": changed, "revision": project.get("revision", 0)}


def name_draft_voices(project, cast, report):
    """Optional one-click naming. Source-provided roles always take precedence."""
    from .cast import name_detected_tracks, suggest

    by_name = {r["name"].casefold(): r for r in project["roles"]}
    anonymous = {r["id"] for r in unnamed_tracks(project)}
    eligible = {
        c["id"]: c
        for c in project["cues"]
        if c["role"] in anonymous and c["text"].strip()
    }
    if not eligible:
        return
    report("Asking Codex to name the detected voices")
    prior_revision = project.get("revision", 0)
    suggestions = suggest(project, cast)["assignments"]
    if project.get("speakerCount"):
        if name_detected_tracks(project, eligible, suggestions):
            safe_save(project)
        return
    changed = False
    for assignment in suggestions:
        cue = eligible.pop(assignment["cue"], None)
        name = assignment["name"].strip()
        if not cue or not name:
            continue
        target = by_name.get(name.casefold())
        if not target:
            if len(project["roles"]) >= 64:
                continue
            target = role(name)
            by_name[name.casefold()] = target
            project["roles"].append(target)
        if cue["role"] != target["id"]:
            cue["role"] = target["id"]
            cue["review"] = True
            cue.setdefault("reviewReason", "Codex suggested a character for this line.")
            changed = True
    if changed:
        project["revision"] = prior_revision
        safe_save(project)


def stage_game_import(project, report, stage_dir, staging_error=None, mapping=None):
    if stage_dir is None and not staging_error:
        staging_error = (
            "Open Dub Night Live and enter MAKE once, then retry installation."
        )
    return install_project(
        project, report, mapping, stage_dir=stage_dir, staging_error=staging_error
    )


def install_project(
    project, report, mapping=None, *, stage_dir=None, staging_error=None
):
    base = {"project": project["id"], "title": project["title"]}
    warnings = []
    try:
        from .game_cast import preflight
        from .native import install
        from .tooling import ensure

        cast = preflight(project, mapping)
        if not cast["sources"]:
            return {
                **base,
                "status": "attention",
                "message": "Add a timed character line in Dub Studio before importing this map.",
            }
        if not cast["fits"]:
            return {
                **base,
                "status": "attention",
                "mapCast": True,
                "canCancel": True,
                "message": f"Choose up to {cast['limit']} game characters for {project['title']}.",
            }
        ensure(report)
        if staging_error:
            raise ValueError(staging_error)
        result = install(
            project,
            report,
            cast_mapping=cast["mapping"],
            stage_dir=stage_dir,
        )
        warnings.extend(result.get("warnings", []))
        return {
            **base,
            "installed": True,
            **({"_stagedGame": result} if stage_dir is not None else {}),
            "warnings": warnings,
            "message": f"{result['title']} · {result['characters']} characters, {result['lines']} lines. "
            "Open Dub Night Live → Clips → My Library.",
        }
    except Exception as exc:
        log.exception("Playable map installation failed")
        return {
            **base,
            "status": "failed",
            "retryInstall": True,
            "warnings": warnings,
            "message": f"Studio project saved. Game installation failed. {exc}"[:1400],
        }


def saved_review(project):
    # Projects prepared before line review stored their naming step under this key.
    return project.get("importReview") or project.get("trackNameReview")


def review_job(project, review):
    lines = review.get("step") == "lines"
    result = {
        "id": project["id"],
        "project": project["id"],
        "title": project["title"],
        "status": "attention",
        "reviewLines" if lines else "nameTracks": True,
        "canCancel": True,
        "canEdit": "options" in review,
        "install": review["install"],
        "warnings": review["warnings"],
        "message": (f"Review the uncertain lines in {project['title']}." if lines
                    else f"Name the unidentified tracks in {project['title']}."),
    }
    if "options" in review:
        result["sourceLabel"] = project["title"]
        if review["options"].get("identify", True):
            result["speakerCount"] = review["options"].get("speakerCount")
    return result


def finish_import(project, install, warnings, report):
    result = (
        install_project(project, report)
        if install
        else {"project": project["id"], "message": "Clip ready to open"}
    )
    if warnings:
        result.setdefault("warnings", []).extend(warnings)
    return result


def wants_track_review(project, options):
    return options.get("reviewTrackNames") is True and bool(unnamed_tracks(project))


def wants_line_review(project, options):
    return options.get("reviewUncertainLines") is True and any(c.get("review") for c in project["cues"])


def first_review(project, options):
    if wants_track_review(project, options):
        return "names"
    if wants_line_review(project, options):
        return "lines"
    return None


def publish_game_result(result, game_stage, warnings):
    from .native import publish_staged_install

    game = result.pop("_stagedGame", None)
    if game:
        try:
            publish_staged_install(game_stage, game)
        except OSError as exc:
            log.exception("Could not publish staged map")
            result.update(
                status="failed",
                installed=False,
                retryInstall=True,
                message=f"Studio project saved. Game installation failed. {exc}"[:1400],
            )
    if warnings:
        result.setdefault("warnings", []).extend(warnings)
    return result


def begin_publication(key, request):
    # Called holding the queue lock so cancellation and commit cannot both win.
    if request.stop.is_set():
        raise ImportCancelled()
    pending[key]["canCancel"] = False
    pending[key]["canEdit"] = False


def install_draft_job(project, data):
    """Stage a saved draft just like an import, including cancellation during encoding."""
    from .game_cast import preflight, save_mapping

    source_job = data.get("job")
    key = source_job or uid()
    mapping = data.get("castMapping")
    if mapping is not None and not preflight(project, mapping)["fits"]:
        raise ValueError("Choose up to eight playable characters before installing.")
    options = dict(install=True, sourceTitle=project["title"], identify=False, castMapping=mapping)
    request = ImportRequest(options, editable=False)

    def run(report):
        with prepared_import(options, project["id"], report, request.stop, saved_project=project) as staged:
            with lock:
                begin_publication(key, request)
                if load(project["id"]).get("revision", 0) != project.get("revision", 0):
                    return dict(status="failed", project=project["id"], retryInstall=True,
                                message="This draft changed during installation. Install the updated draft.")
                warnings = []
                if mapping is not None:
                    try:
                        save_mapping(project, mapping)
                    except OSError as exc:
                        warnings.append(f"Cast choices apply to this install only. {exc}")
                return publish_game_result(staged[2], staged[3], warnings)

    with lock:
        if source_job:
            current = pending.get(key, {})
            if current.get("project") != project["id"] or not (current.get("mapCast") or current.get("retryInstall")):
                raise ValueError("This installation has already been submitted or cancelled. Check Activity.")
        return job(run, f"Installing {project['title']}", key=key, import_request=request)


def prepare_job(data):
    mode = transcription_mode(data)
    key = uid()
    data = copy.deepcopy(data)
    preview_id = data.pop("speakerPreview", None)
    consent = data.pop("allowMediumDownload", False)
    if type(consent) is not bool:
        raise ValueError("Choose whether to allow the Whisper Medium download for this import.")
    request = ImportRequest(data)
    if preview_id:
        request.preview = speaker_preview.claim(preview_id, data)
    install = data.get("install") is True

    def run(report):
        reuse = {"preview_dir": request.preview.directory} if request.preview else {}
        worker_options = {**data, "allowMediumDownload": True} if mode == "accurate" and consent else data
        with prepared_import(worker_options, key, report, request.stop, **reuse) as staged:
            directory, warnings, result, game_stage = staged
            # Cancellation and publishing are mutually exclusive. All encoding
            # and inference have finished before either library is touched.
            with lock:
                begin_publication(key, request)
                directory.rename(project_dir(key))
                project = load(key)
                if step := first_review(project, data):
                    review = {
                        "step": step,
                        "install": install,
                        "warnings": warnings,
                        "options": request.options,
                    }
                    project["importReview"] = review
                    save(project)
                    return review_job(project, review)
                if not install:
                    return finish_import(project, False, warnings, report)
                return publish_game_result(result, game_stage, warnings)

    try:
        with lock:
            result = job(run, "Creating a playable map" if install else "Preparing clip",
                         key=key, import_request=request)
            if "transcriptionMode" in data:
                remember_transcription_mode(mode)
            return result
    except Exception:
        if request.preview:
            speaker_preview.unclaim(request.preview)
        raise


def clear_import_review(key):
    # Preserve changes made in the editor since the import started.
    latest = load(key)
    if saved_review(latest):
        latest.pop("trackNameReview", None)
        latest.pop("importReview", None)
        save(latest)


def review_action(route, data):
    lines = route.endswith("uncertain-lines")
    step = "lines" if lines else "names"
    confirm = route.startswith("confirm-")
    with lock:
        from_editor = "project" in data
        key = data["project"] if from_editor else data["job"]
        current = pending.get(key, {})
        if not from_editor and current.get("reviewSubmitted") == step:
            if confirm:
                return {"job": key}
            raise ValueError("This review step has already been submitted.")
        project = load(key)
        review = saved_review(project)
        if current.get("status") in BUSY_STATUSES:
            raise ValueError("Wait for the current import to finish before reviewing this project.")
        if review and review.get("step", "names") != step:
            if not from_editor and step == "names" and confirm:
                # The first submission already advanced this import to line review.
                return {"job": key, "reviewLines": True}
            review = None
        if not review and not from_editor:
            raise ValueError("This project has no pending review of this kind.")
        revision = project.get("revision", 0)
        if not confirm:
            pending_review = bool(review) and not from_editor
            return {
                "project": key,
                "title": project["title"],
                "install": pending_review and review["install"],
                "pendingReview": pending_review,
                "canEditImport": pending_review and "options" in review,
                "revision": revision,
                **({"lines": uncertain_lines(project)} if lines else {"tracks": unnamed_tracks(project)}),
                "cast": [
                    {"id": r["id"], "name": r["name"]}
                    for r in project["roles"]
                    if lines or r.get("detectedName") != r["name"]
                ],
            }
        if data.get("revision") != revision:
            raise ValueError("This project changed. Reopen the review to continue.")
        if lines:
            changed = apply_line_review(project, data.get("edits", {}), data.get("trackNames", {}))
        elif "assignments" in data:
            changed = apply_voice_cast(project, data["assignments"])
        else:
            changed = apply_track_names(project, data.get("names", {}))
        if changed:
            project["revision"] = revision + 1
        # Only a submission targeting the import job can advance its workflow.
        if not review or from_editor:
            if changed:
                save(project)
            return {"project": key}

        if step == "names" and wants_line_review(project, review.get("options", {})):
            review["step"] = "lines"
            project.pop("trackNameReview", None)
            project["importReview"] = review
            save(project)
            pending[key] = review_job(project, review)
            return {"job": key, "reviewLines": True}

        request = ImportRequest(review.get("options", {}), saved_draft=True, editable="options" in review)

        def resume(report):
            if review["install"]:
                with prepared_import(
                    {**request.options, "install": True}, key, report, request.stop, saved_project=project
                ) as staged:
                    with lock:
                        begin_publication(key, request)
                        latest = load(key)
                        if latest.get("revision", 0) != project.get("revision", 0):
                            # The user edited the draft while game media was encoding.
                            # Discard the staged result and let them confirm the current lines.
                            return {**review_job(latest, review), "reviewSubmitted": None}
                        result = publish_game_result(
                            staged[2], staged[3], review["warnings"]
                        )
                        clear_import_review(key)
                        return result
            result = finish_import(
                project, review["install"], review["warnings"], report
            )
            with lock:
                begin_publication(key, request)
                clear_import_review(key)
            return result

        # Keep the step on disk until the encoder publishes. A restart can retry
        # the saved edits without redoing preparation.
        result = job(
            resume,
            f"Finishing {project['title']}",
            key=key,
            before_queue=lambda: save(project),
            import_request=request,
        )
        pending[key]["reviewSubmitted"] = step
        return result


def generate_range_captions(data):
    from .project import number

    project = load(data["id"])
    roles = {r["id"]: r["name"] for r in project["roles"]}
    hints = []
    for hint in project.get("speakerHints", []):
        name = roles.get(hint["role"]) if hint.get("role") else hint.get("name")
        if name in roles.values():
            hints.append({**hint, "name": name})
    start = number(data["start"], 0, project["duration"])
    end = number(data["end"], start + .099999, project["duration"])
    options = dict(source=str((project_dir(project["id"]) / "guide.wav").resolve()),
                   start=start, end=end, identify=False, language=project.get("language") or "auto",
                   transcriptionMode=transcription_mode(data),
                   allowMediumDownload=data.get("allowMediumDownload") is True,
                   sourceTitle=project["title"], speakerHints=hints, speakerCount=project.get("speakerCount"))
    key = uid()
    request = ImportRequest(options, editable=False)

    def run(report):
        with prepared_import(options, key, report, request.stop, caption_range=True) as (folder, _, _, _):
            rows = json.loads((folder / "captions.json").read_bytes())
        if not rows:
            return {"message": "No speech detected in the marked range."}
        for row in rows:
            matches = [role_id for role_id, name in roles.items() if name == row.get("speakerName")]
            if len(matches) == 1:
                row["speakerRole"] = matches[0]
        return dict(status="attention", canCancel=True, captionRows=rows, message=f"{len(rows)} captions ready to review.")

    with lock:
        result = job(run, "Transcribing marked range", key=key, import_request=request)
        pending[key].update(captionProject=project["id"], rangeStart=start, rangeEnd=end)
    return result


def track_heights_path(key):
    if not isinstance(key, str) or not re.fullmatch(r"[a-f0-9]{32}", key):
        raise ValueError("Invalid project ID.")
    return APP / "timeline-views" / (key + ".json")


def read_track_heights(path):
    try:
        data = json.loads(path.read_bytes())
        return {k: v for k, v in data.items() if type(v) is int and 32 <= v <= 65535}
    except (OSError, ValueError, AttributeError):
        return {}


def update_track_height(data):
    path = track_heights_path(data["project"])
    track, height = data.get("track"), data["height"]
    if not isinstance(track, str) or not re.fullmatch(r"(stem:(guide|backing)|role:.{1,128})", track):
        raise ValueError("Invalid timeline track.")
    if height is not None and (type(height) is not int or not 32 <= height <= 65535):
        raise ValueError("Invalid track height.")
    with lock:
        heights = read_track_heights(path)
        if height is None:
            heights.pop(track, None)
        else:
            heights[track] = height
        if heights:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix("." + uid() + ".tmp")
            try:
                temp.write_text(json.dumps(heights), encoding="utf8")
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        else:
            path.unlink(missing_ok=True)
    return {"ok": True}


def handle_api(route, data, query):
    if route == "track-height":
        return update_track_height(data)
    if route == "generate-range-captions":
        return generate_range_captions(data)
    if route in ("range-caption-preview", "dismiss-range-captions"):
        with lock:
            item = pending.get(data["job"], {})
            if "captionRows" not in item:
                raise ValueError("This caption preview is no longer available.")
            if route == "range-caption-preview":
                return dict(project=item["captionProject"], start=item["rangeStart"], end=item["rangeEnd"],
                            rows=item["captionRows"])
            item.pop("captionRows")
            item.update(status="ready", canCancel=False, message="Caption preview closed.")
            return {"ok": True}
    if route == "transcription-model":
        return {"cached": cached_transcription_model("medium") is not None}
    if route == "clear-completed":
        with lock:
            completed = [key for key, item in pending.items() if item["status"] == "ready"]
            for key in completed:
                del pending[key]
                import_requests.pop(key, None)
        return {"cleared": len(completed)}
    if route == "pick":
        return {"path": dialog("file")}
    if route == "folder":
        with lock:
            if any(j["status"] in BUSY_STATUSES for j in pending.values()):
                raise ValueError("Wait for the current job before changing libraries.")
        picked = dialog("folder")
        if picked:
            directory = Path(picked)
            directory.mkdir(exist_ok=True, parents=True)
            with lock:
                if any(j["status"] in BUSY_STATUSES for j in pending.values()):
                    raise ValueError(
                        "Wait for the current job before changing libraries."
                    )
                (APP / "library.txt").write_text(str(directory), encoding="utf8")
        return {"folder": str(library())}
    if route == "demo":
        return open_demo()
    if route == "speaker-preview":
        return speaker_preview.start(data)
    if route == "discard-speaker-preview":
        return speaker_preview.discard(data["preview"])
    if route == "probe-source":
        from .prepare import probe_source

        return probe_source(data["source"])
    if route == "prepare":
        return prepare_job(data)
    if route == "trim-project":
        from .trim import trim_bounds, trim_project

        with lock:
            project = load(data["id"])
            if data.get("revision") != project.get("revision", 0):
                raise ValueError("This project changed. Reopen it before trimming.")
            start, end = trim_bounds(project, data.get("start"), data.get("end"))
            return job(lambda report: trim_project(project, start, end, report),
                       "Trimming " + project["title"])
    if route == "cancel-import":
        return cancel_import(data["job"], edit=data.get("edit") is True)
    if route in ("track-names", "confirm-track-names", "uncertain-lines", "confirm-uncertain-lines"):
        return review_action(route, data)
    if route in ("game-cast", "install"):
        with lock:
            project = load(data["id"])
            review = saved_review(project)
            if route == "install" and review:
                return {"job": project["id"]}
        if route == "game-cast":
            from .game_cast import preflight

            fit = preflight(project)
            return {
                **fit,
                "title": project["title"],
                "targets": [
                    {"id": r["id"], "name": r["name"]} for r in project["roles"]
                ],
                "revision": project.get("revision", 0),
            }
        if "revision" in data and data["revision"] != project.get("revision", 0):
            raise ValueError("The project changed. Reopen the cast before installing.")
        return install_draft_job(project, data)
    if route == "save":
        return safe_save(data["project"], data.get("writeId"))
    if route == "recover-line-edits":
        return recover_line_edits(data)
    if route == "take":
        from .audio import import_take
        from .tooling import ensure

        ensure(lambda msg: log.info(msg))
        return import_take(query["id"][0], data)
    if route == "export":
        from .audio import export

        p = load(data["id"])
        kind = data["format"]
        if kind not in ("mp4", "game"):
            raise ValueError("Choose MP4 or game files.")

        def render(report):
            from .tooling import ensure

            if kind == "mp4":
                ensure(report)
            path = export(p, kind, report)
            return {"path": str(path), "message": str(path), "exported": p["id"]}

        return job(
            render, "Exporting " + ("the mix" if kind == "mp4" else "game files")
        )
    if route == "cast":
        from .cast import suggest

        return suggest(load(data["id"]), data.get("cast", ""))
    if route == "reveal":
        directory = project_dir(data["id"])
        if not directory.is_dir():
            raise ValueError("Project not found.")
        exports = directory / "exports"
        os.startfile(str(exports if exports.is_dir() else directory))
        return {"ok": True}
    raise ValueError("Unknown action.")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # URL contains session token

    def headers_for(self, code, kind, size=None):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; object-src 'none'",
        )
        if size is not None:
            self.send_header("Content-Length", str(size))

    def reply(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf8")
        self.headers_for(code, "application/json; charset=utf-8", len(data))
        self.end_headers()
        self.wfile.write(data)

    def route(self):
        host = f"127.0.0.1:{self.server.server_port}"
        origin = self.headers.get("Origin")
        if self.headers.get("Host") != host or (origin and origin != "http://" + host):
            raise PermissionError()
        path = urlsplit(self.path)
        prefix = "/" + TOKEN + "/"
        if not path.path.startswith(prefix):
            raise PermissionError()
        return unquote(path.path[len(prefix) :]), parse_qs(path.query)

    def stream(self, file, media=False):
        size = file.stat().st_size
        lo, hi = 0, size - 1
        value = self.headers.get("Range") if media else None
        if value:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", value)
            if not m or not any(m.groups()):
                return self.send_error(416)
            if m[1]:
                lo = int(m[1])
                if m[2]:
                    hi = min(hi, int(m[2]))
            else:
                lo = max(0, size - int(m[2]))
            if lo > hi or hi < 0:
                self.headers_for(416, "text/plain", 0)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
        self.headers_for(206 if value else 200, kind, hi - lo + 1)
        if media:
            self.send_header("Accept-Ranges", "bytes")
        if value:
            self.send_header("Content-Range", f"bytes {lo}-{hi}/{size}")
        self.end_headers()
        with file.open("rb") as f:
            f.seek(lo)
            left = hi - lo + 1
            while left:
                chunk = f.read(min(left, 131072))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_GET(self):
        try:
            route, query = self.route()
            if route == "api/library":
                return self.reply(inventory())
            if route == "api/transcription-model":
                return self.reply(handle_api("transcription-model", {}, query))
            if route == "api/ping":
                return self.reply({"ok": True})
            if route == "api/speaker-preview":
                return self.reply(speaker_preview.status(query["id"][0]))
            preview = re.fullmatch(r"speaker-preview/([0-9a-f]{32})/video\.mp4", route)
            if preview:
                return self.stream(speaker_preview.video(preview[1]), True)
            if route == "api/project":
                key = query["id"][0]
                # On Windows an open reader can prevent either file's atomic replacement.
                with lock:
                    project = load(key)
                    project["trackHeights"] = read_track_heights(track_heights_path(key))
                return self.reply(project)
            if route.startswith("media/"):
                _, key, name = route.split("/")
                if not re.fullmatch(
                    r"(clip\.mp4|guide\.wav|backing\.wav|take-[a-f0-9]{32}\.wav)", name
                ):
                    raise FileNotFoundError()
                return self.stream(project_dir(key) / name, True)
            file = (HTML / (route or "index.html")).resolve()
            if not file.is_relative_to(HTML.resolve()) or not file.is_file():
                raise FileNotFoundError()
            self.stream(file)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass
        except PermissionError:
            self.send_error(403)
        except (FileNotFoundError, KeyError, ValueError):
            self.reply({"error": "File or project not found."}, 404)
        except Exception:
            log.exception("Read failed")
            self.reply({"error": "Could not open this item."}, 500)

    def do_POST(self):
        try:
            route, query = self.route()
            if not route.startswith("api/"):
                raise PermissionError()
            size = int(self.headers.get("Content-Length", 0))
            limit = 100 * 1024 * 1024 if route == "api/take" else 2 * 1024 * 1024
            if not 0 <= size <= limit:
                return self.reply({"error": "This file is too large."}, 413)
            raw = self.rfile.read(size)
            obj = raw if route == "api/take" else json.loads(raw or b"{}")
            if route in ("api/window-open", "api/window-close"):
                key = obj.get("window", "")
                if not re.fullmatch(r"[a-f0-9-]{36}", key):
                    raise ValueError("Invalid window.")
                with lock:
                    if route.endswith("open"):
                        windows.add(key)
                    else:
                        windows.discard(key)
                    last = not windows
                self.reply({"ok": True})
                if last:

                    def close_after_work():
                        time.sleep(4)
                        while True:
                            with lock:
                                if windows:
                                    return
                                busy = any(
                                    j["status"] in BUSY_STATUSES
                                    for j in pending.values()
                                )
                            if not busy:
                                self.server.shutdown()
                                return
                            time.sleep(3)

                    threading.Thread(target=close_after_work, daemon=True).start()
                return
            if route == "api/quit":
                with lock:
                    if any(j["status"] in BUSY_STATUSES for j in pending.values()):
                        raise ValueError(
                            "A media job is running. Quit after it finishes."
                        )
                self.reply({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            self.reply(handle_api(route[4:], obj, query))
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass
        except PermissionError:
            self.send_error(403)
        except Exception as e:
            log.exception("Action failed")
            self.reply({"error": str(e)[:1200] or type(e).__name__}, 400)
