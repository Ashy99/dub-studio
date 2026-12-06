from copy import deepcopy
import unittest

from studio.project import apply_voice_cast, cue, role


class VoiceCastTests(unittest.TestCase):
    def setUp(self):
        self.cast = [role("Avery"), role("Voice 1"), role("Voice 2"), role("Voice 3")]
        for speaker in self.cast[1:]:
            speaker["detectedName"] = speaker["name"]
        self.named, self.first, self.second, self.third = [r["id"] for r in self.cast]
        self.cast[0]["gain"] = 0.7
        self.cast[1]["solo"] = True
        lines = [
            cue(0, 4, "Captioned line", self.named),
            cue(1, 3, "One", self.first),
            cue(2, 5, "Two", self.second),
            cue(6, 8, "Three", self.third),
            cue(7, 8, "", self.third, True),
        ]
        lines[2]["takes"] = [{"file": "take.wav", "offset": 0.15}]
        lines[2]["active"] = "take.wav"
        self.project = {"roles": self.cast, "cues": lines}

    def test_named_destination_and_new_shared_character_keep_cue_content(self):
        before = deepcopy(self.project)
        self.assertTrue(
            apply_voice_cast(
                self.project,
                {
                    self.third: {"role": self.named},
                    self.second: {"name": "kIt   West"},
                    self.first: {"name": "Kit West"},
                },
            )
        )
        self.assertEqual(self.project["roles"], [self.cast[0], self.cast[1]])
        self.assertEqual(self.project["roles"][0], before["roles"][0])
        self.assertEqual(self.project["roles"][1]["name"], "Kit West")
        self.assertTrue(self.project["roles"][1]["solo"])
        expected = before["cues"]
        expected[2]["role"] = self.first
        expected[3]["role"] = expected[4]["role"] = self.named
        self.assertEqual(self.project["cues"], expected)

    def test_equivalent_spelling_resolves_to_captioned_character(self):
        apply_voice_cast(self.project, {self.first: {"name": "  Ａｖｅｒｙ "}})
        self.assertEqual(self.project["cues"][1]["role"], self.named)
        self.assertEqual(self.project["roles"][0]["name"], "Avery")

    def test_invalid_or_stale_target_does_not_partially_rename(self):
        before = deepcopy(self.project)
        with self.assertRaisesRegex(ValueError, "current cast"):
            apply_voice_cast(
                self.project,
                {self.first: {"name": "Wren"}, self.second: {"role": self.first}},
            )
        self.assertEqual(self.project, before)
        with self.assertRaisesRegex(ValueError, "unidentified"):
            apply_voice_cast(self.project, {self.named: {"name": "Wren"}})
        with self.assertRaisesRegex(ValueError, "unassigned voice"):
            apply_voice_cast(self.project, {self.first: {"name": "Voice 2"}})
