import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import numpy as np
import soundfile as sf

from .captions import player_captions, write_srt
from .project import project_dir, tool, uid

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RATE = 44100


def ffmpeg(args):
    result = subprocess.run(
        [
            tool("ffmpeg"),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            *map(str, args),
        ],
        creationflags=NO_WINDOW,
        capture_output=True,
        timeout=600,
    )
    if result.returncode:
        raise RuntimeError(
            result.stderr.decode(errors="replace")[-1000:]
            or "FFmpeg could not read the media."
        )
    return result.stdout


def peaks(samples, count=128):
    if not len(samples):
        return []
    blocks = np.array_split(samples, min(count, len(samples)))
    return [round(float(np.max(np.abs(b))), 3) for b in blocks]


def import_take(key, body):
    directory = project_dir(key)
    basename = "take-" + uid() + ".wav"
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        source = Path(temp) / "input.media"
        source.write_bytes(body)
        target = Path(temp) / basename
        ffmpeg(
            [
                "-i",
                source,
                "-map",
                "0:a:0",
                "-vn",
                "-t",
                "150",
                "-ar",
                str(RATE),
                "-ac",
                "1",
                "-c:a",
                "pcm_s16le",
                target,
            ]
        )
        audio, rate = sf.read(target, dtype="float32")
        if len(audio) < rate * 0.02:
            raise ValueError("The recording is empty. Record again.")
        result = dict(
            file=basename,
            label="Take",
            offset=0,
            peaks=peaks(audio),
            duration=len(audio) / rate,
        )
        os.replace(target, directory / basename)
        return result


def mix(p, directory):
    """Stereo sum at timeline time, independent of cue or character ordering."""
    result = np.zeros((round(RATE * p["duration"]), 2), np.float32)

    def layer(filename, start, end, gain, offset=0):
        if not gain or end <= start:
            return
        i, j = round(start * RATE), min(round(end * RATE), len(result))
        path = directory / filename
        stereo = (
            ["-af", "pan=stereo|c0=c0|c1=c0"] if sf.info(path).channels == 1 else []
        )
        raw = ffmpeg(
            [
                "-ss",
                f"{offset:.6f}",
                "-i",
                path,
                "-map",
                "0:a:0",
                *stereo,
                "-t",
                f"{end - start:.6f}",
                "-ar",
                str(RATE),
                "-ac",
                "2",
                "-f",
                "f32le",
                "pipe:1",
            ]
        )
        data = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
        n = min(j - i, len(data))
        if n > 0:
            result[i : i + n] += data[:n] * gain

    if p.get("separated"):
        layer("backing.wav", 0, p["duration"], p["backing"])
    layer("guide.wav", 0, p["duration"], p["guide"])
    solo = any(r["solo"] for r in p["roles"])
    roles = {r["id"]: r for r in p["roles"]}
    for c in p["cues"]:
        r = roles[c["role"]]
        if not c["active"] or r["mute"] or (solo and not r["solo"]):
            continue
        take = next(t for t in c["takes"] if t["file"] == c["active"])
        layer(take["file"], c["start"], c["end"], r["gain"], take.get("offset", 0))
    return np.clip(result, -1, 1)


def export(p, mode, report):
    import json
    from datetime import datetime

    directory = project_dir(p["id"])
    exports = directory / "exports"
    exports.mkdir(exist_ok=True)
    suffix = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uid()[:4]
    destination = exports / (("Dub-" if mode == "mp4" else "Game-import-") + suffix)
    with tempfile.TemporaryDirectory(dir=exports) as temporary:
        stage = Path(temporary) / "ready"
        stage.mkdir()
        if mode == "mp4":
            report("Mixing the selected takes")
            sf.write(
                Path(temporary) / "mix.wav", mix(p, directory), RATE, subtype="PCM_16"
            )
            report("Writing the finished MP4")
            caption_input, caption_stream = [], []
            captions = player_captions(p)
            if captions:
                caption_file = Path(temporary) / "mix.srt"
                write_srt(captions, caption_file)
                caption_input = ["-i", caption_file]
                caption_stream = [
                    "-map",
                    "2:s:0",
                    "-c:s",
                    "mov_text",
                    "-disposition:s:0",
                    "0",
                    "-metadata:s:s:0",
                    "handler_name=Character captions",
                ]
            ffmpeg(
                [
                    "-i",
                    directory / "clip.mp4",
                    "-i",
                    Path(temporary) / "mix.wav",
                    *caption_input,
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    *caption_stream,
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "192k",
                    "-t",
                    p["duration"],
                    "-movflags",
                    "+faststart",
                    stage / "dub.mp4",
                ]
            )
        elif mode == "game":
            report("Packaging the clip, captions and character timings")
            shutil.copyfile(directory / "clip.mp4", stage / "clip.mp4")
            write_srt(p["cues"], stage / "lines.srt")
            if p.get("separated"):
                shutil.copyfile(directory / "backing.wav", stage / "backing.wav")
                shutil.copyfile(directory / "guide.wav", stage / "vocals.wav")
            names = {r["id"]: r["name"] for r in p["roles"]}
            cues = sorted(p["cues"], key=lambda c: c["start"])
            payload = {
                "schema": "dubstudio.cast/1",
                "title": p["title"],
                "duration": p["duration"],
                "characters": [{"id": i, "name": n} for i, n in names.items()],
                "cues": [
                    {k: c[k] for k in ("id", "role", "start", "end", "text", "review")}
                    for c in cues
                ],
            }
            (stage / "cast.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf8"
            )
            (stage / "character-map.txt").write_text(
                "\n".join(
                    f"{c['start']:7.3f} – {c['end']:7.3f}   {names[c['role']]}   {c['text']}"
                    for c in cues
                ),
                encoding="utf8",
            )
            (stage / "Import.txt").write_text(
                "Manual import in MAKE\n\n"
                "1. Import clip.mp4. On Split the Audio, choose Background Track and add backing.wav, "
                "then choose Vocals and add vocals.wav if those files were exported. Otherwise use Auto Split or Keep Original.\n"
                "2. Open Clip Editor and choose Import > Subtitles for lines.srt. Line Translations is for localized wording.\n"
                "3. Use character-map.txt to assign roles in a manual import. cast.json is the portable Dub Studio cue sheet.\n\n"
                "For automatic character assignments, use the playable map action in Dub Studio instead.\n",
                encoding="utf8",
            )
        else:
            raise ValueError("Unknown export format.")
        stage.rename(destination)
    return destination
