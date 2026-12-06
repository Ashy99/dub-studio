import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

from studio.native import _bake_omitted, _original_between_lines


class NativeAudioTests(unittest.TestCase):
    def test_uncast_voice_moves_from_room_to_backing_except_during_a_playable_line(
        self,
    ):
        rate = 8000
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            guide, bed, room = (
                folder / name for name in ("guide.wav", "bed.wav", "room.wav")
            )
            sf.write(guide, np.full(rate, 0.15), rate)
            sf.write(bed, np.full(rate, 0.25), rate)
            _original_between_lines(guide, room, [{"start_ms": 450, "end_ms": 600}], 1)
            mixed, remaining = _bake_omitted(bed, room, [(250, 550)], folder)
            # Samples correspond to room only, intro only, overlapping voices,
            # a playable voice alone, then room again.
            at = [800, 2400, 4000, 4600, 6000]
            np.testing.assert_allclose(
                sf.read(mixed)[0][at], [0.25, 0.4, 0.25, 0.25, 0.25], atol=0.001
            )
            np.testing.assert_allclose(
                sf.read(remaining)[0][at], [0.15, 0, 0, 0, 0.15], atol=0.001
            )
