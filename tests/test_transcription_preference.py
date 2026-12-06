import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import server, speaker_preview
from studio.analysis import transcription_mode


class TranscriptionPreferenceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "studio"
        self.enterContext(patch.object(server, "APP", self.home))
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root / "clips")))
        self.enterContext(patch.object(server, "pending", {}))
        self.enterContext(patch.object(server, "import_requests", {}))
        self.enterContext(patch.object(server.executor, "submit"))

    def test_explicit_selection_persists_but_legacy_jobs_still_use_fast(self):
        self.assertEqual(server.inventory()["transcriptionMode"], "fast")
        for mode in ("accurate", "fast", "accurate"):
            options = {"source": "example.mp4", "transcriptionMode": mode}
            key = server.prepare_job(options)["job"]
            self.assertEqual(server.cancel_import(key)["options"], options)
            self.assertEqual(server.inventory()["transcriptionMode"], mode)
        old_client = server.prepare_job({"source": "old.mp4"})["job"]
        self.assertEqual(transcription_mode(server.import_requests[old_client].options), "fast")
        self.assertEqual(server.inventory()["transcriptionMode"], "accurate")
        self.assertEqual([p.name for p in self.home.iterdir()], ["transcription-mode.txt"])

    def test_invalid_or_unaccepted_option_does_not_replace_preference(self):
        server.prepare_job({"transcriptionMode": "accurate"})
        before = set(server.pending)
        with patch.object(speaker_preview, "claim") as claim:
            with self.assertRaisesRegex(ValueError, "Choose Fast"):
                server.prepare_job({"transcriptionMode": "slowest", "speakerPreview": "bad"})
            claim.assert_not_called()
        self.assertEqual(set(server.pending), before)
        with patch.object(server, "pending", {str(i): {"status": "queued"} for i in range(10)}):
            with self.assertRaisesRegex(ValueError, "ten jobs"):
                server.prepare_job({"transcriptionMode": "fast"})
        self.assertEqual(server.inventory()["transcriptionMode"], "accurate")
        (self.home / "transcription-mode.txt").write_bytes(b"\xff")
        self.assertEqual(server.inventory()["transcriptionMode"], "fast")
        (self.home / "transcription-mode.txt").write_text("wrong", encoding="ascii")
        self.assertEqual(server.inventory()["transcriptionMode"], "fast")

    def test_preview_claim_cancel_and_reimport_keep_requested_quality(self):
        options = {"source": "clip.mp4", "start": 3, "length": 5, "transcriptionMode": "accurate"}
        preview = speaker_preview.Preview("p", speaker_preview.clip_request(options), status="ready")
        with patch.dict(speaker_preview.entries, {"p": preview}, clear=True):
            key = server.prepare_job({**options, "speakerPreview": "p"})["job"]
            self.assertTrue(preview.claimed)
            edited = server.cancel_import(key)["options"]
            self.assertEqual(edited, options)
            second = server.prepare_job(edited)["job"]
            self.assertEqual(server.import_requests[second].options, options)

    def test_preferences_storage_failure_does_not_cancel_accepted_job(self):
        self.home.touch()
        with self.assertLogs(server.log, "WARNING"):
            key = server.prepare_job({"transcriptionMode": "accurate"})["job"]
        self.assertEqual(server.pending[key]["status"], "queued")
        self.assertEqual(server.import_requests[key].options["transcriptionMode"], "accurate")
        self.assertEqual(server.inventory()["transcriptionMode"], "fast")
