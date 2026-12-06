"""Identify returning voices from the user's timed examples in this clip."""

from collections import defaultdict
from functools import lru_cache

from . import analysis
from .speaker_hints import match_hints, spoken_windows


SHORT = "Too little solo speech to compare with the marked voices."
MIXED = "More than one voice may be speaking. Check the character."
WEAK = "The voice does not clearly match a marked example."
TIED = "Several marked characters sound similar here."
NO_PROFILE = "The speaker marks need a longer, consistent solo example."


def _overlap(a, b, c, d):
    return max(0, min(b, d) - max(a, c))


def _solo_span(start, end, turns):
    if end - start < 0.70:
        return None, SHORT
    if not turns:
        return ((start, end), None) if end - start <= 8 else (None, MIXED)
    spans = sorted((max(start, a), min(end, b), who) for a, b, who in turns if a < end and start < b)
    durations = defaultdict(float)
    for a, b, who in spans:
        durations[who] += b - a
    if not durations:
        return None, SHORT
    if any(who != other and _overlap(a, b, c, d) > 0.12
           for i, (a, b, who) in enumerate(spans) for c, d, other in spans[i + 1:]):
        return None, MIXED
    lead = max(durations, key=durations.get)
    other = sum(durations.values()) - durations[lead]
    if other >= 0.15 and other >= 0.10 * durations[lead]:
        return None, MIXED
    solo = [(a, b) for a, b, who in spans if who == lead]
    # A cue or a mark can stay on screen while speech stops. Use the longest
    # uninterrupted phrase inside it. Never extend a sample into another cue.
    phrases = []
    for a, b in solo:
        if phrases and a - phrases[-1][1] <= 0.25:
            phrases[-1] = (phrases[-1][0], max(phrases[-1][1], b))
        else:
            phrases.append((a, b))
    a, b = max(phrases, key=lambda span: span[1] - span[0])
    if b - a < 0.70 or durations[lead] < min(1.2, 0.50 * (end - start)):
        return None, SHORT
    return (a, b), None


def _reference_span(start, end, turns):
    span, reason = _solo_span(start, end, turns)
    if reason != MIXED and (not span or len({who for a, b, who in turns if a < span[1] and span[0] < b}) <= 1):
        return span, False
    # The user marked a specific speaker. A second voice can intrude briefly
    # into that example without invalidating the uncontested phrase beside it.
    pieces = [(max(start, a), min(end, b), who) for a, b, who in turns if a < end and start < b]
    edges = sorted({start, end, *(t for a, b, _ in pieces for t in (a, b))})
    solo = []
    for a, b in zip(edges, edges[1:]):
        active = {who for s, e, who in pieces if s < b and e > a}
        if len(active) != 1:
            continue
        who = next(iter(active))
        if solo and solo[-1][1] == a and solo[-1][2] == who:
            solo[-1] = (solo[-1][0], b, who)
        else:
            solo.append((a, b, who))
    if not solo:
        return None, False
    a, b, who = max(solo, key=lambda t: t[1] - t[0])
    if (b - a < max(0.70, 0.60 * (end - start))
        or sum(e - s for s, e, other in solo if other != who) > 0.15):
        return None, False
    return (a, b), True


def _load_encoder(audio, report):
    import numpy as np
    import sherpa_onnx as sh
    import soundfile as sf

    pcm, rate = sf.read(audio, dtype="float32")
    if rate != 16000 or pcm.ndim != 1:
        raise ValueError("Voice examples require mono audio at 16 kHz.")
    model = analysis.model("embedding.onnx", None, report)
    encoder = sh.SpeakerEmbeddingExtractor(sh.SpeakerEmbeddingExtractorConfig(model=model, num_threads=analysis.CPU))

    @lru_cache(maxsize=256)
    def encode(start, end):
        clip = pcm[round(start * rate):round(end * rate)]
        if len(clip) < 0.70 * rate or np.max(np.abs(clip)) < 0.002:
            return None
        stream = encoder.create_stream()
        stream.accept_waveform(rate, clip)
        stream.input_finished()
        if not encoder.is_ready(stream):
            return None
        try:
            vector = np.asarray(encoder.compute(stream))
        except (RuntimeError, ValueError):
            return None
        norm = np.linalg.norm(vector)
        return vector / norm if np.isfinite(norm) and norm > 1e-8 else None

    return encode


