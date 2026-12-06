"""Match user-marked speaker samples to dialogue on the cropped clip's time axis."""

from collections import Counter, defaultdict
import math
import re

from .project import cast_name_key


def _number(value):
    return type(value) is int or type(value) is float and math.isfinite(value)


def validate_hints(value, duration):
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > 64:
        raise ValueError("Use up to 64 speaker samples per clip.")
    names = {}
    result = []
    for hint in value:
        if not isinstance(hint, dict):
            raise ValueError("Each speaker sample needs a name, time range and box.")
        name = hint.get("name")
        if (
            not isinstance(name, str)
            or not name.strip()
            or len(name.strip()) > 80
            or not name.isprintable()
        ):
            raise ValueError(
                "Give each speaker sample a name of 1–80 visible characters."
            )
        name = " ".join(name.split())
        name = names.setdefault(name.casefold(), name)
        start, end = hint.get("start"), hint.get("end")
        if not (
            _number(start)
            and _number(end)
            and 0 <= start < end <= duration + 0.001
            and end - start >= 0.1 - 1e-9
        ):
            raise ValueError(
                "Mark at least 0.1 seconds inside the selected clip for each speaker."
            )
        box = hint.get("box")
        if (
            not isinstance(box, list)
            or len(box) != 4
            or not all(_number(v) for v in box)
        ):
            raise ValueError("Draw a box around the speaker inside the video.")
        x, y, w, h = box
        if not (
            0 <= x < 1
            and 0 <= y < 1
            and w > 0
            and h > 0
            and x + w <= 1 + 1e-8
            and y + h <= 1 + 1e-8
        ):
            raise ValueError("Draw a box around the speaker inside the video.")
        sample = dict(
            name=name, start=start, end=min(end, duration),
            box=[x, y, min(w, 1 - x), min(h, 1 - y)],
        )
        if isinstance(hint.get("role"), str) and re.fullmatch(r"[a-f0-9]{32}", hint["role"]):
            sample["role"] = hint["role"]
        result.append(sample)
    return result


def bind_roles(hints, roles):
    """An imported project has fresh role IDs, even when its marks came from an old draft."""
    ids = defaultdict(list)
    for role in roles:
        if "detectedName" not in role:
            ids[cast_name_key(role["name"])].append(role["id"])
    result = []
    for hint in hints:
        sample = {key: value for key, value in hint.items() if key != "role"}
        matching = ids[cast_name_key(sample["name"])]
        if len(matching) == 1:
            sample["role"] = matching[0]
        result.append(sample)
    return result


def _shared(a, b, start, end):
    return max(0, min(b, end) - max(a, start))


def dominant_speaker(start, end, segments, *, caption=False):
    # Sample windows are deliberate. Subtitles can stay on screen through
    # pauses. Both need at least 80% agreement among the detected voices.
    spans = defaultdict(list)
    for a, b, who in segments:
        if a < end and start < b:
            spans[who].append((max(start, a), min(end, b)))
    scores = Counter()
    for who, pieces in spans.items():
        last = start
        for a, b in sorted(pieces):
            scores[who] += max(0, b - max(a, last))
            last = max(last, b)
    if scores:
        who, score = scores.most_common(1)[0]
        span = end - start
        required = max(0.15 * span, min(0.35, 0.60 * span)) if caption else 0.60 * span
        if score >= required and score >= 0.80 * scores.total():
            return who, score, False
    return None, 0, len(scores) > 1


def spoken_windows(rows):
    """Use line onsets for evidence in two-line rolling captions, preserving display times."""
    ordered = sorted(range(len(rows)), key=lambda i: rows[i][0])
    staggered = [
        (i, j, k)
        for i, j, k in zip(ordered, ordered[1:], ordered[2:])
        if rows[i][0] + 0.25 < rows[j][0] < rows[i][1] - 0.08
    ]
    # A rolling pair often leaves the screen at the start of the line two
    # positions later. Require this repeated signature across the clip before
    # treating staggered display intervals as successive speech.
    matches = sum(abs(rows[k][0] - rows[i][1]) < 0.12 for i, _, k in staggered)
    if matches < 3 or matches * 2 < len(staggered):
        return rows
    result = list(rows)
    for i, j in zip(ordered, ordered[1:]):
        a, b, words, name = rows[i]
        next_start = rows[j][0]
        if a + 0.25 < next_start < b:
            result[i] = (a, next_start, words, name)
    return result


