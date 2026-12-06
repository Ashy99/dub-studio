"""Place caption words on voice tracks using measured word times and solo turns."""

import re
from collections import Counter, defaultdict
from difflib import SequenceMatcher

from .speaker_hints import dominant_speaker, spoken_windows


def _has_handoff(start, end, turns):
    # Concurrent voices alone cannot tell us which one spoke a given word.
    # Look for independent evidence of two speakers taking turns in this cue.
    changes = defaultdict(Counter)
    for a, b, who in turns:
        left, right = max(start, a), min(end, b)
        if left < right:
            changes[left][who] += 1
            changes[right][who] -= 1
    active, solo = Counter(), Counter()
    previous = start
    for moment, delta in sorted(changes.items()):
        if len(active) == 1:
            solo[next(iter(active))] += moment - previous
        active.update(delta)
        active = +active  # Discard speakers whose turn just ended.
        previous = moment
    return sum(seconds >= 0.16 for seconds in solo.values()) >= 2


def candidates(rows, turns):
    """Map uncertain row indices to audio windows. None means concurrent captions."""
    if len({who for _, _, who in turns}) < 2:
        return {}
    spoken = spoken_windows(rows)
    result = {}
    for i, (a, b, _, label) in enumerate(spoken):
        if label or not _has_handoff(a, b, turns):
            continue
        concurrent = any(
            i != j and min(b, end) - max(a, start) > 0.12
            for j, (start, end, _, _) in enumerate(spoken)
        )
        result[i] = None if concurrent else (a, b)
    return result


def decode_windows(candidates, duration):
    """Add acoustic context and decode nearby problem passages together."""
    windows = []
    for a, b in sorted(window for window in candidates.values() if window):
        a, b = max(0, a - 0.45), min(duration, b + 0.45)
        if windows and a <= windows[-1][1] + 0.5:
            windows[-1] = windows[-1][0], max(b, windows[-1][1])
        else:
            windows.append((a, b))
    return windows


def _key(word):
    return "".join(c for c in word.casefold() if c.isalnum())


def _align(text, window, word_times, turns):
    start, end = window
    written = [m for m in re.finditer(r"\S+", text) if _key(m[0])]
    spoken = [
        (max(start, a), min(end, b), _key(word))
        for a, b, word in word_times
        if start <= (a + b) / 2 < end and a < b and _key(word)
    ]
    if not written or not spoken:
        return None
    tokens = [_key(m[0]) for m in written]
    heard = [word for _, _, word in spoken]
    # In a long caption window the same phrase can occur more than once.
    if sum(heard[j : j + len(tokens)] == tokens for j in range(len(heard))) > 1:
        return None
    aligned = {}
    for i, j, length in SequenceMatcher(
        None, tokens, heard, autojunk=False
    ).get_matching_blocks():
        for offset in range(length):
            aligned[i + offset] = j + offset
    if (
        len(aligned) < 0.8 * len(tokens)
        or 0 not in aligned
        or len(tokens) - 1 not in aligned
    ):
        return None

    pieces = []
    first = None
    previous = None
    for i, j in aligned.items():
        a, b, _ = spoken[j]
        who, _, _ = dominant_speaker(a, b, turns)
        if who is None:
            return None
        if previous:
            prev_i, prev_j, prev_end, prev_who = previous
            if a < prev_end - 0.001:
                return None
            # Missing words can remain in the authored text inside a solo turn.
            # At a speaker boundary both neighbouring words must be anchored.
            if i != prev_i + 1 or j != prev_j + 1:
                competing = any(
                    other != who and min(a, stop) - max(prev_end, begin) > 0.10
                    for begin, stop, other in turns
                )
                if who != prev_who or competing:
                    return None
            if who != prev_who:
                char_start, onset = first
                pieces.append(
                    (
                        onset,
                        prev_end,
                        text[char_start : written[i].start()].strip(),
                        prev_who,
                    )
                )
                first = written[i].start(), a
        else:
            first = 0, a
        previous = i, j, b, who
    char_start, onset = first
    pieces.append((onset, previous[2], text[char_start:].strip(), previous[3]))
    if any(b - a < 0.025 for a, b, _, _ in pieces):
        return None
    return pieces


def split_rows(rows, candidates, word_times, turns):
    """Retain original wording; retain the whole cue for review if a cut is ambiguous."""
    output, speakers, reasons = [], {}, {}
    for i, row in enumerate(rows):
        if i in candidates:
            window = candidates[i]
            parts = _align(row[2], window, word_times, turns) if window else None
            if parts:
                for a, b, text, who in parts:
                    speakers[len(output)] = who
                    output.append((a, b, text, None))
                continue
            reasons[len(output)] = (
                "Check where the speaker changes."
                if window
                else "More than one caption covers this speaker change."
            )
        output.append(row)
    return output, speakers, reasons
