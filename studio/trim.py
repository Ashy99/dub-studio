"""Create an independent prepared project on a new, zero-based media timeline."""

import copy
import json
import re
import shutil
import tempfile
from pathlib import Path

import soundfile as sf

from .analysis import waveform
from .audio import ffmpeg
from .game_cast import load_mapping
from .project import number, project_dir, save, uid


def trim_bounds(project, start, end):
    duration = project["duration"]
    start = round(number(start, 0, duration), 3)
    end = round(number(end, 0, duration), 3)
    if round(end - start, 3) < .1:
        raise ValueError("Choose at least 0.1 seconds between In and Out.")
    if start == 0 and end == round(duration, 3):
        raise ValueError("Move In or Out to trim the project.")
    return start, end


def _window(item, start, end, minimum):
    left, right = max(item["start"], start), min(item["end"], end)
    if round(right - left, 3) < minimum:
        return False
    item["start"], item["end"] = round(left - start, 3), round(right - start, 3)
    return True


def _trimmed_project(original, start, end):
    project = copy.deepcopy(original)
    project.update(id=uid(), title=original["title"] + " (trimmed)", revision=0,
                   sourceStart=round(original.get("sourceStart", 0) + start, 3),
                   duration=round(end - start, 3))
    project.pop("importReview", None)
    project.pop("trackNameReview", None)
    kept = []
    for cue in project["cues"]:
        old_start, old_end = cue["start"], cue["end"]
        if not _window(cue, start, end, .01):
            continue
        if old_start < start:
            for take in cue["takes"]:
                take["offset"] = min(300, round(take.get("offset", 0) + start - old_start, 6))
        if old_start < start or old_end > end:
            cue["review"] = True
            cue.setdefault("reviewReason", "The trim cuts through this line. Check its words and timing.")
        kept.append(cue)
    project["cues"] = kept
    if "speakerHints" in project:
        project["speakerHints"] = [h for h in project["speakerHints"] if _window(h, start, end, .1)]
    return project


def _trim_wav(source, target, start, duration):
    # Prepared stems are PCM. Copy exactly the selected samples without another
    # lossy encode, padding silence if the existing track ends before the video.
    with sf.SoundFile(source) as audio:
        first = min(len(audio), round(start * audio.samplerate))
        frames = round(duration * audio.samplerate)
        audio.seek(first)
        with sf.SoundFile(target, "w", audio.samplerate, audio.channels, subtype=audio.subtype) as out:
            remaining = frames
            while remaining:
                count = min(65536, remaining)
                out.write(audio.read(count, dtype="float32", always_2d=True, fill_value=0))
                remaining -= count


def trim_project(original, start, end, report):
    start, end = trim_bounds(original, start, end)
    source = project_dir(original["id"])
    project = _trimmed_project(original, start, end)
    duration = project["duration"]
    destination = source.parent / project["id"]
    mapping = load_mapping(original)
    with tempfile.TemporaryDirectory(prefix=".trim-", dir=source.parent) as scratch:
        stage = Path(scratch) / "copy"
        stage.mkdir()
        report("Trimming the picture and original soundtrack…")
        # Sample the source frame held at each boundary, including the last
        # frame of a low-frame-rate video, and restart both streams at zero.
        ffmpeg(["-i", source / "clip.mp4", "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", f"fps='max(30,source_fps)',tpad=stop_mode=clone:stop_duration={original['duration']},"
                       f"trim=start={start}:end={end},setpts=PTS-STARTPTS",
                "-af", f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS,apad",
                "-t", duration, "-c:v", "libx264", "-preset", "veryfast", "-crf", 18,
                "-threads", 3, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
                "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", stage / "clip.mp4"])
        report("Trimming stems and building waveforms…")
        project["peaks"] = {"backing": [], "guide": []}
        for name in (("guide", "backing") if project.get("separated") else ("guide",)):
            stem = stage / (name + ".wav")
            _trim_wav(source / stem.name, stem, start, duration)
            project["peaks"][name] = waveform(stem)
        report("Saving the trimmed copy and its takes…")
        files = {t["file"] for c in project["cues"] for t in c["takes"]}
        for name in files:
            if not re.fullmatch(r"take-[a-f0-9]{32}\.wav", name):
                raise ValueError("Invalid take file in the source project.")
            shutil.copyfile(source / name, stage / name)
        if mapping:
            (stage / "native-cast.json").write_text(json.dumps({
                "schema": 1, "project": project["id"], "mapping": mapping
            }), encoding="utf8")
        save(project, directory=stage)
        stage.rename(destination)
    return {"project": project["id"], "message": "Trimmed copy ready: " + project["title"]}
