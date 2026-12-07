"""Prepare one new local project. Publish project.json only after its assets exist."""

import html
import json
import math
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import analysis, captions, counted_cast, handoffs, speaker_hints, voice_references, youtube_captions
from .project import cue, library, project_dir, role, save, tool, uid


def run(toolname, args):
    p = subprocess.run(
        [tool(toolname), *map(str, args)],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        timeout=600,
    )
    if p.returncode:
        message = p.stderr.decode("utf8", "replace").strip().splitlines()
        raise RuntimeError(
            f"{toolname} could not process the clip. "
            + (message[-1][:240] if message else "Check the source media.")
        )
    return p.stdout


def ffmpeg(args):
    return run("ffmpeg", ["-y", "-nostdin", "-loglevel", "error", *args])


def youtube_id(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Paste a YouTube video link or choose a local video.")
    if host == "youtu.be":
        key = parsed.path.strip("/").split("/")[0]
    elif host in (
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
    ):
        parts = parsed.path.strip("/").split("/")
        key = (
            parts[1]
            if len(parts) >= 2 and parts[0] in ("shorts", "embed", "live")
            else parse_qs(parsed.query).get("v", [""])[0]
        )
    else:
        raise ValueError("Only YouTube video links are supported.")
    if not re.fullmatch(r"[a-zA-Z0-9_-]{11}", key):
        raise ValueError("Paste a link to one YouTube video.")
    return key


def link_start(url):
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    hint = (
        query.get("t")
        or query.get("start")
        or parse_qs(parsed.fragment).get("t")
        or ["0"]
    )[0]
    if re.fullmatch(r"\d+(?:\.\d+)?", hint):
        return float(hint)
    parts = re.fullmatch(
        r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+(?:\.\d+)?)s)?", hint, re.IGNORECASE
    )
    if parts and any(parts.groups()):
        return sum(
            float(x or 0) * scale for x, scale in zip(parts.groups(), (3600, 60, 1))
        )
    return 0


def cached_source(key):
    folders = [Path.home() / "Downloads", library().parent]
    for directory in folders:
        if directory.is_dir():
            for file in directory.iterdir():
                if (
                    file.is_file()
                    and file.suffix.lower() in (".mp4", ".mkv", ".webm")
                    and f"[{key}]" in file.stem
                ):
                    return file
    return None


def read_captions(raw, kind):
    if kind not in ("vtt", "srt"):
        return list(captions.subtitles(raw, kind))
    blocks = []
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        header, separator, body = block.partition("-->")
        timing, newline, lines = body.partition("\n")
        voices = re.findall(
            r"<v(?:\.[^\s>]+)?\s+([^>]+)>(.*?)(?=</v>|<v(?:\.|\s)|$)",
            lines,
            re.DOTALL | re.IGNORECASE,
        )
        if not voices:
            statements = [line.strip() for line in lines.splitlines() if line.strip()]
            labelled = [
                re.fullmatch(r"-?\s*([^:!?]{1,40}):\s*(.+)", line)
                for line in statements
            ]
            if len(labelled) > 1 and all(
                m and any(ch.isalpha() for ch in m[1]) for m in labelled
            ):
                voices = [(m[1], m[2]) for m in labelled]
        if len(voices) > 1 and separator and newline:
            for name, line in voices:
                words = html.unescape(re.sub("<[^>]*>", "", line)).strip()
                if words:
                    blocks.append(f"{header}-->{timing}\n{name.strip()}: {words}")
        else:
            blocks.append(block)
    return list(captions.subtitles("\n\n".join(blocks), kind))


_recent_metadata = {}
_metadata_lock = threading.Lock()


def _youtube_options():
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "writesubtitles": False,
        "writeautomaticsub": False,
        "cachedir": False,
        "socket_timeout": 20,
        "retries": 2,
        "ffmpeg_location": tool("ffmpeg"),
        "format": "b[height<=720][ext=mp4]/bv[height<=720]+ba/b[height<=720]/b",
        "overwrites": True,
        "noprogress": True,
    }
    if shutil.which("node"):
        options["js_runtimes"] = {"node": {}}
    return options


