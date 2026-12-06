"""Transcribe just the marked source audio. Proposed captions remain a preview."""

from . import analysis
from .audio import ffmpeg
from .line_timing import player_window
from .project import uid


def transcribe_range(options, stage, report):
    start, end = options["start"], options["end"]
    audio = stage / "range.wav"
    report("Reading the marked audio…")
    ffmpeg(["-ss", start, "-i", options["source"], "-t", end - start, "-vn",
            "-ac", "1", "-ar", "16000", audio])
    rows = analysis.transcribe(audio, options["language"], report,
                               mode=analysis.transcription_mode(options),
                               allow_medium_download=options.get("allowMediumDownload") is True)
    captions = []
    for a, b, words in rows:
        a, b = max(start, start + a), min(end, start + b)
        if b - a < .03 or not words.strip():
            continue
        left, right = player_window(a, b, start, end)
        captions.append(dict(id=uid(), start=left, end=right, text=words.strip(), heardStart=a, heardEnd=b))
    if captions and options.get("speakerHints"):
        from .voice_references import match_range

        full_audio = stage / "reference-guide.wav"
        ffmpeg(["-i", options["source"], "-vn", "-ac", "1", "-ar", "16000", full_audio])
        spoken = [(c["heardStart"], c["heardEnd"], c["text"], None) for c in captions]
        notes = []
        names, uncertain = match_range(full_audio, spoken, options["speakerHints"], report=report,
                                       notes=notes, speaker_count=options.get("speakerCount"))
        for index, caption in enumerate(captions):
            if index in names:
                caption["speakerName"] = names[index]
            if index in uncertain or notes:
                caption["reviewReason"] = uncertain.get(index) or notes[0]
    return captions
