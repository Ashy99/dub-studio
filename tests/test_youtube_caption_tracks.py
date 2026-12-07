import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from studio import youtube_captions as captions


class YouTubeCaptionTracks(unittest.TestCase):
    video_id = "abcdefghijk"

    def fetch(self, info, language="auto", responses=None, window=None):
        with TemporaryDirectory() as temp, patch("yt_dlp.YoutubeDL") as factory:
            client = factory.return_value.__enter__.return_value
            client.extract_info.return_value = info
            def open_caption(request):
                response = responses[request.url]
                if isinstance(response, Exception):
                    raise response
                return io.BytesIO(response)
            client.urlopen.side_effect = open_caption
            result = captions.fetch(self.video_id, language, temp, lambda _: None, window=window)
            client.extract_info.assert_called_once_with(
                "https://www.youtube.com/watch?v=" + self.video_id,
                download=False, process=False)
            self.assertTrue(factory.call_args.args[0]["skip_download"])
            self.assertEqual(list(Path(temp).iterdir()), [])
            return result

    def test_authored_over_asr_in_source_language_with_overlap_and_speakers(self):
        rows, source, lang = self.fetch({
            "subtitles": {"de": [{"ext": "vtt", "data": (
                "WEBVTT\n\n00:01:01.000 --> 00:01:04.000\n"
                "<v Alba>Alles klar.</v>\n<v Billie>Danke!</v>\n")}]},
            "automatic_captions": {"de-orig": [{"ext": "json3", "data": "{}"}]},
        })
        self.assertEqual((source, lang), ("YouTube captions", "de"))
        self.assertEqual(rows, [(61, 64, "Alles klar.", "Alba"), (61, 64, "Danke!", "Billie")])

    def test_auto_uses_native_language_and_skips_unrelated_and_translated_tracks(self):
        valid = {"events": [
            {"tStartMs": 12000, "dDurationMs": 5000, "wWinId": 1, "segs": [{"utf8": "Hola"}]},
            {"tStartMs": 12500, "dDurationMs": 150, "aAppend": 1, "wWinId": 1, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 13200, "dDurationMs": 2100, "wWinId": 1, "segs": [
                {"utf8": "Otra"}, {"utf8": " vez", "tOffsetMs": 560}]},
        ]}
        info = {
            "subtitles": {"en": [{"ext": "vtt", "url": "https://example.org/wrong-en"}]},
            "automatic_captions": {
                "en": [{"ext": "json3", "url": "https://example.org/cc?tlang=en"}],
                "es-orig": [{"ext": "json3", "url": "https://example.org/native?lang=es"}],
            },
        }
        self.assertEqual(self.fetch(info, responses={
            "https://example.org/native?lang=es": json.dumps(valid).encode()}),
            ([(12, 13.2, "Hola", None), (13.2, 15.3, "Otra vez", None)], "YouTube auto-captions", "es"))
        self.assertEqual(self.fetch(info, language="fr"), ([], None, None))

    def test_explicit_language_can_choose_an_authored_regional_variant(self):
        text = "1\n00:00:05,000 --> 00:00:07,000\nMorning.\n"
        self.assertEqual(self.fetch({
            "language": "de", "subtitles": {"en-GB": [{"ext": "srt", "data": text}]}
        }, "en"), ([(5, 7, "Morning.", None)], "YouTube captions", "en-gb"))

    def test_unavailable_authored_track_falls_back_to_native_asr(self):
        info = {
            "subtitles": {"en": [{"ext": "vtt", "url": "https://example.org/removed"}]},
            "automatic_captions": {"en": [{"ext": "json3", "data": json.dumps({"events": [
                {"tStartMs": 0, "dDurationMs": 1000, "segs": [{"utf8": "A sentence."}]}]})}]},
        }
        self.assertEqual(self.fetch(info, responses={"https://example.org/removed": OSError()}),
                         ([(0, 1, "A sentence.", None)], "YouTube auto-captions", "en"))

    def test_crop_uses_auto_captions_if_authored_cues_only_cover_the_intro(self):
        info = {
            "subtitles": {"en": [
                {"ext": "vtt", "data": "00:00:00.000 --> 00:00:03.000\nAn intro."},
                {"ext": "json3", "url": "https://example.org/same-intro"},
            ]},
            "automatic_captions": {"en": [{"ext": "json3", "data": json.dumps({"events": [
                {"tStartMs": 0, "dDurationMs": 5000, "segs": [{"utf8": "Intro."}]},
                {"tStartMs": 8000, "dDurationMs": 4000, "segs": [{"utf8": "First."}]},
                {"tStartMs": 13000, "dDurationMs": 1400, "segs": [{"utf8": "Second."}]}]})}]},
        }
        self.assertEqual(self.fetch(info, window=(10, 4)), ([
            (8, 12, "First.", None), (13, 14.4, "Second.", None)], "YouTube auto-captions", "en"))

    def test_empty_malformed_and_music_only_tracks_have_no_transcript(self):
        self.assertEqual(self.fetch({"subtitles": {"en": [
            {"ext": "json3", "data": "bad payload"},
            {"ext": "vtt", "data": "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n[Music]\n"}
        ]}}), ([], None, None))
        self.assertEqual(self.fetch({}), ([], None, None))

    def test_auto_vtt_rollup_drops_markup_and_hold_frames_but_keeps_repeated_speech(self):
        text = """WEBVTT

00:00:02.000 --> 00:00:03.190 align:start position:0%
[Music]
Turn<00:00:02.390><c> left</c>

00:00:03.190 --> 00:00:03.200
Turn left

00:00:03.200 --> 00:00:05.000
Turn left
Over<00:00:03.800><c> here</c>

00:00:07.000 --> 00:00:08.000
Over here
"""
        self.assertEqual(captions._parse(text, "vtt", True), [
            (2, 3.19, "Turn left", None), (3.2, 5, "Over here", None),
            (7, 8, "Over here", None),
        ])


if __name__ == "__main__":
    unittest.main()
