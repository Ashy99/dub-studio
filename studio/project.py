from pathlib import Path
import json
import math
import os
import re
import shutil
import sys
import uuid
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
APP = Path(
    os.environ.get("DUBSTUDIO_HOME")
    or (Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DubStudio")
)
DEFAULT_LIBRARY = (
    Path("D:/youtube/Dub Studio")
    if Path("D:/").exists()
    else Path.home() / "Videos" / "Dub Studio"
)


def library():
    if root := os.environ.get("DUBSTUDIO_LIBRARY"):
        return Path(root)
    try:
        return Path((APP / "library.txt").read_text(encoding="utf8"))
    except FileNotFoundError:
        return DEFAULT_LIBRARY


def uid():
    return uuid.uuid4().hex


def role(name):
    return dict(id=uid(), name=name[:80], gain=1, mute=False, solo=False)


def cue(start, end, text, who, review=False):
    return dict(
        id=uid(),
        start=round(start, 3),
        end=round(end, 3),
        text=text,
        role=who,
        review=review,
        takes=[],
        active=None,
    )


def unnamed_tracks(project):
    """Pair each still-unnamed speaker with a voiced cue for the naming dialog."""
    tracks = []
    for item in project["roles"]:
        if item.get("detectedName") != item["name"]:
            continue
        examples = sorted(
            (
                c
                for c in project["cues"]
                if c["role"] == item["id"] and c["text"].strip()
            ),
            key=lambda c: (c.get("review", False), c["start"]),
        )
        if not examples:
            continue
        # A solo excerpt is easier to identify in the shared vocal guide.
        line = next(
            (
                c
                for c in examples
                if not any(
                    other["role"] != item["id"]
                    and c["start"] < other["end"]
                    and other["start"] < c["end"]
                    for other in project["cues"]
                )
            ),
            examples[0],
        )
        tracks.append(
            {
                "id": item["id"],
                "name": item["name"],
                "text": line["text"],
                "start": line["start"],
                "end": line["end"],
            }
        )
    return tracks


def uncertain_lines(project):
    lines = [
        {**{key: c[key] for key in ("id", "start", "end", "role", "text")},
         "reviewReason": c.get("reviewReason") or "Marked for review."}
        for c in project["cues"] if c.get("review")
    ]
    return sorted(lines, key=lambda c: (c["start"], c["end"]))


def apply_line_review(project, edits, track_names):
    lines = {c["id"]: c for c in project["cues"] if c.get("review")}
    roles = {r["id"] for r in project["roles"]}
    if not isinstance(edits, dict) or not edits.keys() <= lines.keys():
        raise ValueError("Only lines currently marked for review can be edited here.")
    for fields in edits.values():
        if not isinstance(fields, dict) or not fields.keys() <= {"text", "role", "review"}:
            raise ValueError("Choose a character, enter line text or mark the line reviewed.")
        if "text" in fields and (not isinstance(fields["text"], str) or len(fields["text"]) > 4000):
            raise ValueError("Line text must be at most 4000 characters.")
        if "role" in fields and (not isinstance(fields["role"], str) or fields["role"] not in roles):
            raise ValueError("Choose a voice track from the current project.")
        if "review" in fields and type(fields["review"]) is not bool:
            raise ValueError("The line review flag must be true or false.")
    # Both sets of edits have to validate before mutating the draft.
    changed = apply_track_names(project, track_names, unidentified_only=False)
    for key, fields in edits.items():
        line = lines[key]
        if any(line.get(field) != value for field, value in fields.items()):
            if "role" in fields and fields["role"] != line["role"]:
                line.pop("timelineSlot", None)
            line.update(fields)
            if not line.get("review"):
                line.pop("reviewReason", None)
            changed = True
    return changed


def cast_name_key(name):
    return unicodedata.normalize("NFKC", " ".join(name.split())).casefold()


def apply_track_names(project, names, *, unidentified_only=True):
    roles = {item["id"]: item for item in project["roles"]}
    if not isinstance(names, dict) or not names.keys() <= roles.keys():
        raise ValueError("Choose a voice track from the current project.")
    if unidentified_only and not names.keys() <= {item["id"] for item in unnamed_tracks(project)}:
        raise ValueError("Only unidentified tracks in this import can be named.")
    updates = {}
    for key, value in names.items():
        if not isinstance(value, str):
            raise ValueError("Enter a track name of up to 80 characters.")
        value = value.strip() if unidentified_only else " ".join(value.split())
        if len(value) > 80 or (not unidentified_only and not value):
            raise ValueError("Enter a character name of 1 to 80 characters.")
        if value and value != roles[key]["name"]:
            updates[key] = value
    name_key = str.casefold if unidentified_only else cast_name_key
    final = [name_key(updates.get(key, item["name"])) for key, item in roles.items()]
    if any(final.count(name_key(name)) > 1 for name in updates.values()):
        raise ValueError("Give each track a distinct character name.")
    for key, value in updates.items():
        roles[key]["name"] = value
        roles[key].pop("detectedName", None)
    return bool(updates)


def apply_voice_cast(project, assignments):
    """Combine identified speaker fragments, retaining all cues and their takes."""

    roles = {r["id"]: r for r in project["roles"]}
    eligible = {r["id"] for r in unnamed_tracks(project)}
    if not isinstance(assignments, dict) or not assignments.keys() <= eligible:
        raise ValueError("Only unidentified voices can be assigned here.")
    named = {key: r for key, r in roles.items() if r.get("detectedName") != r["name"]}
    by_name = {}
    for key, r in named.items():
        by_name.setdefault(cast_name_key(r["name"]), []).append(key)
    kept_labels = {
        cast_name_key(r["name"])
        for key, r in roles.items()
        if key not in assignments and key not in named
    }
    destinations = {}
    new_names = {}
    # For a new character, keep its first assigned lane as the destination.
    # Selecting an existing cast member always keeps that member's mixer settings.
    for key in roles:
        if key not in assignments:
            continue
        target = assignments[key]
        if isinstance(target, dict) and set(target) == {"role"}:
            dest = target["role"]
            if not isinstance(dest, str) or dest not in named:
                raise ValueError("Choose a character from the current cast.")
        elif (
            isinstance(target, dict)
            and set(target) == {"name"}
            and isinstance(target["name"], str)
        ):
            name = " ".join(target["name"].split())
            if not 1 <= len(name) <= 80:
                raise ValueError("Enter a character name of up to 80 characters.")
            fold = cast_name_key(name)
            matches = by_name.get(fold, [])
            if len(matches) > 1:
                raise ValueError(
                    "Several tracks already have that name. Select the intended character from the cast."
                )
            if matches:
                dest = matches[0]
            else:
                if fold in kept_labels:
                    raise ValueError(
                        f"“{name}” is also the label of an unassigned voice. Give the character a distinct name."
                    )
                dest = key
                new_names[key] = name
                by_name[fold] = [dest]
        else:
            raise ValueError(
                "Choose an existing character or enter a new character name."
            )
        destinations[key] = dest
    for key, name in new_names.items():
        roles[key]["name"] = name
        roles[key].pop("detectedName", None)
    for c in project["cues"]:
        if c["role"] in destinations:
            c["role"] = destinations[c["role"]]
    project["roles"] = [
        r for key, r in roles.items() if destinations.get(key, key) == key
    ]
    return bool(destinations)


def project_dir(key):
    if not re.fullmatch(r"[a-f0-9]{32}", str(key)):
        raise ValueError("Invalid project ID.")
    # An isolated import writes its new project under its own staging folder.
    # The selected library remains available for cast presets and local media.
    return Path(os.environ.get("DUBSTUDIO_PROJECT_STAGE") or library()) / key


def load(key):
    return json.loads((project_dir(key) / "project.json").read_text(encoding="utf8"))


def number(value, lo, hi):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or not lo <= value <= hi
    ):
        raise ValueError(f"Expected a number between {lo} and {hi}.")
    return value


