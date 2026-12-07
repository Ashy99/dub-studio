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
        with (
            patch.object(prepare, "sidecars", side_effect=AssertionError) as sidecars,
            patch.object(prepare.youtube_captions, "fetch", side_effect=AssertionError),
        ):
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
        with (
            patch.object(prepare.analysis, "transcribe", side_effect=AssertionError) as decode,
            patch.object(prepare.youtube_captions, "fetch", side_effect=AssertionError),
        ):
            key = prepare.prepare(
                {**self.options, "source": str(self.clip), "useYoutubeCaptions": True}, lambda _: None
            )
            p = load(key)
        decode.assert_not_called()
        self.assertEqual(p["captionSource"], "Timed captions")
        self.assertEqual([r["name"] for r in p["roles"]], ["Sidecar cast"])
        self.assertEqual([c["text"] for c in p["cues"]], ["Sidecar words."])

    def test_opt_in_crops_online_captions_and_keeps_overlapping_speakers(self):
        self.install_sidecar()
        timed = [(0, 1, "Outside.", None), (2, 5, "Bonjour.", "Ana"), (4, 9, "Salut.", "Tom")]
        for mode in ("fast", "accurate"):
            with (
                self.subTest(mode=mode),
                patch.object(prepare.youtube_captions, "fetch", return_value=(timed, "YouTube captions", "fr-CA")) as fetch,
                patch.object(prepare.analysis, "transcribe", side_effect=AssertionError) as whisper,
                patch.object(prepare.analysis, "cached_transcription_model", side_effect=AssertionError),
            ):
                key = prepare.prepare({**self.options, "useYoutubeCaptions": True, "start": 3, "length": 4,
                                       "transcriptionMode": mode}, lambda _: None)
                fetch.assert_called_once()
                self.assertEqual(fetch.call_args.args[:2], (self.video_id, "auto"))
                whisper.assert_not_called()
                p = load(key)
                self.assertEqual((p["captionSource"], p["language"]), ("YouTube captions", "fr"))
                roles = {r["id"]: r["name"] for r in p["roles"]}
                self.assertEqual([(c["start"], c["end"], c["text"], roles[c["role"]]) for c in p["cues"]],
                                 [(0, 2, "Bonjour.", "Ana"), (1, 4, "Salut.", "Tom")])

    def test_opt_in_preview_uses_online_captions_and_still_identifies_voices(self):
        preview = self.root / "preview"
        preview.mkdir()
        shutil.copyfile(self.source, preview / "clip.mp4")
        (preview / "media.json").write_text(json.dumps(dict(title="Scene", duration=14, raw=[(1, 2, "Stale")],
                                                            mapping={"0": "Wrong name"}, notes=[])))
        with (
            patch.object(prepare.youtube_captions, "fetch",
                         return_value=([(2, 4, "Caption words.", None)], "YouTube auto-captions", "en")),
            patch.object(prepare.analysis, "recognize_speakers", return_value=[(2, 4, 0)]) as detect,
            patch.object(prepare.analysis, "transcribe", side_effect=AssertionError) as whisper,
        ):
            key = prepare.prepare({**self.options, "identify": True, "useYoutubeCaptions": True},
                                  lambda _: None, preview_dir=preview)
        detect.assert_called_once()
        whisper.assert_not_called()
        p = load(key)
        self.assertEqual(p["captionSource"], "YouTube auto-captions")
        self.assertEqual([c["text"] for c in p["cues"]], ["Caption words."])
        self.assertEqual([r["name"] for r in p["roles"]], ["Voice 1"])

    def test_caption_fallback_respects_crop_and_medium_consent(self):
        self.install_sidecar()
        # An absent track and an existing track outside the crop both need a local draft.
        for result, cached, expected_mode in (
            (([], None, None), None, "fast"),
            (([(9, 12, "Later.", None)], "YouTube auto-captions", "fr"), self.root, "accurate"),
        ):
            with (
                self.subTest(expected_mode=expected_mode),
                patch.object(prepare.youtube_captions, "fetch", return_value=result),
                patch.object(prepare.analysis, "cached_transcription_model", return_value=cached),
                patch.object(prepare.analysis, "transcribe", return_value=([(1, 2, "Local words.")], "de")) as whisper,
            ):
                key = prepare.prepare({**self.options, "length": 3, "transcriptionMode": "accurate",
                                       "useYoutubeCaptions": True}, lambda _: None)
                whisper.assert_called_once()
                self.assertEqual(whisper.call_args.kwargs["mode"], expected_mode)
                self.assertFalse(whisper.call_args.kwargs["allow_medium_download"])
                p = load(key)
                self.assertEqual((p["captionSource"], p["language"]), ("Local Whisper", "de"))
                self.assertTrue(any("No usable YouTube captions" in n for n in p["notes"]))
                self.assertEqual([c["text"] for c in p["cues"]], ["Local words."])
