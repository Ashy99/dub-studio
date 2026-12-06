"""Offline audio analysis. Models load only when a job needs them."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from pathlib import Path
from urllib.request import urlopen

from .project import APP, ROOT

MODELS = {
    "stems.tar.bz2": (
        "source-separation-models/sherpa-onnx-spleeter-2stems-fp16.tar.bz2",
        "d54561979bd2e08a51e7dbd99ac36bb47564e089eefd403636dbca93e811bba2",
    ),
    "segments.tar.bz2": (
        "speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    ),
    "embedding.onnx": (
        "speaker-recongition-models/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
        "f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498",
    ),
}
MODEL_LOCK = threading.Lock()
CPU = min(4, max(1, (os.cpu_count() or 2) // 3))
# With the bundled ERes2Net embedder, more conservative merging fragments
# dialogue into new speakers as the microphone distance and delivery change.
SPEAKER_CLUSTER_DISTANCE = 0.60
MEMBER_HASHES = {
    "vocals.fp16.onnx": "24cef84aedcd1fe87c0b743ef3370ad34dc1fabf6c9014d6128a75a538c7b668",
    "accompaniment.fp16.onnx": "d14cea55793cc531a5875f5f4da08207d1c5ab9292e8e0099a104eecb014fcc0",
    "model.onnx": "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
}


def _place(source, target):
    try:
        os.replace(source, target)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 17:
            raise
        # Some redirected Windows profile folders span volumes.
        shutil.copyfile(source, target)
        Path(source).unlink()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _asset(name, report):
    folder = APP / "models"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    route, expected = MODELS[name]
    if path.exists() and _digest(path) == expected:
        return path
    report("Downloading the local audio model…")
    with tempfile.NamedTemporaryFile(dir=os.environ.get("DUBSTUDIO_CACHE_SCRATCH", folder), delete=False) as tmp:
        scratch = Path(tmp.name)
    try:
        with (
            urlopen(
                "https://github.com/k2-fsa/sherpa-onnx/releases/download/" + route,
                timeout=55,
            ) as src,
            scratch.open("wb") as dst,
        ):
            shutil.copyfileobj(src, dst)
        if _digest(scratch) != expected:
            raise RuntimeError(
                "The downloaded model has an unexpected checksum. Please retry."
            )
        _place(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)
    return path


def model(name, member, report):
    # Extract only the explicitly requested ONNX blob. A versioned directory
    # permits new model weights without mixing them with old extracted files.
    with MODEL_LOCK:
        archive = _asset(name, report)
        if member is None:
            return str(archive)
        folder = archive.parent / MODELS[name][1][:16]
        folder.mkdir(exist_ok=True)
        dest = folder / member
        if not dest.is_file() or _digest(dest) != MEMBER_HASHES[member]:
            with tarfile.open(archive) as tar:
                entry = next(
                    m for m in tar if m.isfile() and Path(m.name).name == member
                )
                temp = Path(os.environ.get("DUBSTUDIO_CACHE_SCRATCH", folder)) / (member + ".part")
                with tar.extractfile(entry) as src, temp.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                if _digest(temp) != MEMBER_HASHES[member]:
                    raise RuntimeError(
                        "The extracted audio model has an unexpected checksum."
                    )
                _place(temp, dest)
        return str(dest)


def separate(mix, directory, report):
    import numpy as np
    import sherpa_onnx as sh
    import soundfile as sf

    vocals = model("stems.tar.bz2", "vocals.fp16.onnx", report)
    accompaniment = model("stems.tar.bz2", "accompaniment.fp16.onnx", report)
    cfg = sh.OfflineSourceSeparationConfig(
        model=sh.OfflineSourceSeparationModelConfig(
            spleeter=sh.OfflineSourceSeparationSpleeterModelConfig(
                vocals=vocals, accompaniment=accompaniment
            ),
            num_threads=CPU,
            provider="cpu",
        )
    )
    if not cfg.validate():
        raise RuntimeError("Spleeter rejected the installed model.")
    separator = sh.OfflineSourceSeparation(cfg)
    # Keep peak memory bounded while playing. Context on each edge is
    # discarded so block boundaries don't start with artificial silence.
    targets = [directory / "isolated-vocals.wav", directory / "backing.wav"]
    with (
        sf.SoundFile(mix) as source,
        sf.SoundFile(targets[0], "w", 44100, 2, subtype="PCM_16") as voice,
        sf.SoundFile(targets[1], "w", 44100, 2, subtype="PCM_16") as bed,
    ):
        rate = source.samplerate
        if rate != 44100 or source.channels != 2:
            raise ValueError("Stem input must be stereo audio at 44.1 kHz.")
        total = len(source)
        for begin in range(0, total, rate * 16):
            report(f"Separating vocals and backing · {begin / total:.0%}")
            end = min(begin + rate * 16, total)
            left, right = max(0, begin - rate), min(total, end + rate)
            source.seek(left)
            pcm = source.read(right - left, dtype="float32", always_2d=True)
            if pcm.shape[0] < rate:
                pcm = np.pad(pcm, ((0, rate - pcm.shape[0]), (0, 0)))
            output = separator.process(
                sample_rate=rate, samples=np.ascontiguousarray(pcm.T)
            )
            if len(output.stems) != 2 or output.sample_rate != rate:
                raise RuntimeError(
                    "The stem separator returned an unexpected audio layout."
                )
            for stream, stem in zip((voice, bed), output.stems):
                block = np.asarray(stem.data, dtype="float32").T[
                    begin - left : end - left
                ]
                if len(block) < end - begin:
                    block = np.pad(block, ((0, end - begin - len(block)), (0, 0)))
                stream.write(block)
    _place(targets[0], directory / "guide.wav")


def recognize_speakers(audio, report, *, speaker_count=None):
    segment = model("segments.tar.bz2", "model.onnx", report)
    embedding = model("embedding.onnx", None, report)
    report("Finding voices and overlapping lines…")
    # Sherpa's full-clip call holds the GIL. Keep the HTTP editor responsive
    # during long songs by letting a separate interpreter own the detector.
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.append(str(ROOT / "app.py"))
    with tempfile.TemporaryDirectory(prefix="dub-speakers-") as directory:
        result = Path(directory) / "turns.json"
        try:
            worker = subprocess.run(
                [
                    *command,
                    "--speaker-turns",
                    str(audio),
                    segment,
                    embedding,
                    str(result),
                    *([str(speaker_count)] if speaker_count is not None else []),
                ],
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=600,
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("Speaker detection exceeded ten minutes.") from exc
        if not result.is_file():
            detail = worker.stderr.decode(errors="replace").strip()[-450:]
            raise RuntimeError(
                detail
                or f"Speaker analysis exited without a result (code {worker.returncode})."
            )
        response = json.loads(result.read_text(encoding="utf8"))
        if worker.returncode or "error" in response:
            raise RuntimeError(
                response.get("error")
                or f"Speaker analysis exited with code {worker.returncode}."
            )
        return [tuple(turn) for turn in response["turns"]]


def speaker_turns(audio, segment, embedding, *, speaker_count=None):
    import sherpa_onnx as sh
    import soundfile as sf

    cfg = sh.OfflineSpeakerDiarizationConfig(
        segmentation=sh.OfflineSpeakerSegmentationModelConfig(
            pyannote=sh.OfflineSpeakerSegmentationPyannoteModelConfig(
                model=segment, window_shift_ratio=0.25
            ),
            num_threads=CPU,
        ),
        embedding=sh.SpeakerEmbeddingExtractorConfig(model=embedding, num_threads=CPU),
        clustering=sh.FastClusteringConfig(
            num_clusters=speaker_count if speaker_count is not None else -1,
            threshold=SPEAKER_CLUSTER_DISTANCE,
        ),
        min_duration_on=0.22,
        min_duration_off=0.25,
    )
    if not cfg.validate():
        raise RuntimeError("The speaker model could not be opened.")
    detector = sh.OfflineSpeakerDiarization(cfg)
    samples, rate = sf.read(audio, dtype="float32")
    if rate != detector.sample_rate:
        raise ValueError("Unexpected speaker analysis sample rate.")
    segments = detector.process(samples).sort_by_start_time()
    return [
        (float(x.start), float(x.end), int(x.speaker))
        for x in segments
        if x.end - x.start >= 0.12
    ]


def transcription_mode(options):
    mode = options.get("transcriptionMode", "fast")
    if mode not in ("fast", "accurate"):
        raise ValueError("Choose Fast or More accurate transcription.")
    return mode


def transcribe(audio, language, report, *, mode="fast", return_language=False, word_times=None, windows=None):
    import soundfile as sf
    from faster_whisper import WhisperModel
    from huggingface_hub import snapshot_download

    if mode == "accurate":
        names = ["medium"]
    else:
        # Preserve the fast import's existing cache preference for English.
        names = ["small.en", "small", "medium"] if language == "en" else ["small", "medium"]
    chosen = None
    for name in names:
        try:
            cached = Path(
                snapshot_download(
                    "Systran/faster-whisper-" + name,
                    local_files_only=True,
                    allow_patterns=[
                        "config.json",
                        "model.bin",
                        "tokenizer.json",
                        "vocabulary.*",
                        "preprocessor_config.json",
                    ],
                )
            )
            if (cached / "model.bin").is_file():
                chosen = str(cached)
                break
        except (OSError, ValueError):
            pass
    action = "Loading" if chosen else "Downloading"
    report(f"{action} local Whisper {name if chosen else names[0]} model…")
    decoder = WhisperModel(
        chosen or names[0], device="cpu", compute_type="int8", cpu_threads=CPU
    )
    samples, rate = sf.read(audio, dtype="float32")
    if rate != 16000 or samples.ndim != 1:
        raise ValueError("Transcription requires mono PCM at 16 kHz.")
    segments, info = decoder.transcribe(
        samples,
        language=None if language == "auto" else language,
        beam_size=5 if mode == "accurate" else 2,
        condition_on_previous_text=False,
        word_timestamps=True,
        vad_filter=False,
        clip_timestamps=[t for window in windows for t in window] if windows else "0",
    )
    lines = []
    for segment in segments:
        report(
            f"Transcribing on this PC · {min(1, segment.end / max(info.duration, 0.01)):.0%}"
        )
        if segment.no_speech_prob > 0.80 and segment.avg_logprob < -1:
            continue
        words = list(segment.words or [])
        if word_times is not None:
            word_times.extend((w.start, w.end, w.word) for w in words if w.end > w.start)
        if not words:
            if segment.text.strip():
                lines.append((segment.start, segment.end, segment.text.strip()))
            continue
        group = []
        for word in words:
            if group and (
                word.start - group[-1].end > 0.65 or word.end - group[0].start > 5.5
            ):
                lines.append(
                    (
                        group[0].start,
                        group[-1].end,
                        "".join(w.word for w in group).strip(),
                    )
                )
                group = []
            group.append(word)
        if group:
            lines.append(
                (group[0].start, group[-1].end, "".join(w.word for w in group).strip())
            )
    return (lines, info.language) if return_language else lines


def waveform(audio, count=1024):
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(audio) as stream:
        size = max(1, (len(stream) + count - 1) // count)
        return [
            round(float(np.max(np.abs(samples))), 4)
            for samples in stream.blocks(
                blocksize=size, dtype="float32", always_2d=True
            )
            if len(samples)
        ]
