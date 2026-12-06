import unittest

from studio.native import _game_lines


class NativeLineTests(unittest.TestCase):
    def test_long_words_and_emoji_fit_preserve_cast_and_share_time(self):
        text = " ".join(["voice"] * 45 + ["🔊" * 28] + ["second"] * 5)
        lines = list(_game_lines(text, 1000, 3000, "c2"))
        self.assertEqual(" ".join(line["text"] for line in lines), text)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["start_ms"], 1000)
        self.assertEqual(lines[0]["end_ms"], lines[1]["start_ms"])
        self.assertEqual(lines[1]["end_ms"], 3000)
        for line in lines:
            self.assertEqual(line["character"], "c2")
            self.assertLessEqual(len(line["text"].encode("utf-16-le")), 600)
        first = len(lines[0]["text"].encode("utf-16-le"))
        both = sum(len(line["text"].encode("utf-16-le")) for line in lines)
        self.assertEqual(lines[0]["end_ms"], 1000 + round(2000 * first / both))

    def test_oversized_token_splits_without_losing_unicode_or_time(self):
        text = "a" + "🦋" * 305
        lines = list(_game_lines(text, 22, 25, "c1"))
        self.assertEqual("".join(line["text"] for line in lines), text)
        self.assertEqual([line["end_ms"] for line in lines], [23, 24, 25])
        self.assertTrue(
            all(len(line["text"].encode("utf-16-le")) <= 600 for line in lines)
        )
        with self.assertRaises(ValueError):
            list(_game_lines(text, 22, 24, "c1"))

    def test_intentionally_blank_performance_cue_keeps_its_slot(self):
        self.assertEqual(
            list(_game_lines("", 0, 400, "c2")),
            [{"start_ms": 0, "end_ms": 400, "character": "c2", "text": ""}],
        )
