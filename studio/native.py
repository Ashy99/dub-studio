"""Create format-1 Dub Night Live library clips and their editable local drafts."""

import hashlib
import json
import os
import re
import shutil
import struct
import tempfile
import time
import unicodedata
import uuid
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

from .audio import ffmpeg
from .project import project_dir

VERSION = 1
MARKER = ".dubstudio-import.json"
LINE_UNITS = 300  # The game's text input counts UTF-16 code units.
COLORS = (
    "#ffd76a",
    "#a79af7",
    "#60dbd3",
    "#ff916a",
    "#a0df75",
    "#f398db",
    "#78b9f7",
    "#efaa56",
)

# A small raster alphabet keeps generated cast portraits reproducible and independent of installed fonts.
GLYPHS = dict(
    zip(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
        [
            "7e1111117e",
            "7f49494936",
            "3e41414122",
            "7f4141221c",
            "7f49494941",
            "7f09090901",
            "3e4149497a",
            "7f0808087f",
            "00417f4100",
            "204040403f",
            "7f08142241",
            "7f40404040",
            "7f020c027f",
            "7f0408107f",
            "3e4141413e",
            "7f09090906",
            "3e4151215e",
            "7f09192946",
            "4649494931",
            "01017f0101",
            "3f4040403f",
            "1f2040201f",
            "3f4038403f",
            "6314081463",
            "0708700807",
            "6151494543",
            "3e5149453e",
            "00427f4000",
            "6249514946",
            "2241494936",
            "1814127f10",
            "2745454539",
            "3c4a494930",
            "0161090503",
            "3649494936",
            "064949291e",
        ],
    )
)


def _portrait(path, role_name, slot, color):
    words = re.findall(r"[A-Za-z0-9]+", unicodedata.normalize("NFKD", role_name))
    initials = (
        (words[0][0] + (words[-1][0] if len(words) > 1 else "")) if words else str(slot)
    )
    rgb = tuple(bytes.fromhex(color[1:]))
    pixels = np.empty((160, 160, 3), np.uint8)
    pixels[:] = (20, 25, 44)
    y, x = np.ogrid[:160, :160]
    circle = (x - 79.5) ** 2 + (y - 79.5) ** 2
    pixels[circle <= 70**2] = rgb
    pixels[circle <= 67**2] = tuple(int(c * 0.24 + 15) for c in rgb)
    scale = 7 if len(initials) > 1 else 9
    left = (160 - (len(initials) * 6 - 1) * scale) // 2
    top = (160 - 7 * scale) // 2
    for c in initials.upper():
        for col, bits in enumerate(bytes.fromhex(GLYPHS[c])):
            for row in range(7):
                if bits & (1 << row):
                    px, py = left + col * scale, top + row * scale
                    pixels[py : py + scale, px : px + scale] = (251, 248, 238)
        left += scale * 6

    def chunk(name, data):
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data))
        )

    raw = b"".join(b"\0" + row.tobytes() for row in pixels)
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 160, 160, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _game_root(override):
    if override is None:
        roaming = os.environ.get("APPDATA")
        if not roaming:
            raise ValueError("The Windows roaming profile is unavailable.")
        override = Path(roaming) / "dub-night-live"
    root = Path(override).resolve()
    if not root.is_dir() or not any(
        (root / n).is_dir() for n in ("editor-projects", "clips")
    ):
        raise ValueError(
            "Open Dub Night Live and enter MAKE once, then try importing again."
        )
    clips = root / "clips"
    if clips.exists():
        for f in clips.glob("*/clip.json"):
            try:
                version = json.loads(f.read_text(encoding="utf-8-sig")).get(
                    "format_version"
                )
            except (OSError, ValueError, AttributeError):
                continue
            if isinstance(version, int) and version > 1:
                raise ValueError(
                    "The game has a newer local clip format. Update Dub Studio before importing."
                )
    return root


def _write(path, content):
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False), encoding="utf8")


