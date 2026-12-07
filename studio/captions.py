import html
import json
import re


def stamp(value):
    fields = value.replace(",", ".").split(":")
    return sum(float(s) * 60**i for i, s in enumerate(reversed(fields)))


def subtitles(raw, kind):
    if kind == "json3":
        for event in json.loads(raw).get("events", []):
            text = "".join(s.get("utf8", "") for s in event.get("segs", [])).strip()
            if text and event.get("dDurationMs", 0) > 0:
                yield (
                    event["tStartMs"] / 1000,
                    (event["tStartMs"] + event["dDurationMs"]) / 1000,
                    text,
                )
        return
    previous = ""
    for block in re.split(r"\n\s*\n", raw.replace("\r", "").strip()):
        match = re.search(
            r"([\d:]+[.,]\d+)\s*-->\s*([\d:]+[.,]\d+)[^\n]*\n([\s\S]+)", block
        )
        if match:
            lines = [s.strip() for s in match[3].splitlines() if s.strip()]
            if kind == "vtt" and len(lines) > 1 and lines[0] == previous:
                lines.pop(0)
            if lines:
                previous = lines[-1]
            text = re.sub(
                r"<v(?:\.[^\s>]+)?\s+([^>]+)>", r"\1: ", " ".join(lines), flags=re.I
            )
            yield (
                stamp(match[1]),
                stamp(match[2]),
                html.unescape(re.sub("<[^>]*>", "", text)),
            )


def clipped(items, start, length):
    result = []
    for s, e, text, *labels in items:
        a, b = max(0, s - start), min(length, e - start)
        text = " ".join(text.split())
        if b - a >= 0.06 and text:
            result.append((round(a, 3), round(b, 3), text, *labels))
    return result


def player_captions(project):
    """MP4 timed text uses one active packet, so stack all voices in that packet."""
    changes = {}
    names = {r["id"]: r["name"] for r in project["roles"]}
    for cue in project["cues"]:
        if not cue["text"].strip():
            continue
        changes.setdefault(cue["start"], []).append((cue, True))
        changes.setdefault(cue["end"], []).append((cue, False))
    active = {}
    result = []
    last = 0
    for moment, events in sorted(changes.items()):
        if active and moment > last:
            result.append(
                {"start": last, "end": moment, "text": "\n".join(active.values())}
            )
        for cue, begins in events:
            if begins:
                active[cue["id"]] = f"{names[cue['role']]}: {cue['text']}"
            else:
                active.pop(cue["id"], None)
        last = moment
    return result


def write_srt(cues, path):
    def ts(t):
        ms = round(t * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    path.write_text(
        "".join(
            f"{i}\n{ts(c['start'])} --> {ts(c['end'])}\n{c['text']}\n\n"
            for i, c in enumerate(
                sorted(
                    (x for x in cues if x["text"].strip()), key=lambda x: x["start"]
                ),
                1,
            )
        ),
        encoding="utf-8",
    )