def save(p, *, directory=None):
    if directory is None:
        directory = project_dir(p["id"])
    duration = number(p["duration"], 0.01, 150.1)
    if not isinstance(p["roles"], list) or len(p["roles"]) > 64:
        raise ValueError("A project can have up to 64 character tracks.")
    role_ids = {r["id"] for r in p["roles"]}
    if len(role_ids) != len(p["roles"]):
        raise ValueError("Each character track needs a distinct ID.")
    for r in p["roles"]:
        if not r["name"].strip() or len(r["name"]) > 80:
            raise ValueError("Enter a character name (up to 80 characters).")
        number(r["gain"], 0, 2)
    if len(p["cues"]) > 2000 or len({c["id"] for c in p["cues"]}) != len(p["cues"]):
        raise ValueError("Invalid cue list.")
    for c in p["cues"]:
        number(c["start"], 0, duration)
        number(c["end"], c["start"] + 0.009, duration)
        if c["role"] not in role_ids or len(c["text"]) > 4000:
            raise ValueError("Invalid cue.")
        if c["active"] is not None and not any(
            t["file"] == c["active"] for t in c["takes"]
        ):
            raise ValueError("Select an available take.")
        for take in c["takes"]:
            if (
                not re.fullmatch(r"take-[a-f0-9]{32}\.wav", take["file"])
                or not (directory / take["file"]).is_file()
            ):
                raise ValueError("The take file is missing.")
            number(take.get("offset", 0), 0, 300)
    number(p["backing"], 0, 1)
    number(p["guide"], 0, 1)
    temp = directory / ("." + uid() + ".tmp")
    temp.write_text(json.dumps(p, ensure_ascii=False, indent=2), encoding="utf8")
    os.replace(temp, directory / "project.json")


def tool(name):
    bundled = Path(sys.executable).parent
    paths = [
        bundled / "tools" / (name + ".exe"),
        ROOT / "tools" / (name + ".exe"),
        APP / "tools" / (name + ".exe"),
    ]
    if found := shutil.which(name):
        paths.append(Path(found))
    base = (
        Path(os.environ.get("LOCALAPPDATA", "."))
        / "ScreenPaint"
        / "tools"
        / "clip-engine"
    )
    paths.extend(base.glob("*/bin/" + name + ".exe"))
    for file in paths:
        if file.is_file():
            return str(file)
    raise RuntimeError(
        f"{name} is unavailable. Retry media setup with a network connection, or place {name}.exe in the app's tools folder."
    )