def _media_info(info):
    # The extractor also advertises caption URLs. Only hand media metadata to
    # the crop cache, download worker and its ffmpeg postprocessors.
    return {k: v for k, v in info.items()
            if k not in ("subtitles", "automatic_captions", "requested_subtitles")}


def _check_finished(info):
    if info.get("is_live") or info.get("live_status") in (
        "is_live",
        "is_upcoming",
        "post_live",
    ):
        raise ValueError("Choose a finished video with a fixed timeline.")


def probe_source(source):
    """Read the original timeline before committing to a download or a crop."""
    from .tooling import ensure

    source = str(source).strip()
    key = youtube_id(source) if "://" in source else None
    local = cached_source(key) if key else Path(source)
    ensure(lambda _message: None, key is not None and local is None)
    if local is not None:
        if not local.is_file():
            raise ValueError("Choose an existing local video.")
        metadata = json.loads(
            run(
                "ffprobe",
                [
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    local,
                ],
            )
        )
        duration = metadata.get("format", {}).get("duration")
        title = local.stem
    else:
        from yt_dlp import YoutubeDL

        with YoutubeDL(_youtube_options()) as ydl:
            info = ydl.extract_info(
                f"https://www.youtube.com/watch?v={key}", download=False
            )
        _check_finished(info)
        title = info.get("title") or key
        duration = info.get("duration")
        # Handoff avoids a second online extraction. Limit both retained metadata
        # and its lifetime because YouTube's stream URLs expire.
        with _metadata_lock:
            if key not in _recent_metadata and len(_recent_metadata) >= 4:
                del _recent_metadata[next(iter(_recent_metadata))]
            _recent_metadata[key] = (time.monotonic(), _media_info(info))
    try:
        duration = float(duration)
        if not math.isfinite(duration) or duration < 0.1:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError(
            "Could not read the source duration. Try another link or video file."
        ) from None
    return {
        "duration": duration,
        "title": title,
        "start": link_start(source) if key else 0,
        "youtubeId": key,
    }


def take_metadata(key):
    with _metadata_lock:
        handoff = _recent_metadata.pop(key, None)
    if handoff and time.monotonic() - handoff[0] < 180:
        return handoff[1]
    return None


def fetch_source(key, start, length, temp, report, *, metadata=None):
    from yt_dlp import YoutubeDL
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
    from yt_dlp.utils import DownloadError, download_range_func

    opts = _youtube_options()
    opts["outtmpl"] = str(temp / "source.%(ext)s")
    url = f"https://www.youtube.com/watch?v={key}"
    report("Reading YouTube video…")
    with ExitStack() as stack:
        # yt-dlp's section downloader chooses its backend before it has a
        # YoutubeDL instance. Mirror the CLI's per-job binary selection.
        location = FFmpegPostProcessor._ffmpeg_location
        stack.callback(location.reset, location.set(opts["ffmpeg_location"]))
        ydl = stack.enter_context(YoutubeDL(opts))
        info = _media_info(metadata or take_metadata(key) or ydl.extract_info(url, download=False))
        _check_finished(info)
        duration = float(info.get("duration") or 0)
        if duration and start >= duration:
            raise ValueError("The requested section starts after the video ends.")
        delta = start
        if duration > max(60, length * 2):
            # Have the downloader seek the remote stream for long videos.
            ydl.params["download_ranges"] = download_range_func(
                None, [(start, min(start + length, duration))]
            )
            ydl.params["force_keyframes_at_cuts"] = True
            delta = 0
        report("Downloading the selected video…")
        try:
            ydl.process_ie_result(info, download=True)
        except DownloadError:
            if "download_ranges" not in ydl.params or duration > 1200:
                raise
            report("This stream needs a full download before trimming…")
            ydl.params.pop("download_ranges")
            ydl.params["force_keyframes_at_cuts"] = False
            ydl.params["continuedl"] = False
            delta = start
            ydl.extract_info(url, download=True)
    files = [
        p
        for p in temp.glob("source.*")
        if p.suffix in (".mp4", ".mkv", ".webm", ".mov") and ".part" not in p.name
    ]
    if not files:
        raise ValueError("YouTube did not return playable video and audio.")
    return (
        max(files, key=lambda p: p.stat().st_size),
        delta,
        info.get("title") or key,
    )


