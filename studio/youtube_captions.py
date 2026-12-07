"""Read the selected video's native caption track on an explicit import request."""
import html
import json
import math
import re
from urllib.parse import parse_qs, urlsplit

from . import captions


_LIMIT = 8 * 1024 * 1024
_TIMING = re.compile(r"^([\d:]+[.,]\d+)\s*-->\s*([\d:]+[.,]\d+)[^\n]*\n(.+)$",
                     re.MULTILINE | re.DOTALL)


def _native_tracks(info, key):
    tracks = []
    for tag, formats in (info.get(key) or {}).items():
        for fmt in formats or []:
            if fmt.get("ext") not in ("json3", "vtt", "srt"):
                continue
            url = fmt.get("url", "")
            params = parse_qs(urlsplit(url).query)
            if "tlang" in params or not (url or fmt.get("data")):
                continue
            # yt-dlp's -orig alias and the ordinary tag can advertise the same URL.
            code = tag.removesuffix("-orig").lower()
            tracks.append((code, tag.endswith("-orig"), fmt))
    return tracks


def _candidates(info, language):
    manual = _native_tracks(info, "subtitles")
    automatic = _native_tracks(info, "automatic_captions")
    requested = (language or "auto").lower()
    if requested == "auto":
        source = (info.get("language")
                  or next((code for code, orig, _ in automatic if orig), None)
                  or next((code for code, _, _ in automatic), None))
        requested = (source or "en").lower()
        allow_others = not source
    else:
        allow_others = False
    base = requested.split("-")[0]
    for tracks, auto in [(manual, False), (automatic, True)]:
        preference = ("json3", "vtt", "srt") if auto else ("vtt", "json3", "srt")
        tracks = sorted(tracks, key=lambda item: (
            item[0] != requested, item[0].split("-")[0] != base,
            preference.index(item[2]["ext"]), not item[1]))
        seen = set()
        for code, _, fmt in tracks:
            if code.split("-")[0] != base and not allow_others:
                continue
            identity = (code, fmt["ext"])
            if identity in seen:
                continue
            seen.add(identity)
            yield code, auto, fmt


def _automatic_vtt(raw):
    previous, previous_end = "", -1
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        match = _TIMING.search(block.strip())
        if not match:
            continue
        start, end = captions.stamp(match[1]), captions.stamp(match[2])
        if end - start < 0.06:
            # YouTube briefly repeats the existing screen between rolling updates.
            continue
        lines = [html.unescape(re.sub(r"<[^>]*>", "", line)).strip()
                 for line in match[3].splitlines()]
        lines = [line for line in lines if line]
        if lines and len(lines) > 1 and lines[0] == previous and start <= previous_end + 0.10:
            lines.pop(0)
        if lines:
            previous, previous_end = lines[-1], end
            yield start, end, " ".join(lines)


def _json_rows(raw, automatic):
    events = json.loads(raw).get("events", [])
    rows, last_for_window = [], {}
    for event in events:
        segments = event.get("segs") or []
        words = "".join(segment.get("utf8", "") for segment in segments).strip()
        if not words:
            continue
        start, duration = event.get("tStartMs"), event.get("dDurationMs")
        if not all(isinstance(t, (int, float)) and math.isfinite(t)
                   for t in (start, duration)) or start < 0 or duration <= 0:
            continue
        window = event.get("wWinId")
        start, end = start / 1000, (start + duration) / 1000
        if automatic and window in last_for_window:
            prior = rows[last_for_window[window]]
            if prior[0] < start < prior[1]:
                # Rolling ASR captions can remain on screen during the next phrase.
                prior[1] = start
        last_for_window[window] = len(rows)
        rows.append([start, end, html.unescape(words)])
    return rows


def _parse(raw, kind, automatic):
    from .prepare import named_rows, read_captions

    if kind == "json3":
        items = _json_rows(raw, automatic)
    elif kind == "vtt" and automatic:
        items = _automatic_vtt(raw)
    else:
        items = read_captions(raw, kind)
    # Separated music/sound descriptions can precede spoken text in rolling VTT.
    # Don't mistake those cues for a named character.
    clean = ((s, e, re.sub(r"^\[(?:music|applause|laughter|instrumental)\]\s+", "", words,
                            flags=re.I)) for s, e, words in items
             if math.isfinite(s) and math.isfinite(e) and 0 <= s < e)
    return named_rows(clean, {}, 0, float("inf"))


def fetch(video_id, language, temp, report, *, window=None):
    """Return absolute cue times, source label and selected language, or an empty result."""
    import yt_dlp
    from yt_dlp.networking import Request
    from yt_dlp.networking.exceptions import RequestError
    from yt_dlp.utils import DownloadError, ExtractorError
    from .prepare import _youtube_options

    report("Looking for a YouTube transcript…")
    options = dict(_youtube_options(), skip_download=True, writesubtitles=True,
                   writeautomaticsub=True, ignore_no_formats_error=True,
                   socket_timeout=10, retries=1, extractor_retries=1,
                   paths={"home": str(temp)},
                   extractor_args={"youtube": {"skip": ["translated_subs"]}})
    errors = (OSError, RequestError, DownloadError, ExtractorError, ValueError)
    empty = ([], None, None)
    with yt_dlp.YoutubeDL(options) as ydl:
        try:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}",
                                    download=False, process=False)
        except errors:
            return empty
        if not info:
            return empty
        outside_window = set()
        for code, automatic, fmt in _candidates(info, language):
            if (code, automatic) in outside_window:
                continue
            try:
                raw = fmt.get("data")
                if raw is None:
                    headers = {**(info.get("http_headers") or {}), **(fmt.get("http_headers") or {})}
                    with ydl.urlopen(Request(fmt["url"], headers=headers)) as response:
                        raw = response.read(_LIMIT + 1)
                if len(raw) > _LIMIT:
                    continue
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8-sig")
                rows = _parse(raw, fmt["ext"], automatic)
            except (*errors, KeyError, TypeError, AttributeError):
                continue
            if not rows:
                continue
            if window:
                start, length = window
                rows = [row for row in rows
                        if min(start + length, row[1]) - max(start, row[0]) >= 0.06]
                if not rows:
                    outside_window.add((code, automatic))
                    continue
            return rows, "YouTube auto-captions" if automatic else "YouTube captions", code
    return empty
