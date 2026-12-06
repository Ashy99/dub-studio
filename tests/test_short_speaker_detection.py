import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from studio.analysis import _detected_turns, _same_solo_voice


def native_result(*turns):
    segments = [SimpleNamespace(start=a, end=b, speaker=who) for a, b, who in turns]
    return SimpleNamespace(sort_by_start_time=lambda: segments)


class ShortSpeakerDetectionTests(unittest.TestCase):
    def test_single_requested_voice_preserves_gaps_and_joins_concurrent_activity(self):
        native = Mock()
        native.process.return_value = native_result((0, 1, 1), (0.5, 2, 2), (3, 4, 1))
        turns = _detected_turns(native, np.zeros(50), 10, 1)
        self.assertEqual(turns, [(0, 2, 0), (3, 4, 0)])
        native.process.assert_called_once()

    def test_two_native_ids_can_be_numbered_one_and_two_in_short_clips(self):
        native = Mock()
        native.process.return_value = native_result((0, 1, 2), (1.5, 2.5, 1), (3, 4, 2))
        self.assertEqual(_detected_turns(native, np.zeros(50), 10, 2),
                         [(0, 1, 1), (1.5, 2.5, 0), (3, 4, 1)])
        native.process.assert_called_once()

    def test_extra_local_speaker_retries_native_clustering_on_padded_input(self):
        native = Mock()
        native.process.side_effect = [
            native_result((0, 1, 0), (1.5, 2.5, 1), (3, 4, 2)),
            native_result((0, 1, 0), (1.5, 2.5, 1), (3, 5.5, 0), (6, 7, 1)),
        ]
        audio = np.ones(50)
        self.assertEqual(_detected_turns(native, audio, 10, 2),
                         [(0, 1, 0), (1.5, 2.5, 1), (3, 5, 0)])
        padded = native.process.call_args_list[1].args[0]
        np.testing.assert_array_equal(padded[:len(audio)], audio)
        self.assertGreater(len(padded), 10 * 10)
        self.assertFalse(np.any(padded[len(audio):]))

    def test_auto_keeps_original_cluster_ids(self):
        native = Mock()
        native.process.return_value = native_result((0, 1, 2), (2, 4, 1))
        self.assertEqual(_detected_turns(native, np.zeros(50), 10, None),
                         [(0, 1, 2), (2, 4, 1)])
        native.process.assert_called_once()


class SoloVoiceEvidenceTests(unittest.TestCase):
    turns = [(0, 1.2, 0), (2, 3.2, 0), (4, 5.2, 1), (6, 7.2, 1)]

    def check_embeddings(self, vectors):
        with patch("sherpa_onnx.SpeakerEmbeddingExtractor") as make_extractor:
            extractor = make_extractor.return_value
            extractor.is_ready.return_value = True
            extractor.compute.side_effect = vectors
            return _same_solo_voice(self.turns, np.zeros(100), 10, None)

    def test_independent_examples_agree_on_one_speaker(self):
        self.assertTrue(self.check_embeddings([(1, .1), (1, -.2), (1, .3), (1, -.1)]))

    def test_consistent_but_similar_different_voice_stays_separate(self):
        self.assertFalse(self.check_embeddings([(1, 0), (1, 0), (.75, .66), (.75, .66)]))

    def test_one_bad_turn_can_never_be_merged_on_group_average(self):
        self.assertFalse(self.check_embeddings([(1, .1), (1, -.2), (1, .1), (0, 1)]))
        self.assertFalse(self.check_embeddings([(1, .1), (1, -.2), (1, .1), (0, 0)]))

    def test_overlap_short_reply_or_one_example_each_skips_extra_inference(self):
        cases = [
            self.turns[:3],
            [*self.turns[:3], (5.15, 7.2, 1)],
            [*self.turns[:3], (6, 6.35, 1)],
            [*self.turns[:3], (6, 7.2, 0)],
        ]
        for turns in cases:
            with patch("sherpa_onnx.SpeakerEmbeddingExtractor") as make_extractor:
                self.assertFalse(_same_solo_voice(turns, np.zeros(100), 10, None))
                make_extractor.assert_not_called()
