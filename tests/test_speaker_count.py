import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import analysis, prepare
from studio.project import ROOT, load


class SpeakerCountTests(unittest.TestCase):
    def assigned(self, rows, turns, count=2, **options):
        roles, lines = prepare.assign(rows, turns, 12, speaker_count=count, **options)
        self.assertLessEqual(len(roles), count)
        names = {r["id"]: r["name"] for r in roles}
        self.assertTrue(all(c["role"] in names for c in lines))
        return roles, {c["text"]: (names[c["role"]], c) for c in lines}

    def test_returning_voice_gap_and_sparse_worker_ids(self):
        rows = [
            (0, 1, "A", None),
            (2, 3, "B", None),
            (3.2, 3.4, "Gap", None),
            (7, 8, "A again", None),
            (10, 11, "Still A", None),
        ]
        roles, lines = self.assigned(rows, [(0, 1, 38), (2, 3, 91), (7, 8, 38), (10, 11, 38)])
        self.assertEqual([r["name"] for r in roles], ["Voice 1", "Voice 2"])
        self.assertEqual(
            [lines[text][0] for _, _, text, _ in rows],
            ["Voice 1", "Voice 2", "Voice 2", "Voice 1", "Voice 1"],
        )
        self.assertTrue(lines["Gap"][1]["review"])
        self.assertFalse(lines["A again"][1]["review"])
        self.assertEqual(
            [(lines[t][1]["start"], lines[t][1]["end"]) for _, _, t, _ in rows],
            [(a, b) for a, b, _, _ in rows],
        )

    def test_unknown_and_oversplit_clusters_stay_on_cast_and_keep_their_evidence(self):
        rows = [
            (0, 2, "One", None),
            (3, 5, "Two", None),
            (5.1, 5.4, "Extra", None),
            (6, 6.3, "Extra again", None),
            (8, 10, "One again", None),
        ]
        turns = [
            (0, 2, "alpha"),
            (3, 5, "beta"),
            (5.1, 5.4, "fragment"),
            (6, 6.3, "fragment"),
            (8, 10, "alpha"),
            (0, 2, "alpha"),
            [2, 3, -1],
            [1, 2, {}],
            [3, float("nan"), 3],
            [None],
            None,
        ]
        roles, lines = self.assigned(rows, turns)
        self.assertEqual(len(roles), 2)
        self.assertNotEqual(lines["One"][0], lines["Two"][0])
        self.assertEqual(lines["One"][0], lines["One again"][0])
        self.assertEqual(lines["Extra"][0], lines["Extra again"][0])
        self.assertTrue(all(lines[k][1]["review"] for k in ("Extra", "Extra again")))

    def test_overlap_uses_spare_lane_and_never_extends_existing_lines(self):
        rows = [(0, 1, "Solo", None), (1, 2, "Lead", None), (1, 2, "Other", None)]
        roles, lines = self.assigned(rows, [(0, 2.25, 19), (1, 2.25, 20)])
        self.assertEqual(len(roles), 2)
        self.assertNotEqual(lines["Lead"][0], lines["Other"][0])
        self.assertTrue(lines["Lead"][1]["review"] and lines["Other"][1]["review"])
        self.assertEqual(lines["Other"][1]["end"], 2)
        self.assertEqual(lines["Lead"][1]["end"], 2)
        self.assertIn("", lines)
        roles, lines = self.assigned(rows, [(0, 2, 19)])
        self.assertNotEqual(lines["Lead"][0], lines["Other"][0])
        self.assertTrue(lines["Lead"][1]["review"])

    def test_failed_or_partial_model_does_not_invent_extra_people(self):
        rows = [(2, 3, "Talk", None), (4, 5, "More", None)]
        roles, lines = self.assigned(rows, None, count=7)
        self.assertEqual([r["name"] for r in roles], ["Voice 1"])
        self.assertTrue(all(c["review"] for _, c in lines.values()))
        roles, lines = self.assigned(rows, [(0, 1, 1), (2, 3, 2), (4, 5, 2)], count=4)
        self.assertEqual([r["name"] for r in roles], ["Voice 1"])
        self.assertFalse(any(c["review"] for _, c in lines.values()))

    def test_authored_cast_and_direct_marks_survive_detector_conflict(self):
        rows = [
            (0, 1, "First", "Ash"),
            (2, 3, "Second", None),
            (3.1, 4, "Uncertain", None),
            (6, 7, "Return", "Ash"),
        ]
        hints = [{"name": "Jo", "start": 2, "end": 3, "box": [0, 0, 1, 1]}]
        roles, lines = self.assigned(rows, [(0, 7, 81)], hints=hints)
        self.assertEqual([r["name"] for r in roles], ["Ash", "Jo"])
        self.assertEqual(
            [lines[k][0] for k in ("First", "Second", "Uncertain", "Return")],
            ["Ash", "Jo", "Jo", "Ash"],
        )
        self.assertTrue(lines["Uncertain"][1]["review"])
        self.assertFalse(lines["First"][1]["review"])
        self.assertFalse(any("detectedName" in r for r in roles))
        with self.assertRaisesRegex(ValueError, "name 2 different voices.*Increase"):
            self.assigned(rows, [], count=1, hints=hints)

    def test_stereo_labels_keep_row_identity_through_simultaneous_lines(self):
        rows = [
            (0, 1, "Left", "Voice 8"),
            (1, 2, "Right", "Voice 11"),
            (3, 4, "Right again", "Voice 11"),
            (3, 4, "Left again", "Voice 8"),
        ]
        roles, lines = self.assigned(
            rows,
            [(0, 1, 7), (1, 2, 10), (3, 4, 7), (3, 4, 10)],
            hints=[{"name": "Voice 1", "start": 0, "end": 1}],
            draft=True,
        )
        self.assertEqual([r["name"] for r in roles], ["Voice 1", "Voice 2"])
        self.assertEqual(lines["Left"][0], lines["Left again"][0])
        self.assertEqual(lines["Right"][0], lines["Right again"][0])
        self.assertNotEqual(lines["Left"][0], lines["Right"][0])
        self.assertNotIn("detectedName", roles[0])
        # The isolated decoder labels are themselves observations even if
        # the accompanying mono turn list lost the shorter channel entirely.
        roles, lines = self.assigned(rows, [], draft=True)
        self.assertEqual(len(roles), 2)
        self.assertNotEqual(lines["Left"][0], lines["Right"][0])
        self.assertEqual(lines["Right"][0], lines["Right again"][0])

    def test_recurrent_anchor_keeps_its_lane_when_a_weaker_overlapping_row_competes(self):
        rows = [
            (0, 1, "A", "Ash"),
            (2, 3, "B", "Jo"),
            (5, 6, "Known", "Jo"),
            (8, 9.2, "Mixed", None),
            (8.7, 10.1, "Return", None),
        ]
        turns = [(0, 1, 7), (2, 3, 7), (5, 6, 99), (8, 8.9, 7), (8.9, 10.1, 99)]
        _, lines = self.assigned(rows, turns)
        self.assertEqual(lines["Return"][0], "Jo")
        self.assertEqual(lines["Mixed"][0], "Ash")
        self.assertTrue(lines["Mixed"][1]["review"])

    def test_short_reference_binds_returning_cluster_before_an_earlier_guess_uses_its_name(self):
        rows = [(1, 2, "First", None), (3, 4, "Marked", None), (6, 7, "Returning", None)]
        hints = [{"name": "A", "start": 3.1, "end": 3.3}, {"name": "B", "start": 10, "end": 10.2}]
        _, lines = self.assigned(rows, [(1, 2, 60), (3, 4, 84), (6, 7, 84)], hints=hints)
        self.assertEqual([lines[text][0] for _, _, text, _ in rows], ["B", "A", "A"])
        self.assertTrue(lines["Returning"][1]["review"])

    def test_short_standalone_asr_replies_are_reviewed_except_with_independent_identity(self):
        rows = [
            (0, 1.1, "Wait for me", None),
            (2, 2.36, "Uh-huh.", None),
            (3, 3.45, "Seriously?", None),
            (4, 4.3, "My turn", None),
            (5, 5.2, "Yep", None),
        ]
        turns = [(a, b, 2 if i in (1, 3) else 1) for i, (a, b, _, _) in enumerate(rows)]
        _, lines = self.assigned(
            rows,
            turns,
            draft=True,
            word_speakers={3: 2},
            hints=[
                {"name": "Mara", "start": 0, "end": 1},
                {"name": "Mara", "start": 5, "end": 5.15},
            ],
        )
        self.assertTrue(lines["Uh-huh."][1]["review"])
        self.assertIn("very short", lines["Seriously?"][1]["reviewReason"])
        self.assertEqual((lines["Uh-huh."][1]["start"], lines["Uh-huh."][1]["end"]), (2, 2.36))
        self.assertFalse(lines["My turn"][1]["review"])
        self.assertFalse(lines["Yep"][1]["review"])
        _, lines = self.assigned(rows, [(0, 6, 1)], draft=True)
        self.assertFalse(any(c["review"] for _, c in lines.values()))

    def test_fast_and_accurate_save_counted_word_handoffs_with_sparse_ids(self):
        def transcribe(audio, language, report, *, word_times, **_):
            word_times.extend([(0.2, 0.8, " Hello"), (1.2, 1.8, " There"), (2.2, 2.8, " Again")])
            return [(0, 3, "Hello There Again")], "en"

        for mode in ("fast", "accurate"):
            with (
                self.subTest(mode=mode),
                tempfile.TemporaryDirectory() as tmp,
                patch.dict(os.environ, DUBSTUDIO_LIBRARY=tmp),
                patch.object(
                    analysis, "recognize_speakers", return_value=[(0, 1, 1), (1, 2, 2), (2, 3, 1)]
                ),
                patch.object(analysis, "transcribe", side_effect=transcribe) as decode,
            ):
                key = prepare.prepare(
                    {
                        "source": str(ROOT / "demo" / "clip.mp4"),
                        "length": 3,
                        "separate": False,
                        "speakerCount": 2,
                        "transcriptionMode": mode,
                    },
                    lambda _: None,
                )
                saved = load(key)
                decode.assert_called_once()
                self.assertEqual(saved["speakerCount"], 2)
                self.assertEqual([r["name"] for r in saved["roles"]], ["Voice 1", "Voice 2"])
                self.assertEqual([c["text"] for c in saved["cues"]], ["Hello", "There", "Again"])
                self.assertEqual(
                    [c["role"] for c in saved["cues"]], [saved["roles"][i]["id"] for i in (0, 1, 0)]
                )
                self.assertEqual(
                    [(c["start"], c["end"]) for c in saved["cues"]],
                    [(0.2, 0.8), (1.2, 1.8), (2.2, 2.8)],
                )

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
            turns = analysis.recognize_speakers("clip.wav", lambda _: None, speaker_count=2)
        self.assertEqual(turns, [(1, 2, 0), (1.5, 3, 1)])

    def test_invalid_cast_size_rejected_before_preparation(self):
        for value in [True, 0, -1, 9, 2.5, "two"]:
            with (
                self.subTest(count=value),
                self.assertRaisesRegex(ValueError, "speaker count"),
            ):
                prepare.prepare({"source": "example.mp4", "speakerCount": value}, lambda _: None)