def sidecars(source):
    base = source.with_suffix("")
    source_stem = base.name.casefold()
    found = []
    for f in source.parent.iterdir():
        name = f.stem.casefold()
        if (
            f.is_file()
            and f.suffix.lower() in (".srt", ".vtt", ".json3")
            and (name == source_stem or name.startswith(source_stem + "."))
        ):
            found.append(f)
    found.sort(
        key=lambda x: (
            x.stem.casefold() != source_stem,
            x.suffix.lower() != ".srt",
            len(x.name),
        )
    )
    if not found:
        return [], {}
    file = found[0]
    rows = read_captions(
        file.read_text(encoding="utf-8-sig", errors="replace"), file.suffix.lower()[1:]
    )
    maps = []
    for candidate in source.parent.glob("* - Character Map.txt"):
        prefix = candidate.name[: -len(" - Character Map.txt")].casefold()
        if source_stem == prefix or source_stem.startswith(
            (prefix + " ", prefix + ".")
        ):
            maps.append(candidate)
    assignments = {}
    if len(maps) == 1 and file.suffix.lower() == ".srt":
        raw = maps[0].read_text(encoding="utf-8-sig", errors="replace")
        for m in re.finditer(
            r"(?m)^\s*(\d+)\.\s+\d+:\d+:\d+\s*[–—-]\s*\d+:\d+:\d+\s+(.+?)\s*$", raw
        ):
            assignments[int(m[1]) - 1] = m[2].strip()[:80]
    return rows, assignments


def named_rows(raw, mapping, start, length):
    rows = []
    for idx, (s, e, text) in enumerate(raw):
        clipped = captions.clipped([(s, e, text)], start, length)
        if not clipped:
            continue
        a, b, words = clipped[0]
        name = mapping.get(idx)
        # Speaker-labelled subtitles are stronger evidence than clustering.
        label = re.match(r"^(?:\[([^\]]{1,45})\]|([^:!?.\n]{1,40}):)\s+(.+)$", words)
        if label and label[2] and not any(ch.isalpha() for ch in label[2]):
            label = None
        if label and not name:
            name = (label[1] or label[2]).strip()
            words = label[3]
        if words.strip("♪♫ \t") and not re.fullmatch(
            r"[\[(](?:music|applause|laughter|instrumental)[\])]", words, re.IGNORECASE
        ):
            rows.append((a, b, words, name))
    return rows


def intersect(a, b, s, e):
    return max(0, min(b, e) - max(a, s))


def assign(rows, segments, duration, draft=False, *, hints=(), word_speakers=None, review_reasons=None,
           speaker_count=None):
    if speaker_count is not None:
        segments, aliases = counted_cast.valid_turns(segments, duration)
        word_speakers = {i: aliases[who] for i, who in (word_speakers or {}).items()
                         if type(who) in (int, str) and who in aliases}
    return _assign_turns(rows, segments, duration, draft, hints=hints, word_speakers=word_speakers,
                         review_reasons=review_reasons, speaker_count=speaker_count)


