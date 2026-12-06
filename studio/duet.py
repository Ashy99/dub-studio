"""Estimate two stable stereo pan positions from diarized solo turns.

When both positions are well separated, a 2x2 linear projection can suppress the
other performer before ASR. This is conditional on the actual recording. A mono
mix, moving stereo source, or correlated backing bleed should fall back to the
ordinary vocal transcription path.
"""

from __future__ import annotations

import math
from pathlib import Path
import subprocess

from . import analysis
from .project import tool


def pan_observations(pcm, rate, windows, other_windows):
    import numpy as np

    # Keep 80 ms windows fully within a solo turn. Leave a guard around ends so
    # imperfect segmentation does not teach the estimator the other singer's pan.
    size = round(rate * 0.08)
    starts = np.arange(len(pcm) // size) * size / rate
    ours = np.zeros(starts.shape, dtype=bool)
    theirs = np.zeros(starts.shape, dtype=bool)
    for a, b in windows:
        ours |= (starts >= a + 0.06) & (starts + 0.08 <= b - 0.06)
    for a, b in other_windows:
        theirs |= (starts + 0.08 > a - 0.1) & (starts < b + 0.1)
    blocks = pcm[: len(starts) * size].reshape(-1, size, 2)[ours & ~theirs]
    if not len(blocks):
        return None
    # Eigenvector of channel covariance estimates the left/right gain vector.
    cov = blocks.transpose(0, 2, 1) @ blocks / size
    energies, axes = np.linalg.eigh(cov)
    active = energies[:, 1] > max(
        0.006**2, float(np.percentile(energies[:, 1], 75)) * 0.04
    )
    if active.sum() < 6:
        return None
    energies = energies[active]
    axes = axes[active, :, -1]
    axes *= np.where(axes[:, 0:1] < 0, -1, 1)
    angles = np.arctan2(axes[:, 1], axes[:, 0])
    # Near-zero signal on one side still permits a hard-panned source.
    angles = np.where(angles < -math.pi / 2 + 0.04, angles + math.pi, angles)
    angle = float(np.median(angles))
    concentrated = energies[:, 1] / np.maximum(energies.sum(axis=1), 1e-10) > 0.96
    stable = np.abs(angles - angle) < math.radians(7)
    if (
        not -0.04 <= angle <= math.pi / 2 + 0.04
        or np.mean(stable & concentrated) < 0.76
    ):
        return None
    return np.array([math.cos(angle), math.sin(angle)]), blocks[active]


def bounded_lines(rows, windows, duration):
    """Keep ASR timing within labelled acoustic evidence with small edge slack."""
    result = []
    for a, b, text in rows:
        evidence = [(max(a, s), min(b, e)) for s, e in windows if max(a, s) < min(b, e)]
        if not evidence or not text.strip():
            continue
        coverage = sum(e - s for s, e in evidence)
        if coverage < min(0.40, (b - a) * 0.4):
            continue
        # Reject a single inferred line spanning disjoint turns with a long gap.
        if any(
            s - prev_end > 1.0 for (_, prev_end), (s, _) in zip(evidence, evidence[1:])
        ):
            return []
        start = max(0, min(s for s, _ in evidence) - 0.06, a)
        end = min(duration, max(e for _, e in evidence) + 0.06, b)
        if end - start >= 0.06:
            result.append((round(float(start), 3), round(float(end), 3), text.strip()))
    # Reject weak projections that recognised a single isolated phrase and
    # missed entire long turns. The caller can still offer the ordinary ASR draft.
    covered = 0.0
    for s, e in windows:
        hits = sorted(
            (max(a, s), min(b, e)) for a, b, _ in result if max(a, s) < min(b, e)
        )
        frontier = s
        in_turn = 0.0
        for a, b in hits:
            in_turn += max(0.0, b - max(a, frontier))
            frontier = max(frontier, b)
        if e - s >= 1.0 and in_turn < 0.25:
            return []
        covered += in_turn
    if covered < 0.55 * sum(e - s for s, e in windows):
        return []
    return result


def try_duet(guide: Path, segments: list, language: str, temp: Path, report, *, mode="fast",
             allow_medium_download=False):
    import numpy as np
    import soundfile as sf

    ids = sorted({who for _, _, who in segments})
    if len(ids) != 2 or sf.info(guide).channels != 2:
        return [], None
    turns = [sorted((a, b) for a, b, who in segments if who == i) for i in ids]
    overlaps = [
        (max(a, s), min(b, e))
        for a, b in turns[0]
        for s, e in turns[1]
        if min(b, e) - max(a, s) >= 0.20
    ]
    if sum(b - a for a, b in overlaps) < 0.35:
        return [], None
    rate = 16000
    raw = subprocess.run(
        [
            tool("ffmpeg"),
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(guide),
            "-ar",
            str(rate),
            "-ac",
            "2",
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        check=True,
        timeout=90,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    pcm = np.frombuffer(raw, dtype="<f4").reshape(-1, 2)
    obs = [pan_observations(pcm, rate, turns[i], turns[1 - i]) for i in range(2)]
    if any(item is None for item in obs):
        return [], None
    pan = np.stack([item[0] for item in obs])
    # Columns become unstable when the sources occupy nearly the same position.
    if np.linalg.cond(pan) > 5.5:
        return [], None
    inverse = np.linalg.inv(pan).astype("float32")
    for i, (_, blocks) in enumerate(obs):
        probe = blocks @ inverse
        powers = np.mean(probe**2, axis=1)
        # Demand 14 dB median rejection and at least 10 dB for three quarters
        # of windows. This allows short reverb tails in otherwise separable stems.
        leakage = powers[:, 1 - i] / np.maximum(powers[:, i], 1e-9)
        if np.median(leakage) > 0.04 or np.percentile(leakage, 75) > 0.10:
            return [], None
    separated = pcm @ inverse
    rows = []
    languages = {}
    for i, who in enumerate(ids):
        report(f"Transcribing the isolated part for Voice {who + 1}…")
        lane = separated[:, i]
        quiet_scale = max(1.0, float(np.max(np.abs(lane))) / 0.95)
        audio = temp / f"voice-{who}-16k.wav"
        sf.write(audio, lane / quiet_scale, rate, subtype="PCM_16")
        draft, detected = analysis.transcribe(audio, language, report, mode=mode, return_language=True,
                                              allow_medium_download=allow_medium_download)
        lines = bounded_lines(draft, turns[i], len(lane) / rate)
        if not lines:
            return [], None
        languages[detected] = languages.get(detected, 0) + sum(b - a for a, b, _ in lines)
        rows.extend((a, b, text, f"Voice {who + 1}") for a, b, text in lines)
    return sorted(rows, key=lambda row: (row[0], row[1])), max(languages, key=languages.get)
