"""Bind detector identities and dialogue to a user-sized cast on a new import."""

import math
import re
from collections import defaultdict
from itertools import permutations

from . import speaker_hints, voice_references
from .project import cast_name_key, cue, role


def _merged(pieces):
    result = []
    for a, b in sorted(pieces):
        if result and a <= result[-1][1]:
            result[-1] = (result[-1][0], max(result[-1][1], b))
        else:
            result.append((a, b))
    return result


def valid_turns(raw, duration):
    """Clamp model timings, merge duplicate spans, and accept opaque worker IDs."""
    spans = defaultdict(list)
    for item in raw if isinstance(raw, (list, tuple)) else ():
        if not isinstance(item, (tuple, list)) or len(item) != 3:
            continue
        a, b, who = item
        if type(who) is int:
            if who < 0:
                continue
        elif not isinstance(who, str) or not who.strip():
            continue
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (a, b)):
            continue
        a, b = max(0, a), min(duration, b)
        if b > a:
            spans[who].append((a, b))
    aliases = {who: who for who in spans if type(who) is int}
    next_id = max(aliases.values(), default=-1) + 1
    result = []
    for who, pieces in spans.items():
        if who not in aliases:
            aliases[who] = next_id
            next_id += 1
        result.extend((a, b, aliases[who]) for a, b in _merged(pieces))
    return sorted(result), aliases


def check_names(names, count):
    named = {}
    for name in names:
        if name:
            named.setdefault(cast_name_key(name), name)
    if len(named) > count:
        raise ValueError(
            f"The captions and speaker marks name {len(named)} different voices "
            f"({', '.join(named.values())}). You chose {count}. Increase the speaker "
            "count, choose Auto, or correct the names before importing."
        )
    return named


def _shared(a, b, s, e):
    return max(0, min(b, e) - max(a, s))


def _distance(a, b, spans):
    return min((max(0, s - b, a - e) for s, e in spans), default=math.inf)


def used_tracks(pool, lines):
    used = {line["role"] for line in lines}
    tracks = [r for r in pool if r["id"] in used or "detectedName" not in r] or pool[:1]
    reserved = {cast_name_key(r["name"]) for r in tracks if "detectedName" not in r}
    number = 1
    for track in tracks:
        if "detectedName" in track:
            while cast_name_key(f"Voice {number}") in reserved:
                number += 1
            track["name"] = track["detectedName"] = f"Voice {number}"
            number += 1
    return tracks