def _assign_turns(rows, segments, duration, draft, *, hints, word_speakers, review_reasons, speaker_count,
                  voice_matches=None, voice_marks=None, provisional=None):
    if speaker_count is not None:
        pool, lines, inferred, sounding = counted_cast.assign(
            rows, segments, speaker_count, draft, hints, word_speakers or {}, review_reasons or {},
            voice_matches=voice_matches, voice_marks=voice_marks, provisional=provisional)
        add_overlaps(lines, inferred, sounding, duration, lambda slot: pool[slot]["id"], extend_tail=False)
        return counted_cast.used_tracks(pool, lines), sorted(lines, key=lambda c: (c["start"], c["end"]))
    # Cluster identities are anonymous. Match clusters to names only when
    # timed, already-labelled lines provide consistent evidence.
    votes = defaultdict(Counter)
    for a, b, _, name in rows:
        if name:
            for s, e, who in segments:
                votes[who][name] += intersect(a, b, s, e)
    names = {}
    for who, scores in votes.items():
        top, score = scores.most_common(1)[0]
        if score >= 0.5 and score >= 0.66 * sum(scores.values()):
            names[who] = top
    # Stereo projections have already been associated with a diarization
    # cluster through isolated turns. A second vote can swap those labels.
    stereo = (
        draft
        and rows
        and all(
            name and re.fullmatch(r"Voice [1-9]\d*", name) for _, _, _, name in rows
        )
    )
    if stereo:
        names = {who: f"Voice {who + 1}" for _, _, who in segments}
    sample_clusters, sample_lines, ambiguous_lines = {}, {}, set()
    if hints:
        sample_clusters, sample_lines, ambiguous_lines = speaker_hints.match_hints(
            rows, segments, hints, names if not draft else {}, draft=draft, stereo=stereo, voice_marks=voice_marks
        )
        names.update(sample_clusters)
        if voice_matches and not stereo:
            sample_lines.update(voice_matches)
            ambiguous_lines.difference_update(voice_matches)
    tracks = {}
    caption_names = {name.casefold() for _, _, _, name in rows if name and not draft}
    caption_names.update(name.casefold() for name in sample_lines.values())
    caption_names.update(name.casefold() for name in sample_clusters.values())

    def track(name, detected):
        key = (name.casefold(), detected)
        if key not in tracks:
            display = name
            if detected and key[0] in caption_names:
                display = f"{name} (detected)"
                suffix = 2
                while display.casefold() in caption_names:
                    display = f"{name} (detected {suffix})"
                    suffix += 1
            item = role(display)
            if detected:
                item["detectedName"] = item["name"]
            tracks[key] = item
        return tracks[key]["id"]

    def speaker(who):
        return names.get(who, f"Voice {who + 1}")

    cues = []
    inferred = set()
    unassigned_spans = []
    for i, (a, b, text, label) in enumerate(rows):
        scores = Counter()
        for s, e, who in segments:
            if overlap := intersect(a, b, s, e):
                scores[who] += overlap
        lead = (word_speakers or {}).get(i)
        if lead is None and scores:
            lead = scores.most_common(1)[0][0]
        name = label or (speaker(lead) if lead is not None else "Unassigned")
        detected = draft or (not label and lead not in names)
        reason = "No speaker could be identified here." if not label and lead is None else ""
        if provisional and i in provisional:
            name, detected = provisional[i], False
        elif i in sample_lines:
            name, detected = sample_lines[i], False
            reason = ""
        elif i in ambiguous_lines:
            name = label if stereo else "Unassigned"
            if not stereo:
                # Two concurrent unknown captions remain separate playable parts.
                for slot, spans in enumerate(unassigned_spans):
                    if not any(intersect(a, b, s, e) for s, e in spans):
                        break
                else:
                    slot = len(unassigned_spans)
                    unassigned_spans.append([])
                unassigned_spans[slot].append((a, b))
                if slot:
                    name = f"Unassigned {slot + 1}"
            detected = True
            reason = "The speaker samples disagree on this line."
        reason = (review_reasons or {}).get(i, reason)
        line = cue(a, b, text, track(name, detected), bool(reason))
        if reason:
            line["reviewReason"] = reason
        cues.append(line)
        if draft or not label:
            inferred.add(line["id"])
    def overlap_track(who):
        name = speaker(who)
        if names and who not in names:
            name = "Overlapping voice"
        detected = who not in sample_clusters and (draft or who not in names)
        return track(name, detected)

    add_overlaps(cues, inferred, segments, duration, overlap_track, extend_tail=not hints)
    used = {c["role"] for c in cues}
    tracks = {k: v for k, v in tracks.items() if v["id"] in used}
    if not tracks:
        track("Unassigned", True)
    return list(tracks.values()), sorted(cues, key=lambda c: (c["start"], c["end"]))