def _consistent(vectors):
    if len(vectors) < 2:
        return vectors
    # Two conflicting examples cannot corroborate each other. With three or
    # more, retain the mutually consistent majority and discard isolated marks.
    groups = []
    for vector in vectors:
        nearby = sorted(vectors, key=lambda v: float(v @ vector), reverse=True)
        group = []
        for item in nearby:
            if all(item @ other >= 0.30 for other in group):
                group.append(item)
        groups.append(group)
    best = max(groups, key=len)
    return best if len(best) * 2 > len(vectors) else []


def _identify(voice, profiles, complete):
    import numpy as np

    ranked = []
    for name, refs in profiles.items():
        nearest = sorted(refs, key=lambda ref: float(voice @ ref), reverse=True)[:2]
        # A second independent recording must support a multi-example match.
        center = np.mean(nearest, axis=0)
        score = float(voice @ center / np.linalg.norm(center))
        ranked.append((score, name, [float(voice @ ref) for ref in nearest]))
    ranked.sort(reverse=True)
    top, name, scores = ranked[0]
    competing = len(ranked) > 1 and complete
    threshold = (0.40 if competing else 0.56) if len(scores) > 1 else (0.57 if competing else 0.68)
    if top < threshold or (len(scores) > 1 and scores[1] < 0.22):
        return None, WEAK
    if len(ranked) > 1 and top - ranked[1][0] < 0.12:
        return None, TIED
    return name, None


def _stable_rank(scores):
    best = max(scores, key=lambda name: sum(scores[name]))
    vocal, original = scores[best]
    if min(vocal, original) < 0.22:
        return None
    for name, (other_vocal, other_original) in scores.items():
        if name == best:
            continue
        v, m = vocal - other_vocal, original - other_original
        # A weak tie can flip with a small change in the mix. The same candidate
        # must still win if either recording receives twice the other's weight.
        if min(2 * v + m, v + 2 * m) <= 1e-6:
            return None
    return best


def _rank_uncertain(targets, reasons, references, turns, hints, guide, original_mix, report, notes):
    """Suggest a lane when multiple marked characters share one uninterrupted detector turn."""
    comparisons = {}
    for i, (a, b) in targets.items():
        if reasons.get(i) not in (WEAK, TIED, NO_PROFILE):
            continue
        if any(_overlap(a, b, h["start"], h["end"]) > 0 for h in hints):
            continue
        active = [(s, e) for s, e, _ in turns if a < e and s < b]
        if len(active) != 1:
            continue
        start, end = active[0]
        candidates = [name for name, examples in references.items()
                      if any(start <= span[0] and span[1] <= end for span, _, _ in examples)]
        if len(candidates) > 1:
            comparisons[i] = (a, b, candidates)
    if not comparisons:
        return {}
    try:
        mix = _load_encoder(original_mix(), report)
    except (OSError, ValueError, RuntimeError) as exc:
        notes.append("Could not compare the original mix for uncertain voices. " + str(exc)[:180])
        return {}
    guesses = {}
    for i, (a, b, candidates) in comparisons.items():
        vocal, original = guide(a, b), mix(a, b)
        if vocal is None or original is None:
            continue
        scores = {}
        for name in candidates:
            # Compare the same audio windows in both recordings. Include the
            # character's other solo examples, including performances in other shots.
            pairs = [(guide(*span), mix(*span)) for span, _, _ in references[name]]
            valid = [(u, v) for u, v in pairs if u is not None and v is not None]
            if valid:
                scores[name] = (sum(float(vocal @ u) for u, _ in valid) / len(valid),
                                sum(float(original @ v) for _, v in valid) / len(valid))
        if len(scores) != len(candidates):
            continue
        best = _stable_rank(scores)
        if best is not None:
            guesses[i] = best
    return guesses