def bracketed_samples(hints, turns):
    """Find gaps between same-name marks inside one uninterrupted, uncontested turn."""
    ordered = sorted(hints, key=lambda hint: hint["start"])
    result = []
    for left, right in zip(ordered, ordered[1:]):
        if left["name"] != right["name"] or left["end"] >= right["start"]:
            continue
        start, end = left["start"], right["end"]
        if any(h is not left and h is not right and h["start"] < end and h["end"] > start for h in ordered):
            continue
        active = [(a, b, who) for a, b, who in turns if a < end and b > start]
        if len(active) == 1 and active[0][0] <= start and active[0][1] >= end:
            result.append((left["end"], right["start"], active[0][2], left["name"]))
    return result


def match_hints(rows, segments, hints, authored_clusters, *, draft, stereo, voice_marks=None):
    """Return trusted cluster names, line names and indices needing review.

    A box identifies whom the user marked in that shot. Two boxes in the same
    frame cannot identify which transcript belongs to which voice in mono audio.
    """
    if not draft:
        rows = spoken_windows(rows)
    canonical = {
        label.casefold(): label for _, _, _, label in rows if label and not draft
    }
    votes = defaultdict(set)
    direct = defaultdict(set)
    crowded = set()
    for hint in hints:
        start, end = hint["start"], hint["end"]
        name = canonical.get(hint["name"].casefold(), hint["name"])
        hits = sorted(
            (max(a, start), min(b, end), i)
            for i, (a, b, _, _) in enumerate(rows)
            if a < end and start < b
        )
        other_hint = any(
            h["name"].casefold() != name.casefold()
            and _shared(start, end, h["start"], h["end"]) >= 0.1 - 1e-9
            for h in hints
        )
        conflicts_with_caption = False
        concurrent_text = False
        furthest = start
        for n, (a, b, i) in enumerate(hits):
            line_start, line_end, _, label = rows[i]
            concurrent = (
                furthest > a + 0.02 or n + 1 < len(hits) and hits[n + 1][0] < b - 0.02
            )
            furthest = max(furthest, b)
            if b - a < 0.60 * min(end - start, line_end - line_start):
                continue
            concurrent_text |= concurrent
            if label and not draft:
                conflicts_with_caption |= label.casefold() != name.casefold()
            elif concurrent or other_hint:
                crowded.add(i)
            else:
                direct[i].add(name)
        who, weight, _ = dominant_speaker(start, end, segments)
        if (
            who is not None
            and weight >= 0.5
            and (voice_marks is None or (hint["name"], start, end) in voice_marks)
            and not other_hint
            and not conflicts_with_caption
            and not concurrent_text
        ):
            votes[who].add(name)
    # Two different references for one cluster invalidate propagation, even if
    # one speaker has many more samples. Authored caption identities win.
    names = {
        who: next(iter(choices))
        for who, choices in votes.items()
        if len(choices) == 1
        and (
            who not in authored_clusters
            or authored_clusters[who].casefold() == next(iter(choices)).casefold()
        )
    }
    labels = {}
    uncertain = set()
    for i, (a, b, _, original) in enumerate(rows):
        if original and not draft:
            continue
        if stereo:
            # Isolated duet transcription carries the actual cluster in its label,
            # including during overlaps between two independently decoded lines.
            lead = int(original.split()[1]) - 1
            mixed = False
        else:
            lead, _, mixed = dominant_speaker(a, b, segments, caption=True)
        mapped = names.get(lead)
        candidates = direct.get(i, set())
        if len(candidates) > 1 or (candidates and mixed):
            uncertain.add(i)
        elif i in crowded:
            if stereo and mapped:
                labels[i] = mapped
            else:
                uncertain.add(i)
        elif candidates:
            labels[i] = next(iter(candidates))
        elif mapped:
            labels[i] = mapped
        elif not stereo and any(
            who in names and s < b and a < e for s, e, who in segments
        ):
            # A weak or mixed turn must not inherit a sampled name from just
            # a few words at one end of the caption.
            uncertain.add(i)
    return names, labels, uncertain
