import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import prepare
from studio.project import ROOT, load


class YoutubeTranscriptTests(unittest.TestCase):
    video_id = "xyzPQST1239"
    url = "https://youtu.be/" + video_id

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(self.root / "library"))
        )
        self.clip = self.root / f"Scene [{self.video_id}].mp4"
        self.options = {
            "source": self.url,
            "start": 0,
            "length": 14,
            "language": "auto",
            "separate": False,
            "identify": False,
        }
        self.source = ROOT / "demo" / "clip.mp4"

    def install_sidecar(self):
        shutil.copyfile(self.source, self.clip)
        self.clip.with_suffix(".srt").write_text(
            "1\n00:00:01,000 --> 00:00:02,000\nSidecar words.\n", encoding="utf8"
        )
        self.clip.with_name(self.clip.stem + " - Character Map.txt").write_text(
            "1. 00:00:01 – 00:00:02 Sidecar cast", encoding="utf8"
        )

    def check_link(self, *, metadata=None, preview_dir=None):
        for mode in ("fast", "accurate"):
            with (
                self.subTest(mode=mode),
                patch.object(
                    prepare.analysis,
                    "transcribe",
                    return_value=([(1, 2, "Audio transcript.")], "de"),
                ) as decode,
            ):
                key = prepare.prepare(
                    {**self.options, "transcriptionMode": mode},
                    lambda _: None,
                    metadata=metadata,
                    preview_dir=preview_dir,
                )
                p = load(key)
                decode.assert_called_once()
                self.assertEqual(decode.call_args.args[1], "auto")
                self.assertEqual(decode.call_args.kwargs["mode"], mode)
                self.assertEqual(p["language"], "de")
                self.assertEqual(p["captionSource"], "Local Whisper")
                self.assertEqual([c["text"] for c in p["cues"]], ["Audio transcript."])
                self.assertEqual([r["name"] for r in p["roles"]], ["Unassigned"])

    def test_fresh_link_gets_only_media_even_with_preselected_subtitles(self):
        tracks = {"en": [{"ext": "vtt", "url": "https://example.invalid/captions"}]}
        info = {
            "title": "Scene",
            "duration": 14,
            "language": "fr",
            "subtitles": tracks,
            "automatic_captions": tracks,
            "requested_subtitles": tracks,
        }
        with patch("yt_dlp.YoutubeDL") as downloader:
            session = downloader.return_value.__enter__.return_value
            session.extract_info.return_value = info

            def supply_video(metadata, *, download):
                self.assertTrue(download)
                self.assertTrue(
                    {
                        "requested_subtitles",
                        "automatic_captions",
                        "subtitles",
                    }.isdisjoint(metadata)
                )
                options = downloader.call_args.args[0]
                self.assertIs(options["writesubtitles"], False)
                self.assertIs(options["writeautomaticsub"], False)
                shutil.copyfile(self.source, options["outtmpl"] % {"ext": "mp4"})

            session.process_ie_result.side_effect = supply_video
            self.check_link()
            session.urlopen.assert_not_called()

    def test_cached_link_ignores_existing_subtitles_and_character_map(self):
        self.install_sidecar()
        with patch.object(prepare, "sidecars", side_effect=AssertionError) as sidecars:
            self.check_link()
            sidecars.assert_not_called()

    def test_old_speaker_preview_uses_audio_only_for_url(self):
        preview = self.root / "preview"
        preview.mkdir()
        shutil.copyfile(self.source, preview / "clip.mp4")
        old = {
            "title": "Scene",
            "duration": 14,
            "raw": [(1, 2, "Wrong words.")],
            "mapping": {"0": "Old role"},
            "language": "fr",
            "notes": [],
        }
        (preview / "media.json").write_text(json.dumps(old), encoding="utf8")
        self.check_link(preview_dir=preview)
        self.assertEqual(
            json.loads((preview / "media.json").read_text())["language"], "fr"
        )

    def test_browsing_the_same_file_directly_keeps_authored_sidecar_and_cast(self):
        self.install_sidecar()
        with patch.object(
            prepare.analysis, "transcribe", side_effect=AssertionError
        ) as decode:
            key = prepare.prepare(
                {**self.options, "source": str(self.clip)}, lambda _: None
            )
            p = load(key)
        decode.assert_not_called()
        self.assertEqual(p["captionSource"], "Timed captions")
        self.assertEqual([r["name"] for r in p["roles"]], ["Sidecar cast"])
        self.assertEqual([c["text"] for c in p["cues"]], ["Sidecar words."])
