"""Map independent studio lanes to a game's eight playable character slots."""

import hashlib
import json
import os
import re
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from .project import library, project_dir

LIMIT = 8


def _placeholder(cue):
    return not cue["text"].strip() and cue.get("review") and not cue.get("takes")


def _profile_path(project, *, legacy=False):
    """Names can travel across imports only if the named lines and clip match."""
    names = {r["id"]: r["name"] for r in project["roles"]}
    lines = sorted(
        (round(c["start"], 3), round(c["end"], 3), names[c["role"]], c["text"].strip())
        for c in project["cues"]
        if not _placeholder(c)
    )
    identity = [project["title"], project.get("sourceStart", 0)]
    # Different trims/encoders can pad the same labelled performance with
    # different amounts of trailing silence. Only the actual lines establish cast.
    if legacy:
        identity.append(round(project["duration"], 3))
    else:
        identity[1] = round(float(identity[1]), 3)
    identity.append(lines)
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode()).hexdigest()
    return library() / ".cast-presets" / (key + ".json")


def _local_path(project):
    key = project.get("id", "")
    if re.fullmatch(r"[a-f0-9]{32}", key):
        return project_dir(key) / "native-cast.json"
    return None


def _validated(project, mapping):
    ids = {r["id"] for r in project["roles"]}
    if not isinstance(mapping, dict) or set(mapping) - ids:
        raise ValueError(
            "The cast mapping contains a track that is no longer in this project."
        )
    result = {}
    for source, targets in mapping.items():
        if targets is None:
            targets = []
        elif isinstance(targets, str):
            targets = [targets]
        if (
            not isinstance(targets, list)
            or len(targets) > LIMIT
            or any(not isinstance(t, str) or t not in ids for t in targets)
            or len(set(targets)) != len(targets)
        ):
            raise ValueError(
                "Choose up to eight distinct existing character tracks for each source line."
            )
        result[source] = list(targets)
    return result


def load_mapping(project):
    """Return a project-local mapping or a matching cross-import preset."""
    local = _local_path(project)
    if local and local.is_file():
        value = json.loads(local.read_text(encoding="utf8"))
        if value.get("schema") == 1 and value.get("project") == project["id"]:
            # A deleted role invalidates that saved decision. Never reinterpret
            # missing targets as an instruction to omit the source.
            ids = {r["id"] for r in project["roles"]}
            kept = {
                s: t
                for s, t in value["mapping"].items()
                if s in ids and isinstance(t, list) and all(v in ids for v in t)
            }
            return _validated(project, kept)
    path = _profile_path(project)
    if not path.is_file():
        path = _profile_path(project, legacy=True)
        if not path.is_file():
            return {}
    value = json.loads(path.read_text(encoding="utf8"))
    if value.get("schema") != 1:
        return {}
    ids = defaultdict(list)
    for r in project["roles"]:
        ids[r["name"]].append(r["id"])
    out = {}
    for source, targets in value["names"].items():
        if len(ids[source]) != 1 or any(len(ids[t]) != 1 for t in targets):
            return {}
        out[ids[source][0]] = [ids[t][0] for t in targets]
    return _validated(project, out)


def suggestions(project):
    mapping = {r["id"]: [r["id"]] for r in project["roles"]}
    mapping.update(load_mapping(project))
    return mapping


def _plan(project, mapping):
    roles = project["roles"]
    counts = Counter(c["role"] for c in project["cues"] if not _placeholder(c))
    if mapping is None:
        full_map = suggestions(project)
    else:
        # Editor sends the whole mapping. For partial callers, unspecified
        # source IDs mean identity, independent of a previously saved mapping.
        full_map = {r["id"]: [r["id"]] for r in roles}
        full_map.update(_validated(project, mapping))
    sources = [
        {"id": r["id"], "name": r["name"], "lines": counts[r["id"]]}
        for r in roles
        if counts[r["id"]]
    ]
    used = {target for src in sources for target in full_map[src["id"]]}
    native = [r for r in roles if r["id"] in used]
    omitted = [f"{s['name']} ({s['lines']})" for s in sources if not full_map[s["id"]]]
    warnings = []
    pending = sum(1 for c in project["cues"] if _placeholder(c))
    if pending:
        warnings.append(
            f"Skipped {pending} empty review cue{'s' if pending != 1 else ''}."
        )
    if omitted:
        warnings.append(
            "Left these parts out of the playable cast: " + ", ".join(omitted) + "."
        )
    groups = sum(s["lines"] for s in sources if len(full_map[s["id"]]) > 1)
    if groups:
        warnings.append(
            f"Assigned {groups} ensemble line{'s' if groups != 1 else ''} to simultaneous character parts."
        )
    return {
        "sources": sources,
        "mapping": full_map,
        "roles": native,
        "limit": LIMIT,
        "fits": 0 < len(native) <= LIMIT,
        "warnings": warnings,
    }


def preflight(project, mapping=None):
    plan = _plan(project, mapping)
    return {
        **plan,
        "roles": [{"id": r["id"], "name": r["name"]} for r in plan["roles"]],
    }


def fit(project, mapping=None):
    """Produce independent cue copies; source project and its edits are immutable here."""
    plan = _plan(project, mapping)
    if not plan["roles"]:
        raise ValueError(
            "No playable lines remain. Add a timed line or assign a source track to a character."
        )
    if not plan["fits"]:
        raise ValueError(
            f"This clip has {len(plan['roles'])} playable parts. Map the source tracks to at most eight game characters."
        )
    cues = []
    for c in project["cues"]:
        if _placeholder(c):
            continue
        targets = plan["mapping"][c["role"]]
        for target in targets:
            duplicate = len(targets) > 1
            key = (
                uuid.uuid5(uuid.NAMESPACE_URL, f"dubstudio:cue:{c['id']}:{target}").hex
                if duplicate
                else c["id"]
            )
            cues.append({**c, "id": key, "role": target})
    return (
        list(plan["roles"]),
        sorted(cues, key=lambda c: (c["start"], c["end"])),
        plan["warnings"],
    )


def _atomic_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        scratch.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
        )
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def save_mapping(project, mapping):
    """Persist an explicit successful fit; reuse only an identical labelled clip."""
    plan = _plan(project, mapping)
    if not plan["fits"]:
        raise ValueError("Choose one to eight playable characters before saving.")
    path = _local_path(project)
    if path is None:
        raise ValueError("A saved studio project is required.")
    full = plan["mapping"]
    _atomic_json(path, {"schema": 1, "project": project["id"], "mapping": full})
    named = {r["id"]: r["name"] for r in project["roles"]}
    active = {s["id"] for s in plan["sources"]}
    names = {
        named[s]: [named[t] for t in targets]
        for s, targets in full.items()
        if s in active
    }
    needed = set(names) | {target for targets in names.values() for target in targets}
    if all(list(named.values()).count(n) == 1 for n in needed):
        _atomic_json(_profile_path(project), {"schema": 1, "names": names})