def add_overlaps(cues, inferred, segments, duration, overlap_track, *, extend_tail):
    # Re-evaluate at every subtitle AND voice boundary. Two consecutive ASR
    # lines only cover one voice during the portion where they alternate.
    boundaries = {0, duration}
    for s, e, _ in segments:
        boundaries.update((max(0, min(duration, s)), max(0, min(duration, e))))
    for c in cues:
        boundaries.update((c["start"], c["end"]))
    boundaries = sorted(boundaries)
    gaps = defaultdict(list)
    for a, b in zip(boundaries, boundaries[1:]):
        mid = (a + b) / 2
        sounding = sorted({w for s, e, w in segments if s <= mid < e})
        if len(sounding) < 2:
            continue
        lines = [c for c in cues if c["start"] <= mid < c["end"]]
        for c in lines:
            if c["id"] in inferred:
                c["review"] = True
                c.setdefault("reviewReason", "Another voice overlaps this line.")
        filled = {c["role"] for c in lines}
        for who in sounding:
            if len(filled) >= len(sounding):
                break
            lane = overlap_track(who)
            if lane in filled:
                continue
            filled.add(lane)
            ranges = gaps[lane]
            if ranges and a <= ranges[-1][1] + 0.025:
                ranges[-1][1] = b
            else:
                ranges.append([a, b])
    for lane, ranges in gaps.items():
        for a, b in ranges:
            if b - a < 0.20:
                continue
            # ASR may end a sustained final syllable just before the voice
            # detector does. Keep a short contiguous tail on the same cue.
            previous = next(
                (
                    c
                    for c in reversed(cues)
                    if c["role"] == lane
                    and c["id"] in inferred
                    and extend_tail
                    and -0.001 <= a - c["end"] <= 0.04
                    and b - c["end"] <= 0.45
                ),
                None,
            )
            if previous:
                previous["end"] = round(b, 3)
                previous["review"] = True
                previous.setdefault("reviewReason", "Another voice overlaps the end of this line.")
            else:
                marker = cue(round(a, 3), round(b, 3), "", lane, True)
                marker["reviewReason"] = "A second voice is audible here. Check its words."
                cues.append(marker)


def clip_request(options):
    source = str(options["source"]).strip()
    override = options.get("start")
    start = (
        float(override)
        if override not in (None, "")
        else link_start(source)
        if "://" in source
        else 0
    )
    length = float(options.get("length", 150))
    if (
        not math.isfinite(start)
        or start < 0
        or not math.isfinite(length)
        or not 0.1 <= length <= 150
    ):
        raise ValueError(
            "Use a nonnegative start and a length from 0.1 to 150 seconds."
        )
    language = str(options.get("language", "en") or "auto").lower()
    if language != "auto" and not re.fullmatch("[a-z]{2,3}", language):
        raise ValueError("Invalid language.")
    return source, start, length, language


