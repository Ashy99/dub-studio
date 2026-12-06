from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import soundfile as sf

from studio import range_captions


class RangeCaptionsTests(unittest.TestCase):
    def test_only_marked_audio_is_transcribed_and_player_padding_stays_inside_range(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "guide.wav"
            with sf.SoundFile(source, "w", 16000, 1) as out:
                out.buffer_write(bytes(5 * 16000 * 2), dtype="int16")

            def decode(audio, language, report, **kwargs):
                self.assertEqual(sf.info(audio).frames, 2 * 16000)
                self.assertFalse(kwargs["allow_medium_download"])
                return [(-.05, .4, "Hello"), (.9, 1.3, "Again"), (1.8, 3, "Bye"), (2.4, 2.9, "Outside")]

            with patch.object(range_captions.analysis, "transcribe", side_effect=decode):
                lines = range_captions.transcribe_range(
                    dict(source=str(source), start=2, end=4, language="en"), folder, lambda _: None)
            self.assertEqual([(r["text"], r["start"], r["end"]) for r in lines],
                             [("Hello", 2, 2.9), ("Again", 2.4, 3.8), ("Bye", 3.3, 4)])
            self.assertEqual(len({r["id"] for r in lines}), 3)
