import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import prepare


class SourceDurationTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("studio.tooling.ensure"))
        self.enterContext(patch.dict(prepare._recent_metadata, {}, clear=True))
        self.enterContext(patch("studio.prepare.tool", return_value="ffmpeg"))
        self.url = "https://youtu.be/abcde123456?t=2m34s"

    def test_cached_link_uses_original_file_duration_and_link_offset(self):
        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder, "Local clip.mp4")
            clip.touch()
            with (
                patch("studio.prepare.cached_source", return_value=clip),
                patch(
                    "studio.prepare.run",
                    return_value=b'{"format":{"duration":"421.3"}}',
                ),
            ):
                self.assertEqual(
                    prepare.probe_source(self.url),
                    {
                        "title": "Local clip",
                        "duration": 421.3,
                        "start": 154,
                        "youtubeId": "abcde123456",
                    },
                )

    def test_remote_probe_hands_metadata_to_the_selected_download(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("studio.prepare.cached_source", return_value=None),
            patch("yt_dlp.YoutubeDL") as downloader,
        ):
            ydl = downloader.return_value.__enter__.return_value
            metadata = {"title": "Online clip", "duration": 420, "language": "en"}
            ydl.extract_info.return_value = metadata
            details = prepare.probe_source(self.url)
            self.assertEqual((details["duration"], details["start"]), (420, 154))
            ydl.process_ie_result.assert_not_called()
            Path(folder, "source.mp4").touch()
            _, seek, _, _, _ = prepare.fetch_source(
                "abcde123456", 154, 90, Path(folder), "en", lambda _: None
            )
            self.assertEqual(seek, 0)  # remote range starts at 154s in the original
            ydl.extract_info.assert_called_once()
            ydl.process_ie_result.assert_called_once_with(metadata, download=True)

    def test_unmeasurable_sources_do_not_silently_start(self):
        with (
            patch("studio.prepare.cached_source", return_value=None),
            patch("yt_dlp.YoutubeDL") as downloader,
        ):
            ydl = downloader.return_value.__enter__.return_value
            for metadata, message in [
                ({"duration": None}, "duration"),
                ({"is_live": True}, "finished video"),
            ]:
                with self.subTest(metadata=metadata):
                    ydl.extract_info.return_value = metadata
                    with self.assertRaisesRegex(ValueError, message):
                        prepare.probe_source(self.url)
            ydl.process_ie_result.assert_not_called()