def _hash(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _game_lines(text, start_ms, end_ms, character):
    """Split long lines at words, sharing their original time in proportion to text."""
    rest = text.strip()
    parts = []
    while len(rest.encode("utf-16-le")) > LINE_UNITS * 2:
        head = rest.encode("utf-16-le")[: LINE_UNITS * 2].decode(
            "utf-16-le", errors="ignore"
        )
        cut = len(head)
        if not rest[cut].isspace() and not head[-1].isspace():
            cut = max((i for i, ch in enumerate(head) if ch.isspace()), default=cut)
        parts.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    parts.append(rest)
    if end_ms - start_ms < len(parts):
        raise ValueError(
            f"Extend the cue at {start_ms / 1000:g}s so its text fits in timed game lines."
        )

    weights = [len(part.encode("utf-16-le")) for part in parts]
    total = sum(weights)
    elapsed = 0
    cursor = start_ms
    for index, (part, weight) in enumerate(zip(parts, weights)):
        elapsed += weight
        remaining = len(parts) - index - 1
        boundary = (
            end_ms
            if not remaining
            else round(start_ms + (end_ms - start_ms) * elapsed / total)
        )
        boundary = min(end_ms - remaining, max(cursor + 1, boundary))
        yield {
            "start_ms": cursor,
            "end_ms": boundary,
            "character": character,
            "text": part,
        }
        cursor = boundary


def _gap_gain(intervals, rate, length):
    """A five-millisecond ramp around each interval avoids clicks at cut points."""
    merged = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    env = np.ones(length, np.float32)
    fade = max(1, round(0.005 * rate))
    for a, b in merged:
        start, end = (
            min(length, round(a * rate / 1000)),
            min(length, round(b * rate / 1000)),
        )
        env[start:end] = 0
        pre, post = max(0, start - fade), min(length, end + fade)
        env[pre:start] = np.minimum(
            env[pre:start], np.linspace(1, 0, start - pre, endpoint=False)
        )
        env[end:post] = np.minimum(
            env[end:post], np.linspace(0, 1, post - end, endpoint=False)
        )
    return env


def _original_between_lines(source, output, lines, duration):
    """Keep original voices between playable lines."""
    with (
        sf.SoundFile(source) as src,
        sf.SoundFile(
            output,
            "w",
            samplerate=src.samplerate,
            channels=src.channels,
            subtype="PCM_16",
        ) as dst,
    ):
        rate = src.samplerate
        length = round(duration * rate)
        env = _gap_gain([(l["start_ms"], l["end_ms"]) for l in lines], rate, length)
        pos = 0
        while pos < length:
            n = min(65536, length - pos)
            buf = src.read(n, dtype="float32", always_2d=True, fill_value=0)
            dst.write(buf * env[pos : pos + n, None])
            pos += n


def _bake_omitted(backing, room, omitted, temp):
    # The room WAV already excludes every playable line, including overlaps.
    # Transfer selected voices into the backing so they play even with room off.
    mixed, remaining = temp / "mixed.wav", temp / "remaining.wav"
    with sf.SoundFile(room) as src:
        rate, channels = src.samplerate, src.channels
        info = sf.info(backing)
        if info.samplerate != rate or info.channels != channels:
            synced = temp / "backing-synced.wav"
            ffmpeg(
                [
                    "-i",
                    backing,
                    "-ar",
                    rate,
                    "-ac",
                    channels,
                    "-c:a",
                    "pcm_f32le",
                    synced,
                ]
            )
            backing = synced
        keep = _gap_gain(omitted, rate, src.frames)
        fmt = {
            "mode": "w",
            "samplerate": rate,
            "channels": channels,
            "subtype": "FLOAT",
        }
        with (
            sf.SoundFile(backing) as music,
            sf.SoundFile(mixed, **fmt) as bed,
            sf.SoundFile(remaining, **fmt) as gap,
        ):
            for pos in range(0, src.frames, 65536):
                guide = src.read(65536, dtype="float32", always_2d=True)
                accompaniment = music.read(
                    len(guide), dtype="float32", always_2d=True, fill_value=0
                )
                outside = guide * keep[pos : pos + len(guide), None]
                bed.write(accompaniment + guide - outside)
                gap.write(outside)
    return mixed, remaining


def _ogg(source, output, duration):
    ffmpeg(
        [
            "-i",
            source,
            "-map",
            "0:a:0",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-af",
            "apad",
            "-t",
            duration,
            "-c:a",
            "libvorbis",
            "-q:a",
            "4",
            output,
        ]
    )


def _compatible(folder, digest, file):
    """An identical import can be reused while edited, incomplete or unrelated entries survive."""
    try:
        mark = json.loads((folder / MARKER).read_text(encoding="utf8"))
        if (
            mark.get("digest") != digest
            or mark.get("writer") != VERSION
            or mark.get("manifest") != _hash(folder / file)
        ):
            return False
        for name, fingerprint in mark["assets"].items():
            asset = (folder / name).resolve()
            if not asset.is_relative_to(folder.resolve()) or not asset.is_file():
                return False
            if isinstance(fingerprint, int):
                if asset.stat().st_size != fingerprint:
                    return False
            elif _hash(asset) != fingerprint:
                return False
        return True
    except (ValueError, OSError, KeyError, TypeError):
        return False


def _mark(folder, file, digest):
    assets = {
        f.relative_to(folder).as_posix(): _hash(f)
        for f in folder.rglob("*")
        if f.is_file() and f.name != file
    }
    _write(
        folder / MARKER,
        {
            "writer": VERSION,
            "digest": digest,
            "manifest": _hash(folder / file),
            "assets": assets,
        },
    )


def publish_staged_install(stage_dir, result):
    """Move the completed editor and playable copies into the game's library."""
    if result["existing"]:
        return
    editor, playable = stage_dir / "editor", stage_dir / "playable"
    draft, clip = Path(result["editorPath"]), Path(result["path"])
    digest = json.loads((editor / MARKER).read_text(encoding="utf8"))["digest"]
    editor.rename(draft)
    try:
        playable.rename(clip)
    except OSError:
        if _compatible(draft, digest, "project.json"):
            draft.rename(editor)
        raise


def install(project, report, *, cast_mapping=None, game_root=None, stage_dir=None):
    """Build a game map. A caller supplying its own staging folder commits it separately."""
    from contextlib import nullcontext
    from .game_cast import fit, preflight

    root = _game_root(game_root)
    mapping = preflight(project, cast_mapping)["mapping"]
    roles, cues, warnings = fit(project, mapping)
    warnings = list(warnings)
    if not 1 <= len(roles) <= 8:
        raise ValueError("The game needs one to eight playable characters.")
    seconds = float(project["duration"])
    if not 0.01 <= seconds <= 150.001:
        raise ValueError("The game clip must be at most 150 seconds.")
    duration = round(seconds * 1000)
    title = project["title"].strip()[:160] + " · Dub Studio"
    language = project.get("language") or "en"
    if language == "auto":
        language = "en"
    rating = (
        project.get("ageRating")
        if project.get("ageRating") in ("all", "16+", "18+")
        else "18+"
    )
    base = project_dir(project["id"])
    separated = bool(project.get("separated"))
    media = {"video": base / "clip.mp4", "guide": base / "guide.wav"}
    if separated:
        media["backing"] = base / "backing.wav"
    else:
        warnings.append(
            "The original mix plays between lines. Music during playable lines needs a separated backing track."
        )
    ids = {role["id"]: f"c{i}" for i, role in enumerate(roles, 1)}
    characters = [
        {
            "id": ids[r["id"]],
            "name": r["name"],
            "color": COLORS[i],
            "portrait": f"portraits/c{i + 1}.png",
        }
        for i, r in enumerate(roles)
    ]
    lines = []
    for cue in sorted(cues, key=lambda c: (c["start"], c["end"])):
        a, b = round(cue["start"] * 1000), round(cue["end"] * 1000)
        if not 0 <= a < b <= duration or cue["role"] not in ids:
            raise ValueError(
                "A playable line has invalid timing or no assigned character."
            )
        lines.extend(_game_lines(cue["text"], a, b, ids[cue["role"]]))
    lines.sort(key=lambda line: (line["start_ms"], line["end_ms"]))
    if not lines:
        raise ValueError("The project needs at least one timed line with a character.")
    omitted = sorted(
        (round(c["start"] * 1000), round(c["end"] * 1000))
        for c in project["cues"]
        if not mapping[c["role"]] and c["text"].strip()
    )
    report("Checking clip assets and character assignments")
    digest = hashlib.sha256(
        json.dumps(
            [
                VERSION,
                project["id"],
                title,
                language,
                rating,
                duration,
                characters,
                lines,
                omitted,
                {key: _hash(path) for key, path in media.items()},
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    clips = root / "clips"
    drafts = root / "editor-projects"
    clips.mkdir(exist_ok=True)
    drafts.mkdir(exist_ok=True)
    for counter in range(1000):
        # A Studio edit installs a distinct version. A subsequent game edit survives
        # even when Studio requests exactly the same import again.
        project_uuid = uuid.uuid5(
            uuid.NAMESPACE_URL, f"dubstudio/local/{digest}/{counter}"
        )
        slug = f"dubstudio-{project_uuid.hex[:24]}"
        clip = clips / slug
        draft = drafts / str(project_uuid)
        result = {
            "title": title,
            "characters": len(characters),
            "lines": len(lines),
            "path": str(clip),
            "editorPath": str(draft),
            "existing": False,
            "warnings": warnings,
        }
        if _compatible(clip, digest, "clip.json") and _compatible(
            draft, digest, "project.json"
        ):
            return dict(result, existing=True)
        if not clip.exists() and not draft.exists():
            break
    else:
        raise RuntimeError("No free local import version could be allocated.")
    # The staging folder is on the same filesystem as the destination and outside
    # both game scan locations. Each visible directory is complete when renamed.
    workspace = (
        nullcontext(stage_dir)
        if stage_dir is not None
        else tempfile.TemporaryDirectory(prefix=".dubstudio-stage-", dir=root)
    )
    with workspace as temporary:
        temp = Path(temporary)
        playable = temp / "playable"
        editor = temp / "editor"
        playable.mkdir()
        editor.mkdir()
        report("Encoding the game video")
        ffmpeg(
            [
                "-i",
                media["video"],
                "-map",
                "0:v:0",
                "-map",
                "0:a:0",
                "-t",
                seconds,
                "-vf",
                "fps=30,scale='min(1280,iw)':-2,setsar=1",
                "-pix_fmt",
                "yuv420p",
                "-c:v",
                "libvpx-vp9",
                "-deadline",
                "realtime",
                "-cpu-used",
                "8",
                "-row-mt",
                "1",
                "-threads",
                "3",
                "-crf",
                "33",
                "-b:v",
                "0",
                "-c:a",
                "libopus",
                "-b:a",
                "128k",
                playable / "clip.webm",
            ]
        )
        report("Preparing the backing and original voice tracks")
        room_source = temp / "room.wav"
        _original_between_lines(media["guide"], room_source, lines, seconds)
        bed_source = media["backing"] if separated else room_source
        if separated and omitted:
            bed_source, room_source = _bake_omitted(
                bed_source, room_source, omitted, temp
            )
        _ogg(bed_source, playable / "backing.ogg", seconds)
        if separated:
            _ogg(room_source, playable / "room.ogg", seconds)
            _ogg(media["guide"], editor / "vocals.ogg", seconds)
        report("Creating character portraits and game lines")
        (playable / "portraits").mkdir()
        for i, character in enumerate(characters, 1):
            _portrait(
                playable / character["portrait"],
                character["name"],
                i,
                character["color"],
            )
        shutil.copytree(playable / "portraits", editor / "portraits")
        # The game is free to re-encode its editable files. Give it independent copies.
        shutil.copyfile(playable / "clip.webm", editor / "video.webm")
        shutil.copyfile(playable / "backing.ogg", editor / "backing.ogg")
        if separated:
            shutil.copyfile(playable / "room.ogg", editor / "room.ogg")
        thumbnail = min(duration - 1, duration // 4)
        # The local library generates its card from the video and thumbnail time.
        # The editor may also reuse this JPEG as a Workshop preview.
        ffmpeg(
            [
                "-ss",
                thumbnail / 1000,
                "-i",
                media["video"],
                "-frames:v",
                "1",
                "-vf",
                "scale='min(640,iw)':-2",
                "-q:v",
                "4",
                editor / "workshop-preview.jpg",
            ]
        )
        game = {
            "format_version": 1,
            "title": title,
            "language": language,
            "age_rating": rating,
            "video": "clip.webm",
            "backing_audio": "backing.ogg",
            "duration_ms": duration,
            "thumbnail_ms": thumbnail,
            "characters": characters,
            "lines": lines,
            "tags": [],
            "credits": {},
        }
        if separated:
            game["room_audio"] = "room.ogg"
        authored = {
            "id": str(project_uuid),
            "title": title,
            "language": language,
            "ageRating": rating,
            "description": "",
            "credits": "",
            "durationMs": duration,
            "video": "video.webm",
            "backingMode": "separated" if separated else "original-audio",
            "thumbnailMs": thumbnail,
            "characters": characters,
            "lines": [
                dict(line, id=str(uuid.uuid5(project_uuid, str(i))), draft=False)
                for i, line in enumerate(lines)
            ],
            "editedAt": int(time.time() * 1000),
            "trimStartMs": 0,
            "trimEndMs": duration,
            "backing": "backing.ogg",
            "tags": [],
            "customTags": [],
            "exportedFolder": slug,
        }
        if separated:
            authored.update(vocals="vocals.ogg", roomFollow=True)
        _write(playable / "clip.json", game)
        _write(editor / "project.json", authored)
        _mark(playable, "clip.json", digest)
        _mark(editor, "project.json", digest)
        if stage_dir is None:
            report("Adding the completed map to the local library")
            publish_staged_install(temp, result)
    return result