def assign(rows, turns, count, draft, hints, word_speakers, review_reasons, *, voice_matches=None, voice_marks=None, provisional=None):
    # A stereo row was decoded on an isolated channel tied to an actual cluster.
    stereo = bool(
        draft
        and rows
        and all(name and re.fullmatch(r"Voice [1-9]\d*", name) for _, _, _, name in rows)
    )
    windows = rows if draft else speaker_hints.spoken_windows(rows)
    named = check_names(
        [name for _, _, _, name in rows if not draft] + [h["name"] for h in hints], count
    )
    pool = [role(name) for name in named.values()]
    slots = {name: i for i, name in enumerate(named)}
    # Assign display numbers once, after unused anonymous slots have been discarded.
    pool.extend(dict(role("Voice"), detectedName="Voice") for _ in range(count - len(pool)))

    clusters = defaultdict(list)
    for a, b, who in turns:
        clusters[who].append((a, b))
    if stereo:
        leads = [int(name.split()[1]) - 1 for _, _, _, name in rows]
        isolated = defaultdict(list)
        for (a, b, _, _), who in zip(rows, leads):
            isolated[who].append((a, b))
        for who, spans in isolated.items():
            clusters.setdefault(who, _merged(spans))
    else:
        leads = [
            word_speakers.get(i, speaker_hints.dominant_speaker(a, b, turns, caption=True)[0])
            for i, (a, b, _, _) in enumerate(windows)
        ]
    authored = {
        i: slots[cast_name_key(name)]
        for i, (_, _, _, name) in enumerate(rows)
        if name and not draft
    }
    voters = defaultdict(set)
    for i, slot in authored.items():
        who = leads[i]
        a, b = windows[i][:2]
        if who is not None and not any(
            j != i and _shared(a, b, s, e) > 0.12 for j, (s, e, _, _) in enumerate(windows)
        ):
            voters[who].add(slot)
    authored_clusters = {
        who: pool[next(iter(v))]["name"] for who, v in voters.items() if len(v) == 1
    }
    sampled, marked, ambiguous = (
        speaker_hints.match_hints(rows, turns, hints, authored_clusters, draft=draft, stereo=stereo, voice_marks=voice_marks)
        if hints
        else ({}, {}, set())
    )
    if voice_matches and not stereo:
        marked.update(voice_matches)
        ambiguous.difference_update(voice_matches)
    direct = {**{i: slots[cast_name_key(name)] for i, name in marked.items()}, **authored}
    for who, name in sampled.items():
        voters[who].add(slots[cast_name_key(name)])
    references = defaultdict(list)
    for h in hints:
        references[slots[cast_name_key(h["name"])]].append((h["start"], h["end"]))
    local_votes = defaultdict(set)
    for i, slot in direct.items():
        a, b = windows[i][:2]
        references[slot].append((a, b))
        who = leads[i]
        if who is not None:
            local_votes[who].add(slot)
    references = {slot: _merged(references[slot]) for slot in range(count)}
    conflicted = {who for who in clusters if len(voters[who] | local_votes[who]) > 1}
    cluster_slot = {
        who: next(iter(v)) for who, v in voters.items() if len(v) == 1 and who not in conflicted
    }

    # Keep the best-supported identities when a worker over-clusters. Assign
    # their display order by first appearance, independently of the model IDs.
    pending = sorted(
        (who for who in clusters if who not in cluster_slot and who not in conflicted),
        key=lambda who: (-sum(b - a for a, b in clusters[who]), clusters[who][0][0], who),
    )
    free = set(range(count)) - set(cluster_slot.values())
    primary = sorted(pending[: len(free)], key=lambda w: (clusters[w][0][0], w))
    available = sorted(free, key=lambda slot: (slot < len(named), slot))
    # Reserve names with actual reference support before making guesses for
    # earlier turns. The game admits at most eight voices (8! permutations).
    support = {
        (who, slot): sum(_shared(a, b, s, e) for a, b in clusters[who] for s, e in references[slot])
        for who in primary
        for slot in available
    }
    if any(support.values()):
        available = max(
            permutations(available, len(primary)),
            key=lambda order: sum(support[pair] for pair in zip(primary, order)),
        )
    weak = set()
    for who, slot in zip(primary, available):
        cluster_slot[who] = slot
        if slot < len(named):
            weak.add(who)
    acoustic = defaultdict(list)
    for who, slot in cluster_slot.items():
        acoustic[slot].extend(clusters[who])
    acoustic = {slot: _merged(acoustic[slot]) for slot in range(count)}
    evidence = {slot: _merged(references[slot] + acoustic[slot]) for slot in range(count)}
    for who in clusters:
        if who in cluster_slot:
            continue

        # Simultaneous independent clusters disfavor the same lane. If they
        # never meet, use the closest established turns as a reviewed estimate.
        def affinity(slot, spans=clusters[who]):
            overlap = sum(_shared(a, b, s, e) for a, b in spans for s, e in acoustic[slot])
            distance = sum(_distance(a, b, evidence[slot]) for a, b in spans)
            return overlap, distance, slot

        cluster_slot[who] = min(range(count), key=affinity)
        weak.add(who)

    assigned = {}
    reasons = dict(review_reasons)
    brackets = speaker_hints.bracketed_samples(hints, turns) if draft and not stereo and count > 1 else []
    uncertain_match = {voice_references.WEAK, voice_references.TIED, voice_references.NO_PROFILE}
    # Place authored, explicitly marked and independently decoded parts before
    # ambiguous captions, so a guess cannot take an identified person's lane.
    ordered = sorted(
        range(len(rows)),
        key=lambda i: (
            i not in direct,
            not stereo and i not in word_speakers,
            leads[i] in weak or leads[i] is None,
            windows[i][0],
            i,
        ),
    )
    multiple_voices = len(set(cluster_slot.values())) > 1
    for i in ordered:
        a, b = windows[i][:2]
        who = leads[i]

        def local_fit(slot, a=a, b=b):
            return (
                -sum(_shared(a, b, s, e) for s, e in evidence[slot]),
                _distance(a, b, evidence[slot]),
                slot,
            )

        slot = slots[cast_name_key(provisional[i])] if provisional and i in provisional else direct.get(i)
        if brackets and reasons.get(i) in uncertain_match and i not in (voice_matches or {}):
            # A cluster can represent different characters in different passages.
            # Keep the review flag and use the two local marks for this passage only.
            for begin, end, speaker, name in brackets:
                if begin <= a and b <= end and who == speaker and not any(
                    j != i and _shared(a, b, s, e) > 0.12 for j, (s, e, _, _) in enumerate(windows)
                ):
                    slot = slots[cast_name_key(name)]
                    break
        if slot is None:
            if who in cluster_slot and who not in conflicted:
                slot = cluster_slot[who]
            else:
                slot = min(range(count), key=local_fit)
            if i in ambiguous or who in conflicted:
                reasons.setdefault(i, "Speaker references disagree here. Check the assigned voice.")
            elif who is None or who not in cluster_slot:
                reasons.setdefault(i, "No clear speaker match. Check the assigned voice.")
            elif who in weak:
                reasons.setdefault(
                    i, "The detected voice could not be matched confidently to this cast."
                )
        if (
            draft
            and multiple_voices
            and not stereo
            and i not in word_speakers
            and b - a <= 0.45 + 1e-9
            and 1 <= len(rows[i][2].split()) <= 2
        ):
            # A distant sample names a cluster; it does not verify this brief utterance.
            sampled_here = i in marked and any(
                slots[cast_name_key(h["name"])] == slot
                and _shared(a, b, h["start"], h["end"]) >= 0.60 * min(b - a, h["end"] - h["start"])
                for h in hints
            )
            if not sampled_here:
                reasons.setdefault(i, "This reply is very short. Check which voice said it.")
        concurrent = {
            j: lane
            for j, lane in assigned.items()
            if _shared(a, b, *windows[j][:2])
            >= min(0.12, (b - a) / 2, (windows[j][1] - windows[j][0]) / 2)
        }
        if (
            slot in concurrent.values()
            and i not in direct
            and not stereo
            and i not in word_speakers
        ):
            # Two separately transcribed parts can coincide even if diarization
            # missed a voice. Only use a spare lane when there is such evidence.
            for j, lane in concurrent.items():
                if lane == slot and j not in direct:
                    reasons.setdefault(j, "Simultaneous lines need a speaker check.")
            spare = set(range(count)) - set(concurrent.values())
            if spare:
                slot = min(spare, key=local_fit)
            reasons.setdefault(i, "Simultaneous lines need a speaker check.")
        assigned[i] = slot
    lines, inferred = [], set()
    for i, (a, b, text, _) in enumerate(rows):
        reason = reasons.get(i)
        line = cue(a, b, text, pool[assigned[i]]["id"], bool(reason))
        if reason:
            line["reviewReason"] = reason
        if i not in direct:
            inferred.add(line["id"])
        lines.append(line)
    mapped_turns = [(a, b, cluster_slot[who]) for a, b, who in turns]
    return pool, lines, inferred, mapped_turns
