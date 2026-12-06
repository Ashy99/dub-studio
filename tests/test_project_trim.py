import copy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
import soundfile as sf

from studio import project, trim


class ProjectTrimTests(unittest.TestCase):
    def setUp(self):
        self.sample = json.loads((project.ROOT / "demo/project.json").read_bytes())
        self.sample["sourceStart"] = 7.25
        self.sample["speakerHints"] = [
            {"name": "Mara", "start": 1, "end": 3.5, "box": [.1, .1, .2, .2]},
            {"name": "Kit", "start": 13, "end": 14, "box": [.4, .1, .2, .2]},
        ]
        self.sample["importReview"] = {"step": "lines", "install": True}
        self.sample["speakerCount"] = 2

    def test_boundaries_move_cues_takes_and_hints_without_changing_source(self):
        original = copy.deepcopy(self.sample)
        marker = self.sample["cues"][0]
        marker["takes"][0]["offset"] = .15
        original["cues"][0]["takes"][0]["offset"] = .15
        result = trim._trimmed_project(self.sample, 2, 8)
        self.assertEqual(self.sample, original)
        self.assertNotEqual(result["id"], original["id"])
        self.assertEqual(result["sourceStart"], 9.25)
        self.assertEqual(result["duration"], 6)
        self.assertEqual(result["speakerCount"], 2)
        self.assertEqual(result["roles"], original["roles"])
        self.assertNotIn("importReview", result)
        self.assertEqual(result["speakerHints"], [
            {"name": "Mara", "start": 0, "end": 1.5, "box": [.1, .1, .2, .2]}
        ])
        kept = result["cues"]
        self.assertEqual([c["id"] for c in kept], [c["id"] for c in original["cues"][:4]])
        self.assertEqual((kept[0]["start"], kept[0]["end"]), (0, 2.65))
        self.assertEqual(kept[0]["takes"][0]["offset"], 1.15)
        self.assertEqual(kept[0]["active"], marker["active"])
        self.assertTrue(kept[0]["review"])
        self.assertEqual(kept[1]["takes"], original["cues"][1]["takes"])
        self.assertEqual(kept[3]["end"], 6)
        self.assertEqual(kept[3]["text"], original["cues"][3]["text"])

    def test_trim_after_all_lines_is_a_valid_empty_studio_project(self):
        result = trim._trimmed_project(self.sample, 13.3, 14)
        self.assertEqual(result["cues"], [])
        self.assertEqual(result["roles"], self.sample["roles"])
        self.assertEqual(result["duration"], .7)

    def test_reject_invalid_bounds_and_no_change(self):
        for start, end in ((None, 5), (0, True), (0, 14), (0, 15), (1, 1.04),
                           (2, 1), (-1, 2), (float("nan"), 4)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                trim.trim_bounds(self.sample, start, end)

    def test_short_stem_is_padded_to_exact_selection(self):
        with TemporaryDirectory() as folder:
            src, dst = (Path(folder) / name for name in ("source.wav", "trim.wav"))
            sf.write(src, np.ones(2000, dtype="float32") * .25, 1000)
            trim._trim_wav(src, dst, 1.5, 2)
            samples, rate = sf.read(dst)
            self.assertEqual(rate, 1000)
            np.testing.assert_array_equal(samples, np.r_[np.full(500, .25), np.zeros(1500)])

    def test_failed_copy_publishes_nothing(self):
        with TemporaryDirectory() as folder, patch.dict(os.environ, {"DUBSTUDIO_LIBRARY": folder}):
            source = project.project_dir(self.sample["id"])
            source.mkdir()
            prior = json.dumps(self.sample).encode()
            (source / "project.json").write_bytes(prior)
            with patch.object(trim, "ffmpeg", side_effect=RuntimeError("decode failure")):
                with self.assertRaisesRegex(RuntimeError, "decode failure"):
                    trim.trim_project(self.sample, 3, 6, lambda message: None)
            self.assertEqual(list(Path(folder).iterdir()), [source])
            self.assertEqual((source / "project.json").read_bytes(), prior)


if __name__ == "__main__":
    unittest.main()