def match(audio, rows, turns, hints, *, draft, report, notes, speaker_count=None, partial=False,
          original_mix=None, provisional=None):
    """Return confident row names, review reasons and marks usable beyond their own line."""
    windows = rows if draft else spoken_windows(rows)
    targets = {}
    reasons = {}
    for i, (a, b, text, label) in enumerate(windows):
        if (label and not draft) or not text.strip():
            continue
        if any(_overlap(a, b, h["start"], h["end"]) >= 0.60 * min(b - a, h["end"] - h["start"]) for h in hints):
            continue  # Explicit marks and conflicting marks use the existing time-based resolver.
        if any(j != i and _overlap(a, b, c, d) > 0.12 for j, (c, d, _, _) in enumerate(windows)):
            reasons[i] = MIXED
            continue
        span, reason = _solo_span(a, b, turns)
        if reason:
            reasons[i] = reason
        else:
            targets[i] = span
    if not targets:
        return {}, reasons, None

    references = defaultdict(list)
    for hint in sorted(hints, key=lambda h: h["end"] - h["start"], reverse=True):
        name, a, b = hint["name"], hint["start"], hint["end"]
        if any(h["name"] != name and _overlap(a, b, h["start"], h["end"]) > 0.10 for h in hints):
            continue
        spoken = [(max(a, c), min(b, d), label) for c, d, _, label in windows if _overlap(a, b, c, d) > 0.1]
        if not turns and not spoken and not partial:
            continue
        if any(not draft and label and label.casefold() != name.casefold() for _, _, label in spoken):
            continue
        if any(_overlap(c, d, e, f) > 0.12 for j, (c, d, _) in enumerate(spoken) for e, f, _ in spoken[j + 1:]):
            continue
        span, trimmed = _reference_span(a, b, turns)
        if span and not any(_overlap(*span, *used) > 0.05 for used, _, _ in references[name]):
            references[name].append((span, (name, a, b), trimmed))
    if not any(references.values()):
        return {}, {**reasons, **dict.fromkeys(targets, NO_PROFILE)}, set()
    report("Comparing marked voices with dialogue on this PC…")
    try:
        encode = _load_encoder(audio, report)
    except (OSError, RuntimeError, ValueError) as exc:
        notes.append("Could not compare the marked voices. " + str(exc)[:180])
        return {}, {**reasons, **dict.fromkeys(targets, "Voice comparison was unavailable. Check the character.")}, set()
    profiles = {}
    voice_marks = set()
    for name, examples in references.items():
        recordings = [(v, key, trimmed) for span, key, trimmed in examples if (v := encode(*span)) is not None]
        clean = [v for v, _, trimmed in recordings if not trimmed]
        refs = _consistent(clean)
        recovered = [v for v, _, trimmed in recordings if trimmed]
        if refs:
            # A partially mixed example cannot invalidate independent clean marks.
            refs = refs + [v for v in recovered if all(v @ ref >= 0.30 for ref in refs)]
        elif not clean and len(recovered) >= 2:
            refs = _consistent(recovered)
        if refs:
            profiles[name] = refs
            accepted = {id(v) for v in refs}
            # Cropped examples identify cues by their embedding only. The full
            # marked window still contains a second cluster and cannot name it.
            voice_marks.update(key for v, key, trimmed in recordings if id(v) in accepted and not trimmed)
    if not partial:
        missing = list(dict.fromkeys(h["name"] for h in hints if h["name"] not in profiles))
        if missing:
            notes.append("Studio could not build a reliable voice reference for " + ", ".join(missing)
                         + ". Check their returning lines by ear.")
    complete = len(profiles) == len({h["name"] for h in hints}) and (
        speaker_count is None or len(profiles) >= speaker_count
    )
    matches = {}
    for index, (i, span) in enumerate(targets.items()):
        if index and index % 12 == 0:
            report(f"Comparing marked voices · {index}/{len(targets)} lines")
        if not profiles:
            name, reason = None, NO_PROFILE
        else:
            voice = encode(*span)
            name, reason = _identify(voice, profiles, complete) if voice is not None else (None, SHORT)
        if name:
            matches[i] = name
        else:
            reasons[i] = reason
    if original_mix and provisional is not None and len(references) >= 2:
        provisional.update(_rank_uncertain(targets, reasons, references, turns, hints, encode, original_mix, report, notes))
    return matches, reasons, voice_marks


def match_range(audio, rows, hints, *, report, notes, speaker_count=None, turns=()):
    """Name only these new ASR rows. Audio, cue times and marks use the full clip clock."""
    if not rows or not hints:
        return {}, {}
    matches, reasons, _ = match(audio, rows, turns, hints, draft=True, report=report,
                                notes=notes, speaker_count=speaker_count, partial=True)
    _, marked, mixed = match_hints(rows, turns, hints, {}, draft=True, stereo=False, voice_marks=set())
    matches.update(marked)
    for i in mixed:
        matches.pop(i, None)
        reasons[i] = MIXED
    return matches, reasons