def prepare_clip(options, directory, temp, report, metadata=None, *, source_mix=None):
    source, start, length, _ = clip_request(options)
    notes = []
    raw, mapping = [], {}
    video_id = youtube_id(source) if "://" in source else None
    if video_id:
        local = cached_source(video_id)
        if local is not None:
            notes.append(
                "Reused the local copy matching this YouTube video ID."
            )
    else:
        local = Path(source)
    if local is None:
        video, seek, title = fetch_source(
            video_id, start, length, temp, report, metadata=metadata
        )
    else:
        if not local.is_file():
            raise ValueError("Choose an existing local video.")
        video, seek, title = local, start, local.stem
        if video_id is None:
            raw, mapping = sidecars(local)
    report("Cutting the video and synchronising audio…")
    info = json.loads(
        run(
            "ffprobe",
            [
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=index,codec_type,codec_name,width,pix_fmt:stream_disposition=attached_pic",
                "-of",
                "json",
                video,
            ],
        )
    )
    streams = info["streams"]
    available = info["format"].get("duration")
    if available and available != "N/A":
        length = min(length, float(available) - seek)
        if length < 0.1:
            raise ValueError("Choose a start before the end of the clip.")
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not audio:
        raise ValueError("This clip has no audio to dub.")
    visual = next(
        (
            s
            for s in streams
            if s["codec_type"] == "video"
            and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    codecs = [
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-threads",
        "3",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
    ]
    # A short, compatible source already has the right frames. Remux
    # its existing encodes and reserve re-encoding for actual edits.
    if (
        visual
        and visual.get("codec_name") == "h264"
        and visual.get("pix_fmt") == "yuv420p"
        and visual.get("width", 9999) <= 1920
        and audio.get("codec_name") == "aac"
        and seek == 0
        and available not in (None, "N/A")
        and float(available) <= length + 0.001
    ):
        picture = ["-map", f"0:{visual['index']}"]
        codecs = ["-c", "copy"]
    elif visual:
        picture = [
            "-map",
            f"0:{visual['index']}",
            "-vf",
            "scale='min(1280,iw)':-2,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
        ]
    else:
        # Animate real audio samples when there is no source picture.
        picture = [
            "-filter_complex",
            "[0:a:0]showwaves=s=960x540:mode=cline:colors=0xa5b6dc:r=25,format=rgb24,"
            "lutrgb=r='min(255,val+12)':g='min(255,val+16)':b='min(255,val+25)',format=yuv420p,"
            "setpts=PTS-STARTPTS,fps=25,tpad=stop_mode=clone:stop_duration=0.5[v]",
            "-map",
            "[v]",
        ]
    # Keep the cropped source audio for voice comparisons before the gameplay
    # MP4 goes through another lossy encode. Both outputs use the same seek.
    voice_output = (
        ["-map", "0:a:0", "-t", f"{length:.3f}", "-ar", "16000", "-ac", "1", "-map_metadata", "-1", source_mix]
        if source_mix is not None else []
    )
    ffmpeg(
        [
            "-ss",
            f"{seek:.3f}",
            "-i",
            video,
            "-t",
            f"{length:.3f}",
            *picture,
            "-map",
            "0:a:0",
            "-sn",
            "-dn",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            *codecs,
            "-movflags",
            "+faststart",
            directory / "clip.mp4",
            *voice_output,
        ]
    )
    data = json.loads(
        run(
            "ffprobe",
            [
                "-v",
                "error",
                "-show_entries",
                "format=duration:stream=codec_type,duration",
                "-of",
                "json",
                directory / "clip.mp4",
            ],
        )
    )
    video_stream = next(
        (s for s in data["streams"] if s["codec_type"] == "video"), None
    )
    if not video_stream:
        raise ValueError(
            "No video frames in the selected section. Choose an earlier start."
        )
    duration = round(min(length, float(data["format"]["duration"])), 3)
    if duration < 0.1:
        raise ValueError(
            "Choose a section containing at least 0.1 seconds of video."
        )
    return dict(title=title, duration=duration, raw=raw, mapping=mapping,
                notes=notes)


def prepare(options, report, *, project_id=None, metadata=None, preview_dir=None):
    before = time.monotonic()
    mode = analysis.transcription_mode(options)
    allow_medium = mode == "accurate" and options.get("allowMediumDownload") is True
    source, start, length, language = clip_request(options)
    speaker_count = options.get("speakerCount")
    if speaker_count in (None, ""):
        speaker_count = None
    elif type(speaker_count) is not int or not 1 <= speaker_count <= 8:
        raise ValueError("Choose a speaker count from 1 to 8 or leave it on Auto.")
    hints = speaker_hints.validate_hints(options.get("speakerHints"), length)
    if speaker_count:
        counted_cast.check_names((hint["name"] for hint in hints), speaker_count)
    key = project_id or uid()
    directory = project_dir(key)
    directory.mkdir(parents=True)
    try:
        with tempfile.TemporaryDirectory(prefix="dubstudio-") as scratch:
            temp = Path(scratch)
            source_mix = (preview_dir or temp) / "source-16k.wav"
            if preview_dir is None:
                compare_voices = options.get("separate", True) and len({hint["name"] for hint in hints}) > 1
                media = prepare_clip(options, directory, temp, report, metadata,
                                     source_mix=source_mix if compare_voices else None)
            else:
                report("Using the clip from speaker marking…")
                media = json.loads((preview_dir / "media.json").read_bytes())
                shutil.copyfile(preview_dir / "clip.mp4", directory / "clip.mp4")
            title, duration = media["title"], media["duration"]
            notes, source_language = media["notes"], None
            video_id = youtube_id(source) if "://" in source else None
            request_captions = video_id is not None and options.get("useYoutubeCaptions") is True
            caption_source = "Timed captions"
            mapping = {}
            if video_id:
                # A cached MP4 or speaker preview may have stale local subtitles.
                rows = []
                if request_captions:
                    timed, caption_source, source_language = youtube_captions.fetch(
                        video_id, language, temp, report, window=(start, duration)
                    )
                    rows = captions.clipped(timed, start, duration)
            else:
                mapping = {int(idx): name for idx, name in media["mapping"].items()}
                rows = named_rows(media["raw"], mapping, start, duration)
            using_youtube_captions = request_captions and bool(rows)
            if using_youtube_captions:
                notes.append(f"Imported {len(rows)} timed lines from {caption_source}.")
            elif not rows:
                caption_source, source_language = "Local Whisper", None
                if request_captions:
                    fallback = "Using local transcription."
                    if mode == "accurate" and not allow_medium and not analysis.cached_transcription_model("medium"):
                        mode = "fast"
                        fallback = "Using Fast transcription because Whisper Medium is not installed."
                    message = f"No usable YouTube captions for this section. {fallback}"
                    notes.append(message)
                    report(message)
            if hints:
                hints = speaker_hints.validate_hints(hints, duration)
            guide = directory / "guide.wav"
            ffmpeg(
                [
                    "-i",
                    directory / "clip.mp4",
                    "-vn",
                    "-ar",
                    "44100",
                    "-ac",
                    "2",
                    "-af",
                    "apad",
                    "-t",
                    f"{duration:.3f}",
                    guide,
                ]
            )
            separated = False
            if options.get("separate", True):
                try:
                    report("Loading vocal separation…")
                    analysis.separate(guide, directory, report)
                    separated = True
                except Exception as exc:
                    (directory / "isolated-vocals.wav").unlink(missing_ok=True)
                    (directory / "backing.wav").unlink(missing_ok=True)
                    notes.append(
                        "Vocal separation failed. The guide contains the original mix. "
                        + str(exc)[:250]
                    )
            word_times = [] if mode == "accurate" or (speaker_count or 0) > 1 or hints else None
            mono = temp / "voices-16k.wav"
            # The game can use an authored cast sheet directly, including any
            # simultaneous lines. Studio-only preparation also finds review regions.
            mapped_for_game = (
                options.get("install") is True
                and (mapping or using_youtube_captions)
                and rows
                and all(row[3] for row in rows)
            )
            identify = options.get("identify", True) and not mapped_for_game
            if not rows or identify or (hints and any(not row[3] for row in rows)):
                ffmpeg(["-i", guide, "-ar", "16000", "-ac", "1", mono])
            segments = []
            if identify:
                try:
                    segments = analysis.recognize_speakers(mono, report, speaker_count=speaker_count)
                except Exception as exc:
                    notes.append("Speaker detection failed. " + str(exc)[:250])
            if speaker_count:
                segments, _ = counted_cast.valid_turns(segments, duration)
            if not rows and separated and len({who for _, _, who in segments}) == 2:
                try:
                    from .duet import try_duet

                    candidate, detected = try_duet(guide, segments, language, temp, report, mode=mode,
                                                   allow_medium_download=allow_medium)
                    rows = [
                        (max(0, a), min(duration, b), text, name)
                        for a, b, text, name in candidate
                        if min(duration, b) - max(0, a) >= 0.06 and text.strip()
                    ]
                    if rows:
                        source_language = detected
                        caption_source = "Local Whisper · stereo duet"
                except analysis.MediumDownloadRequired:
                    raise
                except Exception as exc:
                    notes.append(
                        "Stereo duet analysis was unavailable; used the full vocal mix. "
                        + str(exc)[:160]
                    )
            if not rows:
                try:
                    draft, detected = analysis.transcribe(
                        mono, language, report, mode=mode, return_language=True, word_times=word_times,
                        allow_medium_download=allow_medium
                    )
                    source_language = detected or source_language
                    rows = named_rows(draft, {}, 0, duration)
                    if not rows:
                        notes.append("No words were detected in this section.")
                except analysis.MediumDownloadRequired:
                    raise
                except Exception as exc:
                    if mode == "accurate":
                        raise RuntimeError(
                            "More accurate transcription could not run Whisper medium. "
                            "Check the model download or retry with Fast. " + str(exc)[:240]
                        ) from exc
                    caption_source = "Unavailable"
                    notes.append("Transcription failed. " + str(exc)[:250])
            word_speakers, review_reasons = {}, {}
            if not using_youtube_captions and (mode == "accurate" or (word_times and caption_source == "Local Whisper")):
                possible_handoffs = handoffs.candidates(rows, segments)
                windows = handoffs.decode_windows(possible_handoffs, duration)
                if windows and caption_source == "Timed captions":
                    try:
                        report("Aligning words around speaker changes…")
                        analysis.transcribe(mono, language, report, mode=mode,
                                            word_times=word_times, windows=windows, allow_medium_download=allow_medium)
                    except analysis.MediumDownloadRequired:
                        raise
                    except Exception as exc:
                        notes.append("Could not align some speaker changes with Whisper medium. "
                                     "The captions are available to review. " + str(exc)[:180])
                rows, word_speakers, review_reasons = handoffs.split_rows(
                    rows, possible_handoffs, word_times, segments
                )
            draft_speech = caption_source.startswith("Local Whisper")
            voice_matches, voice_marks, provisional = {}, None, {}
            if hints and caption_source != "Local Whisper · stereo duet":
                def original_mix():
                    if source_mix.is_file():
                        return source_mix
                    original = temp / "original-16k.wav"
                    ffmpeg(["-i", directory / "clip.mp4", "-vn", "-ar", "16000", "-ac", "1", original])
                    return original

                voice_matches, uncertain_voices, voice_marks = voice_references.match(
                    mono, rows, segments, hints, draft=draft_speech, report=report, notes=notes,
                    speaker_count=speaker_count, original_mix=original_mix if separated else None, provisional=provisional,
                )
                # Existing handoff/overlap warnings take precedence over a solo ranking.
                provisional = {i: name for i, name in provisional.items() if i not in review_reasons}
                review_reasons = {**uncertain_voices, **review_reasons}
            roles, cues = _assign_turns(
                rows,
                segments,
                duration,
                draft=draft_speech,
                hints=hints,
                word_speakers=word_speakers,
                review_reasons=review_reasons,
                speaker_count=speaker_count,
                voice_matches=voice_matches,
                voice_marks=voice_marks,
                provisional=provisional,
            )
            if identify or caption_source.startswith("Local Whisper"):
                from .line_timing import player_window

                for line in cues:
                    if line["text"].strip():
                        line["start"], line["end"] = player_window(line["start"], line["end"], 0, duration)
            report("Saving the timeline and waveforms…")
            peak_data = {
                "guide": analysis.waveform(guide),
                "backing": analysis.waveform(directory / "backing.wav")
                if separated
                else [],
            }
            project = dict(
                id=key,
                title=title,
                language=language
                if language != "auto"
                else (source_language or "en").split("-")[0],
                duration=duration,
                roles=roles,
                cues=cues,
                peaks=peak_data,
                guide=1,
                backing=1 if separated else 0,
                notes=notes,
                separated=separated,
                captionSource=caption_source,
                transcriptionMode=mode,
                sourceStart=start,
                prepSeconds=round(time.monotonic() - before, 2),
            )
            if hints:
                project["speakerHints"] = speaker_hints.bind_roles(hints, roles)
            if speaker_count:
                project["speakerCount"] = speaker_count
            save(project)
        return key
    except BaseException:
        # This UUID was created by this job; no existing project is touched.
        if directory.parent.resolve() == library().resolve():
            shutil.rmtree(directory, ignore_errors=True)
        raise
