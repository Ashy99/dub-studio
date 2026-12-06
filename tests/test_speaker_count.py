import json
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import analysis, prepare


class SpeakerCountTests(unittest.TestCase):
    def test_explicit_cast_size_reaches_isolated_worker(self):
        def run(args, **kwargs):
            self.assertEqual(args[-1], "2")
            out = Path(args[-2])
            out.write_text(json.dumps({"turns": [[1, 2, 0], [1.5, 3, 1]]}))
            return subprocess.CompletedProcess(args, 0)

        with (
            patch.object(analysis, "model", return_value="local-model"),
            patch.object(analysis.subprocess, "run", side_effect=run),
        ):
            turns = analysis.recognize_speakers(
                "clip.wav", lambda _: None, speaker_count=2
            )
        self.assertEqual(turns, [(1, 2, 0), (1.5, 3, 1)])

    def test_invalid_cast_size_rejected_before_preparation(self):
        for value in [True, 0, -1, 9, 2.5, "two"]:
            with (
                self.subTest(count=value),
                self.assertRaisesRegex(ValueError, "speaker count"),
            ):
                prepare.prepare(
                    {"source": "example.mp4", "speakerCount": value}, lambda _: None
                )
