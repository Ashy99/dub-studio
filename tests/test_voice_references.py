import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from studio import counted_cast, prepare, speaker_hints, voice_references as vr
from studio.project import ROOT, load


def mark(name, a, b):
    return dict(name=name, start=a, end=b, box=[0, 0, 1, 1])


def unit(x, y):
    v = np.array([x, y], dtype=float)
    return v / np.linalg.norm(v)


class VoiceReferenceTests(unittest.TestCase):
    def test_marked_imports_use_the_same_precise_source_crop_from_preview_or_direct_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            preview = root / "preview"
            preview.mkdir()
            source = ROOT / "demo" / "clip.mp4"
            options = dict(source=str(source), start=2.125, length=4.375, separate=True,
                           speakerHints=[mark("Mara", 0, 1), mark("Kit", 2, 3)])
            expected = root / "reference.wav"
            prepare.ffmpeg(["-ss", "2.125", "-i", source, "-map", "0:a:0", "-t", "4.375",
                            "-ar", "16000", "-ac", "1", expected])
            staged = preview / "source-16k.wav"
            media = prepare.prepare_clip(options, preview, root, lambda _: None, source_mix=staged)
            (preview / "media.json").write_text(json.dumps(media))
            samples, rate = sf.read(expected, dtype="int16")
            self.assertEqual((len(samples), rate, samples.ndim), (70000, 16000, 1))
            np.testing.assert_array_equal(sf.read(staged, dtype="int16")[0], samples)

            def compare(mono, rows, turns, hints, **kwargs):
                path = kwargs["original_mix"]()
                if case == "legacy preview":
                    self.assertEqual(path.name, "original-16k.wav")
                else:
                    if case == "preview":
                        self.assertEqual(path, staged)
                    np.testing.assert_array_equal(sf.read(path, dtype="int16")[0], samples)
                return {}, {}, hints

            for case in ("direct", "preview", "legacy preview"):
                if case == "legacy preview":
                    staged.unlink()
                with self.subTest(case=case), patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root/"library")), \
                     patch.object(prepare.analysis, "separate", side_effect=lambda guide,dest,report:
                                  shutil.copyfile(guide, dest/"backing.wav")), \
                     patch.object(prepare.analysis, "recognize_speakers", return_value=[(0,4,0)]), \
                     patch.object(prepare.analysis, "transcribe", return_value=([(0,1,"A line")],"en")), \
                     patch.object(vr, "match", side_effect=compare) as matcher:
                    key = prepare.prepare(options, lambda _: None, preview_dir=None if case=="direct" else preview)
                    matcher.assert_called_once()
                    self.assertFalse((root/"library"/key/"source-16k.wav").exists())

    def test_real_import_uses_unpadded_voice_samples_in_auto_and_counted_casts(self):
        rows = [(a, a + 1, f"Line {i}") for i, a in enumerate((0, 2, 4, 6, 8, 10))]
        hints = [mark(name, a, b) for name, (a, b, _) in zip(("Mara", "Kit", "Mara", "Kit"), rows)]
        vectors = [unit(1, 0), unit(0, 1), unit(1, .1), unit(.1, 1), unit(.1, 1), unit(1, .1)]
        # The diarizer confused these voices. Both held-out lines have identical cluster IDs.
        turns = [(a, b, 0) for a, b, _ in rows]
        for count in (None, 2):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                media = root / "Marked.mp4"
                shutil.copyfile(ROOT / "demo" / "clip.mp4", media)
                media.with_suffix(".srt").write_text("\n\n".join(
                    f"{i+1}\n00:00:{a:02},000 --> 00:00:{b:02},000\n{text}" for i, (a,b,text) in enumerate(rows)
                ), encoding="utf8")
                calls = []
                def encode(a,b):
                    calls.append((a,b))
                    return vectors[int(a // 2)]

                with patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(root/"library")), \
                     patch.object(prepare.analysis, "recognize_speakers", return_value=turns), \
                     patch.object(vr, "_load_encoder", return_value=encode) as encoder:
                    key = prepare.prepare(dict(source=str(media), length=12, separate=False,
                                               speakerHints=hints, speakerCount=count), lambda _: None)
                    p = load(key)
                roles = {r["id"]:r["name"] for r in p["roles"]}
                self.assertEqual([roles[c["role"]] for c in p["cues"]], ["Mara","Kit","Mara","Kit","Kit","Mara"])
                self.assertFalse(any(c["review"] for c in p["cues"]))
                self.assertCountEqual(calls, [(a,b) for a,b,_ in rows])
                encoder.assert_called_once()

    def test_mixed_short_authored_and_direct_lines_never_become_acoustic_guesses(self):
        hints = [mark("Kit",0,1)]
        rows = [(0,1,"Marked",None), (2,3,"Known","Lou"), (4,4.3,"Yup",None),
                (5,7,"Both",None), (8,9,"A",None), (8,9,"B",None)]
        turns = [(0,6,0), (5.5,7,1), (8,9,1)]
        with patch.object(vr, "_load_encoder") as load_encoder:
            matches, reasons, _ = vr.match(None,rows,turns,hints,draft=False,report=lambda _:None,notes=[])
        load_encoder.assert_not_called()
        self.assertEqual(matches,{})
        self.assertEqual(reasons,{2:vr.SHORT,3:vr.MIXED,4:vr.MIXED,5:vr.MIXED})

    def test_contradictory_examples_cannot_name_distant_turns_on_the_same_cluster(self):
        rows = [(0,1,"A",None), (2,3,"B",None), (4,5,"Later",None)]
        hints = [mark("Kit",0,1), mark("Kit",2,3)]
        with patch.object(vr,"_load_encoder",return_value=lambda a,b:unit(1,0) if a==0 else unit(0,1)):
            matches, reasons, trusted = vr.match(None, rows, [(0,5,0)], hints,
                                                  draft=True, report=lambda _:None, notes=[])
        self.assertEqual(matches,{})
        self.assertEqual(reasons,{2:vr.NO_PROFILE})
        self.assertEqual(trusted,set())
        roles, cues = prepare._assign_turns(rows, [(0,5,0)], 5, True, hints=hints,
                                             word_speakers={}, review_reasons=reasons,
                                             speaker_count=None, voice_matches=matches, voice_marks=trusted)
        names = {r["id"]:r["name"] for r in roles}
        self.assertEqual([names[c["role"]] for c in cues], ["Kit","Kit","Voice 1"])
        self.assertTrue(cues[-1]["review"])

    def test_competing_profiles_and_weak_unrepresented_voices_remain_for_review(self):
        profiles = {"Kit":[unit(1,0),unit(1,.1)], "Mara":[unit(1,.3),unit(1,.5)]}
        self.assertEqual(vr._identify(unit(1,.2), profiles, True),(None,vr.TIED))
        self.assertEqual(vr._identify(unit(-.2,1), profiles, True),(None,vr.WEAK))
        self.assertEqual(vr._consistent([unit(1,0),unit(0,1)]),[])
        self.assertEqual(len(vr._consistent([unit(1,0),unit(1,.1),unit(0,1)])),2)

    def test_recovers_only_contiguous_uncontested_audio_from_reference_marks(self):
        rows = [(0, 2, "First sample", None), (3, 5, "Second sample", None),
                (6, 8, "Solo return", None), (9, 11, "Mixed return", None)]
        turns = [(0, 2, 0), (1.6, 2, 1), (3, 5, 0), (3, 3.4, 1),
                 (6, 8, 0), (9, 11, 0), (10.6, 11, 1)]
        calls = []
        def encode(a, b):
            calls.append((a, b))
            return unit(1, 0)
        with patch.object(vr, "_load_encoder", return_value=encode):
            matches, reasons, trusted = vr.match(None, rows, turns, [mark("Kit", 0, 2), mark("Kit", 3, 5)],
                                                  draft=True, report=lambda _: None, notes=[])
        self.assertCountEqual(calls, [(0, 1.6), (3.4, 5), (6, 8)])
        self.assertEqual(matches, {2: "Kit"})
        self.assertEqual(reasons, {3: vr.MIXED})
        self.assertEqual(trusted, set())
        self.assertEqual(vr._reference_span(0, 2, [(0, 2, 0), (1.90, 2, 1)]), ((0, 1.9), True))
        self.assertEqual(vr._reference_span(0, 2, [(0, 1.3, 0), (1.3, 2, 1)]), (None, False))
        self.assertEqual(vr._reference_span(0, 2, [(0, 2, 0), (0, 2, 1)]), (None, False))

    def test_conflicting_recovered_reference_cannot_invalidate_a_clean_sample(self):
        rows = [(0, 1, "Clean", None), (2, 4, "Mixed", None), (5, 6, "Solo", None)]
        turns = [(0, 1, 0), (2, 4, 0), (3.7, 4, 1), (5, 6, 0)]
        with patch.object(vr, "_load_encoder", return_value=lambda a, b: unit(0, 1) if a == 2 else unit(1, 0)):
            matches, reasons, trusted = vr.match(None, rows, turns, [mark("Kit",0,1), mark("Kit",2,4)],
                                                  draft=True, report=lambda _: None, notes=[])
        self.assertEqual(matches, {2: "Kit"})
        self.assertEqual(reasons, {})
        self.assertEqual(trusted, {("Kit", 0, 1)})

    def test_provisional_lane_uses_two_local_marks_and_keeps_its_review_flag(self):
        turns = [(0, 9, 0)]
        hints = [mark("Kit", 0, 1), mark("Mara", 2, 3), mark("Mara", 5, 6), mark("Kit", 7, 8)]
        rows = [(0, 1, "A", None), (2, 3, "B", None), (3.4, 4.4, "Between", None),
                (5, 6, "C", None), (7, 8, "D", None), (8.2, 9, "Outside", None)]
        trusted = {("Kit", 0, 1), ("Kit", 7, 8)}
        def assign(rows=rows, hints=hints, turns=turns, draft=True, matches=None):
            roles, cues, *_ = counted_cast.assign(rows, turns, 2, draft, hints, {},
                {2: vr.WEAK, 5: vr.WEAK}, voice_matches=matches, voice_marks=trusted)
            cast = {r["id"]:r["name"] for r in roles}
            return [(cast[c["role"]], c["review"]) for c in cues]
        result = assign()
        self.assertEqual(result[2], ("Mara", True))
        self.assertEqual(result[5], ("Kit", True))
        self.assertEqual(result[1], ("Mara", False))
        self.assertEqual(assign(matches={2:"Kit"})[2][0], "Kit")
        self.assertEqual(assign(hints=hints+[mark("Kit", 4.6, 4.9)])[2][0], "Kit")
        self.assertEqual(assign(turns=turns+[(4.6, 4.8, 1)])[2][0], "Kit")
        self.assertEqual(assign(rows=rows+[(3.5,4.1,"Other",None)])[2][0], "Kit")
        authored = list(rows)
        authored[2] = (3.4, 4.4, "Between", "Kit")
        self.assertEqual(assign(rows=authored, draft=False)[2][0], "Kit")
        self.assertFalse(speaker_hints.bracketed_samples(hints[1:3], [(2, 3, 0), (3, 5, 1), (5, 6, 0)]))
        self.assertFalse(speaker_hints.bracketed_samples(hints[1:3], [(2, 3, 0), (5, 6, 0)]))

    def test_missing_model_preserves_direct_marks_and_flags_comparison(self):
        notes = []
        with patch.object(vr, "_load_encoder", side_effect=OSError("offline")):
            matches, reasons, _=vr.match(None, [(0,1,"A",None),(2,3,"B",None)],
                                          [(0,3,0)],[mark("Kit",0,1)],draft=True,report=lambda _:None,notes=notes)
        self.assertEqual(matches,{})
        self.assertEqual(set(reasons),{1})
        self.assertIn("offline",notes[0])

    def test_dual_audio_ranks_only_flagged_solo_targets_inside_a_conflicted_turn(self):
        hints = [mark("Kit",0,1), mark("Mara",2,3)]
        rows = [(0,1,"Marked",None),(2,3,"Other mark",None),(4,5,"Uncertain",None),
                (6,7,"Certain",None),(8,9,"Mixed",None),(10,10.3,"Short",None),
                (12,13,"Unrelated turn",None)]
        turns = [(0,11,0),(8,9,1),(12,13,2)]
        def encode(a,b):
            if a < 3:return unit(1,0) if a==0 else unit(0,1)
            return unit(.95,1) if a in (4,12) else unit(1,0)
        # One recording ties the two characters. In the other the second voice leads.
        def original(a,b):
            return unit(.15,1) if a==4 else encode(a,b)
        provisional={}
        with patch.object(vr,"_load_encoder",side_effect=[encode,original]) as encoders:
            positive,reasons,marks=vr.match(None,rows,turns,hints,draft=True,report=lambda _:None,
                notes=[],speaker_count=2,original_mix=lambda:None,provisional=provisional)
        self.assertEqual(encoders.call_count,2)
        self.assertEqual(provisional,{2:"Mara"})
        self.assertEqual(reasons[2],vr.TIED)
        self.assertEqual(reasons[4],vr.MIXED)
        self.assertEqual(reasons[5],vr.SHORT)
        self.assertEqual(positive,{3:"Kit"})
        for count in (None,2):
            with self.subTest(count=count):
                cast,cues=prepare._assign_turns(rows,turns,13,True,hints=hints,word_speakers={},
                    review_reasons=reasons,speaker_count=count,voice_matches=positive,voice_marks=marks,
                    provisional=provisional)
                names={r["id"]:r["name"] for r in cast};line=next(c for c in cues if c["text"]=="Uncertain")
                self.assertEqual((names[line["role"]],line["review"]),("Mara",True))

    def test_separate_detector_turns_do_not_decode_the_original_mix(self):
        rows=[(0,1,"Mark A",None),(2,3,"Mark B",None),(4,5,"Maybe",None)]
        def guide(a,b):return unit(1,0) if a==0 else unit(0,1) if a==2 else unit(1,1)
        with patch.object(vr,"_load_encoder",return_value=guide):
            guesses={}
            matches,reasons,_=vr.match(None,rows,[(0,1,0),(2,5,1)],[mark("Kit",0,1),mark("Mara",2,3)],
                draft=True,report=lambda _:None,notes=[],speaker_count=2,
                original_mix=lambda:self.fail("a single local candidate needs no ranking"),provisional=guesses)
        self.assertFalse(matches or guesses)
        self.assertEqual(reasons,{2:vr.TIED})

    def test_provisional_vote_requires_support_and_a_stable_ranking(self):
        self.assertIsNone(vr._stable_rank({"Kit":(.6,.3),"Mara":(.3,.6)}))
        self.assertIsNone(vr._stable_rank({"Kit":(.4,.6),"Mara":(.55,.40)}))
        self.assertIsNone(vr._stable_rank({"Kit":(.1,.8),"Mara":(.08,.24)}))
        self.assertEqual(vr._stable_rank({"Kit":(.48,.53),"Mara":(.49,.35)}),"Kit")

    def test_range_reads_reference_audio_outside_selection_and_returns_only_new_rows(self):
        marks = [mark("Kit", 1, 2), mark("Mara", 3, 4)]
        rows = [(10, 11, "Later", None), (3, 4, "Marked", None)]
        with patch.object(vr, "_load_encoder", return_value=lambda a, b: unit(1,0) if a == 1 else unit(0,1)):
            names, reasons = vr.match_range(None, rows, marks, report=lambda _:None, notes=[])
        self.assertEqual(names,{0:"Mara",1:"Mara"})
        self.assertFalse(reasons)
