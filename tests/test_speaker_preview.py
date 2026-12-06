from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from studio import speaker_preview


class PreviewOwnershipTests(unittest.TestCase):
    def test_only_matching_import_claims_the_ready_clip_and_releases_it(self):
        finish = threading.Event()
        prepared = threading.Event()

        @contextmanager
        def prepare(options, key, report, stop, *, preview_only):
            self.assertTrue(preview_only)
            with tempfile.TemporaryDirectory() as work:
                directory = Path(work)
                (directory / "media.json").write_text(json.dumps({"duration": 9.75}))
                (directory / "clip.mp4").touch()
                yield directory, [], None, None
            finish.set()

        opts = {"source": "speaker.mp4", "start": 4, "length": 10}
        with patch.object(speaker_preview, "prepared_import", prepare):
            key = speaker_preview.start(opts)["preview"]
            self.addCleanup(speaker_preview.discard, key)
            for _ in range(200):
                if speaker_preview.status(key)["status"] == "ready":
                    break
                prepared.wait(.01)
            self.assertEqual(speaker_preview.status(key)["duration"], 9.75)
            with self.assertRaisesRegex(ValueError, "source or crop changed"):
                speaker_preview.claim(key, {**opts, "start": 3})
            claimed = speaker_preview.claim(key, opts)
            self.addCleanup(claimed.stop.set)
            with self.assertRaisesRegex(ValueError, "unavailable"):
                speaker_preview.claim(key, opts)
            speaker_preview.discard(key)  # A late browser close after submission.
            self.assertTrue(speaker_preview.video(key).is_file())
            speaker_preview.unclaim(claimed)  # The import queue rejected the submission.
            speaker_preview.discard(key)
            self.assertTrue(finish.wait(3))
            claimed.thread.join(3)
            self.assertNotIn(key, speaker_preview.entries)
