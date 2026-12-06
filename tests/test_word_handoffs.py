import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import soundfile as sf

from studio import handoffs, prepare
from studio.project import ROOT, load


class WordHandoffTests(unittest.TestCase):
    turns = ((0, 2, 0), (2, 4, 1))
    words = (
        (0.4, 1.3, " Still"),
        (1.3, 1.9, " there"),
        (2.35, 2.7, " oh"),
        (2.7, 3.65, " yes"),
    )
    row = (0, 4, "Still there? Oh, YES!", None)

    def test_text_and_audio_times_survive_a_switch_inside_a_caption(self):
        targets = handoffs.candidates([self.row], self.turns)
        rows, speakers, reasons = handoffs.split_rows(
            [self.row], targets, self.words, self.turns
        )
        self.assertEqual(
            rows,
            [
                (0.4, 1.9, "Still there?", None),
                (2.35, 3.65, "Oh, YES!", None),
            ],
        )
        self.assertEqual(speakers, {0: 0, 1: 1})
        self.assertFalse(reasons)

    def test_unsure_boundary_keeps_every_word_in_one_reviewable_line(self):
        for words in (
            self.words[:1],
            [(0.4, 1.0, "still"), (1.8, 2.2, "there"), *self.words[2:]],
        ):
            with self.subTest(words=words):
                targets = handoffs.candidates([self.row], self.turns)
                rows, speakers, reasons = handoffs.split_rows(
                    [self.row], targets, words, self.turns
                )
                self.assertEqual(rows, [self.row])
                self.assertFalse(speakers)
                self.assertIn(0, reasons)
                _, cues = prepare.assign(rows, self.turns, 4, review_reasons=reasons)
                self.assertTrue(cues[0]["review"])
                self.assertIn("speaker changes", cues[0]["reviewReason"])

    def test_no_decoding_for_single_speaker_named_or_concurrent_captions(self):
        self.assertFalse(handoffs.candidates([self.row], [(0, 4, 0)]))
        self.assertFalse(handoffs.candidates([(*self.row[:3], "Kit")], self.turns))
        same_time = [self.row, (0, 4, "Something else", None)]
        targets = handoffs.candidates(same_time, self.turns)
        self.assertEqual(handoffs.decode_windows(targets, 4), [])
        rows, _, reasons = handoffs.split_rows(
            same_time, targets, self.words, self.turns
        )
        self.assertEqual(rows, same_time)
        self.assertEqual(set(reasons), {0, 1})
        self.assertFalse(handoffs.candidates([self.row], [(0, 4, 0), (0, 4, 1)]))

    def test_unchanged_caption_word_inside_a_solo_turn_is_safe(self):
        row = (0, 4, "Will Jesse ever listen? Of course.", None)
        heard = ["will", "jessie", "ever", "listen", "of", "course"]
        words = [(i / 2, (i + 1) / 2, w) for i, w in enumerate(heard)]
        parts, speakers, _ = handoffs.split_rows([row], {0: (0, 4)}, words, self.turns)
        self.assertEqual(
            [p[2] for p in parts], ["Will Jesse ever listen?", "Of course."]
        )
        self.assertEqual(speakers, {0: 0, 1: 1})

    def test_import_captions_and_uncaptioned_asr_with_real_cropped_media(self):
        # Real file import, crop, subtitle reader, assignment and save. Substitute
        # repeatable model observations so this test also runs without weights.
        for captioned in (True, False):
            with (
                self.subTest(captioned=captioned),
                tempfile.TemporaryDirectory() as tmp,
            ):
                root = Path(tmp)
                source = root / "Exchange.mp4"
                shutil.copyfile(ROOT / "demo" / "clip.mp4", source)
                if captioned:
                    source.with_suffix(".srt").write_text(
                        "1\n00:00:03,000 --> 00:00:07,000\n" + self.row[2] + "\n",
                        encoding="utf8",
                    )

                def decode(
                    audio,
                    language,
                    report,
                    *,
                    word_times,
                    captioned=captioned,
                    **options,
                ):
                    self.assertTrue(audio.is_file())
                    self.assertEqual(options["mode"], "accurate")
                    word_times.extend(self.words)
                    if captioned:
                        self.assertEqual(options["windows"], [(0, 4)])
                    return ([(0, 4, self.row[2])], "en")

                hints = [
                    {"name": "Mara", "start": 0.5, "end": 1.3, "box": [0, 0, 1, 1]},
                    {"name": "Kit", "start": 2.5, "end": 3.4, "box": [0, 0, 1, 1]},
                ]
                with (
                    patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root / "library")),
                    patch.object(
                        prepare.analysis, "recognize_speakers", return_value=self.turns
                    ),
                    patch.object(
                        prepare.analysis, "transcribe", side_effect=decode
                    ) as decoder,
                ):
                    key = prepare.prepare(
                        {
                            "source": str(source),
                            "start": 3,
                            "length": 4,
                            "separate": False,
                            "speakerHints": hints,
                            "transcriptionMode": "accurate",
                        },
                        lambda _: None,
                    )
                    project = load(key)
                self.assertEqual(decoder.call_count, 1)
                self.assertEqual(project["transcriptionMode"], "accurate")
                roles = {r["id"]: r["name"] for r in project["roles"]}
                self.assertEqual(
                    [
                        (roles[c["role"]], c["text"], c["start"], c["end"], c["review"])
                        for c in project["cues"]
                    ],
                    [
                        ("Mara", "Still there?", 0.4, 1.9, False),
                        ("Kit", "Oh, YES!", 2.35, 3.65, False),
                    ],
                )

    def test_fast_default_skips_alignment_and_preserves_whole_caption(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "Exchange.mp4"
            shutil.copyfile(ROOT / "demo" / "clip.mp4", source)
            source.with_suffix(".srt").write_text(
                "1\n00:00:00,000 --> 00:00:04,000\n" + self.row[2] + "\n",
                encoding="utf8",
            )
            with (
                patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root / "library")),
                patch.object(
                    prepare.analysis, "recognize_speakers", return_value=self.turns
                ),
                patch.object(
                    prepare.analysis, "transcribe", side_effect=AssertionError
                ) as decoder,
            ):
                k = prepare.prepare(
                    {"source": str(source), "length": 4, "separate": False},
                    lambda _: None,
                )
                p = load(k)
                self.assertEqual(p["transcriptionMode"], "fast")
                self.assertEqual(
                    [(c["text"], c["review"]) for c in p["cues"]],
                    [(self.row[2], False)],
                )
                decoder.assert_not_called()

    def test_invalid_mode_is_rejected_before_media_access(self):
        for mode in ("", None, 1, [], "quick"):
            with (
                self.subTest(mode=mode),
                self.assertRaisesRegex(ValueError, "Choose Fast"),
            ):
                prepare.prepare({"transcriptionMode": mode}, lambda _: None)

    def test_accurate_model_failure_keeps_captions_and_reports_missing_audio_transcript(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "Exchange.mp4"
            shutil.copyfile(ROOT / "demo" / "clip.mp4", source)
            options = {
                "source": str(source),
                "length": 4,
                "separate": False,
                "transcriptionMode": "accurate",
            }
            with (
                patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root / "library")),
                patch.object(
                    prepare.analysis, "recognize_speakers", return_value=self.turns
                ),
                patch.object(
                    prepare.analysis, "transcribe", side_effect=RuntimeError("offline")
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "retry with Fast"):
                    prepare.prepare(options, lambda _: None)
                source.with_suffix(".srt").write_text(
                    "1\n00:00:00,000 --> 00:00:04,000\n" + self.row[2] + "\n",
                    encoding="utf8",
                )
                key = prepare.prepare(options, lambda _: None)
                p = load(key)
                self.assertEqual(
                    [(c["text"], c["review"]) for c in p["cues"]], [(self.row[2], True)]
                )
                self.assertTrue(
                    any("offline" in note and "medium" in note for note in p["notes"])
                )

    def test_model_and_search_width_including_first_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "line.wav"
            sf.write(audio, [0.0] * 1600, 16000)
            downloaded = Path(tmp) / "medium"
            downloaded.mkdir()
            for name, data in {"model.bin": "weights", "config.json": '{"lang_ids": [1]}',
                               "tokenizer.json": '{"model":{"type":"BPE"}}', "vocabulary.txt": "word"}.items():
                (downloaded / name).write_text(data)

            def snapshot(repo, *, local_files_only=False, **_):
                if local_files_only:
                    raise FileNotFoundError
                self.assertEqual(repo, "Systran/faster-whisper-medium")
                return str(downloaded)
            for mode, language, model, beam in (
                ("fast", "en", "small.en", 2),
                ("fast", "auto", "small", 2),
                ("accurate", "en", "medium", 5),
                ("accurate", "de", "medium", 5),
            ):
                with (
                    self.subTest(mode=mode, language=language),
                    patch(
                        "huggingface_hub.snapshot_download",
                        side_effect=snapshot,
                    ),
                    patch("faster_whisper.WhisperModel") as loader,
                ):
                    info = SimpleNamespace(language="en", duration=0.1)
                    decoder = loader.return_value
                    decoder.transcribe.return_value = ([], info)
                    messages = []
                    prepare.analysis.transcribe(
                        audio, language, messages.append, mode=mode, allow_medium_download=True
                    )
                    self.assertEqual(loader.call_args.args, (str(downloaded) if mode == "accurate" else model,))
                    self.assertEqual(loader.call_args.kwargs["device"], "cpu")
                    self.assertEqual(loader.call_args.kwargs["compute_type"], "int8")
                    self.assertEqual(
                        decoder.transcribe.call_args.kwargs["beam_size"], beam
                    )
                    self.assertIn("Downloading", messages[0])
                    self.assertIn(model, messages[0])
