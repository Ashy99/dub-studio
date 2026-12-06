from pathlib import Path
import os
import shutil
import tempfile
import unittest
from unittest.mock import patch

from studio import prepare, speaker_hints
from studio.project import ROOT, load


def mark(name, start, end, box=None):
    return {
        "name": name,
        "start": start,
        "end": end,
        "box": box or [0.1, 0.15, 0.4, 0.6],
    }


def assignment(rows, segments, marks, *, draft=False):
    roles, cues = prepare.assign(rows, segments, 12, draft, hints=marks)
    names = {r["id"]: r for r in roles}
    return {c["text"]: (names[c["role"]], c) for c in cues if c["text"]}


class SpeakerHintTests(unittest.TestCase):
    def test_validates_crop_relative_times_names_and_source_normalized_boxes(self):
        samples = [mark("  Kit  ", 0, 0.1), mark("KIT", 1, 2)]
        result = speaker_hints.validate_hints(samples, 2)
        self.assertEqual([h["name"] for h in result], ["Kit", "Kit"])
        self.assertEqual(result[0]["box"], [0.1, 0.15, 0.4, 0.6])
        self.assertEqual(speaker_hints.validate_hints(None, 3), [])
        invalid = [
            mark(" ", 0, 1),
            mark("A" * 81, 0, 1),
            mark("A\nB", 0, 1),
            mark("Kit", True, 1),
            mark("Kit", 1, 1.05),
            mark("Kit", 1, 4),
            mark("Kit", -1, 1),
            mark("Kit", 1, float("nan")),
            mark("Kit", 0, 1, [0, 0, 1.01, 1]),
            mark("Kit", 0, 1, [0, 1, 0, 1]),
            mark("Kit", 0, 1, [0, 0, False, 1]),
            mark("Kit", 0, 1, [0, 1]),
        ]
        for sample in invalid:
            with self.subTest(sample=sample), self.assertRaises(ValueError):
                speaker_hints.validate_hints([sample], 3)
        with self.assertRaises(ValueError):
            speaker_hints.validate_hints(samples * 33, 2)

    def test_sample_names_local_and_repeated_solo_turns_even_for_whisper(self):
        rows = [(1, 3, "First", None), (4, 5, "Second", None), (6, 7, "Third", None)]
        lines = assignment(
            rows,
            [(1, 3, 0), (4, 5, 1), (6, 7, 0)],
            [mark("Mara", 1, 2), mark("Kit", 4, 5)],
            draft=True,
        )
        self.assertEqual(
            [r["name"] for r, _ in lines.values()], ["Mara", "Kit", "Mara"]
        )
        self.assertTrue(all("detectedName" not in r for r, _ in lines.values()))
        self.assertEqual(
            [(c["start"], c["end"]) for _, c in lines.values()],
            [(1, 3), (4, 5), (6, 7)],
        )

    def test_authored_caption_wins_and_different_names_for_one_voice_do_not_propagate(
        self,
    ):
        rows = [
            (0, 1, "One", None),
            (2, 3, "Two", None),
            (4, 5, "Three", None),
            (6, 7, "Named", "Lou"),
        ]
        segments = [(a, b, 1 if i == 3 else 0) for i, (a, b, _, _) in enumerate(rows)]
        lines = assignment(
            rows, segments, [mark("Mara", 0, 1), mark("Kit", 2, 3), mark("Mara", 6, 7)]
        )
        self.assertEqual(
            [r["name"] for r, _ in lines.values()], ["Mara", "Kit", "Voice 1", "Lou"]
        )

    def test_boxes_on_simultaneous_speakers_preserve_both_lines_without_guessing(self):
        rows = [(1, 3, "One", None), (1, 3, "Two", None), (5, 6, "Later", None)]
        turns = [(1, 3, 0), (1, 3, 1), (5, 6, 1)]
        marks = [mark("Kit", 1, 3), mark("Mara", 1, 3, [0.60, 0.2, 0.3, 0.6])]
        lines = assignment(rows, turns, marks)
        self.assertNotEqual(lines["One"][0]["id"], lines["Two"][0]["id"])
        self.assertTrue(
            all(r["name"] not in ("Kit", "Mara") for r, _ in lines.values())
        )
        for phrase in ("One", "Two"):
            role, cue = lines[phrase]
            self.assertTrue(cue["review"])
            self.assertEqual((cue["start"], cue["end"]), (1, 3))

    def test_stereo_simultaneous_projections_keep_independent_confirmed_clusters(self):
        rows = [
            (0, 1, "Solo A", "Voice 1"),
            (2, 3, "Solo B", "Voice 2"),
            (4, 6, "Overlap A", "Voice 1"),
            (4, 6, "Overlap B", "Voice 2"),
        ]
        turns = [(0, 1, 0), (2, 3, 1), (4, 6, 0), (4, 6, 1)]
        lines = assignment(
            rows, turns, [mark("Mara", 0, 1), mark("Kit", 2, 3)], draft=True
        )
        self.assertEqual(lines["Overlap A"][0]["name"], "Mara")
        self.assertEqual(lines["Overlap B"][0]["name"], "Kit")

    def test_concurrent_captions_do_not_train_a_name_on_a_missed_second_voice(self):
        rows = [(1, 2, "One", None), (1, 2, "Two", None), (4, 5, "Later", None)]
        lines = assignment(rows, [(1, 2, 0), (4, 5, 0)], [mark("Kit", 1, 2)])
        self.assertEqual(lines["Later"][0]["name"], "Voice 1")
        self.assertNotEqual(lines["One"][0]["id"], lines["Two"][0]["id"])

    def test_rolling_caption_display_windows_do_not_hide_clean_voice_anchors(self):
        rows = [(n, n + 2, str(n), None) for n in range(7)]
        # A clean utterance followed by silence while its caption stays visible.
        turns = [(n, n + (0.8 if n < 2 else 0.43), n % 2) for n in range(7)]
        lines = assignment(rows, turns, [mark("Mara", 0, 0.8), mark("Kit", 1, 1.8)])
        for n in range(7):
            role, cue = lines[str(n)]
            self.assertEqual(role["name"], "Kit" if n % 2 else "Mara")
            self.assertEqual((cue["start"], cue["end"]), (n, n + 2))

    def test_tiny_sample_names_only_its_line_and_mixed_caption_needs_review(self):
        rows = [(0, 1, "Brief", None), (2, 4, "Handoff", None), (5, 6, "Later", None)]
        segments = [(0, 1, 0), (2, 3, 0), (3, 4, 1), (5, 6, 0)]
        lines = assignment(rows, segments, [mark("Mara", 0, 0.2), mark("Kit", 2, 2.2)])
        self.assertEqual(lines["Brief"][0]["name"], "Mara")
        self.assertEqual(lines["Handoff"][0]["name"], "Unassigned")
        self.assertEqual(lines["Later"][0]["name"], "Voice 1")

    def test_direct_marks_without_diarization_survive_real_nonzero_crop_and_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            source = directory / "Scene.mp4"
            shutil.copyfile(ROOT / "demo" / "clip.mp4", source)
            source.with_suffix(".srt").write_text(
                "1\n00:00:04,000 --> 00:00:05,000\nHello.\n", encoding="utf8"
            )
            hint = mark("Mara", 1.0, 2.0)
            with patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(directory / "library")):
                key = prepare.prepare(
                    dict(
                        source=str(source),
                        start=3,
                        length=4,
                        separate=False,
                        identify=False,
                        speakerHints=[hint],
                    ),
                    lambda _: None,
                )
                project = load(key)
            saved_hint = {**hint, "role": project["roles"][0]["id"]}
            self.assertEqual(project["speakerHints"], [saved_hint])
            self.assertEqual(speaker_hints.validate_hints([saved_hint], 4), [saved_hint])
            self.assertEqual(project["sourceStart"], 3)
            self.assertEqual(
                [(c["start"], c["end"]) for c in project["cues"]], [(1, 2)]
            )
            self.assertEqual([r["name"] for r in project["roles"]], ["Mara"])
