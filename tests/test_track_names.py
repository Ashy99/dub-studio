from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from studio import server
from studio.import_worker import worker_main
from studio.prepare import assign, named_rows, read_captions
from studio.project import (
    apply_track_names,
    cue,
    load,
    project_dir,
    role,
    save,
    unnamed_tracks,
)


def fixture(key, named_only=False):
    named, unknown, marker = role("R2-D2"), role("Voice 1"), role("Overlapping voice")
    unknown["detectedName"] = unknown["name"]
    marker["detectedName"] = marker["name"]
    cues = [cue(0, 2, "Opening line", named["id"])]
    if not named_only:
        cues.extend(
            [
                cue(0.5, 1.5, "Shared passage", unknown["id"]),
                cue(2, 4, "Solo passage", unknown["id"]),
                cue(5, 6, "", marker["id"], True),
            ]
        )
    return dict(
        id=key,
        title="Duet",
        duration=8,
        guide=1,
        backing=0,
        roles=[named, unknown, marker],
        cues=cues,
    )


class CaptionIdentityTests(unittest.TestCase):
    def test_numbered_caption_and_detected_voice_remain_distinct(self):
        raw = read_captions(
            "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n<v.band Voice 1>Hello</v>\n\n"
            "00:00:01.000 --> 00:00:02.000\nR2-D2: Hi\n\n"
            "00:00:02.000 --> 00:00:03.000\n00:42 left",
            "vtt",
        )
        rows = named_rows(raw, {}, 0, 4)
        self.assertEqual([r[3] for r in rows], ["Voice 1", "R2-D2", None])
        roles, cues = assign(rows, [(2, 3, 0)], 4)
        self.assertEqual(
            [r["name"] for r in roles], ["Voice 1", "R2-D2", "Voice 1 (detected)"]
        )
        p = {"roles": roles, "cues": cues}
        self.assertEqual([r["id"] for r in unnamed_tracks(p)], [roles[2]["id"]])
        with self.assertRaises(ValueError):
            apply_track_names(p, {roles[0]["id"]: "Changed"})

    def test_generated_duet_labels_are_reviewable(self):
        rows = [(0, 2, "One", "Voice 1"), (1, 3, "Two", "Voice 2")]
        roles, cues = assign(rows, [(0, 2, 0), (1, 3, 1)], 3, draft=True)
        self.assertEqual(
            [r["name"] for r in unnamed_tracks(dict(roles=roles, cues=cues))],
            ["Voice 1", "Voice 2"],
        )


class NamingFlowTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=root))
        self.enterContext(patch.object(server, "pending", {}))
        self.enterContext(patch.object(server, "import_requests", {}))
        self.enterContext(patch("studio.tooling.ensure"))
        self.enterContext(patch("studio.prepare.prepare", side_effect=self.prepare))
        self.enterContext(patch.object(server, "prepared_import", self.in_process))
        self.installed = self.enterContext(
            patch.object(server, "install_project", return_value={"installed": True})
        )

    @contextmanager
    def in_process(self, options, key, report, stop, *, saved_project=None):
        # Run the real naming and review branches with the fixture media adapter.
        with tempfile.TemporaryDirectory() as temp:
            stage = Path(temp)
            (stage / "start").touch()
            request = dict(
                options=options,
                key=key,
                metadata=None,
                gameStage=None,
                stagingError=None,
                savedProject=saved_project,
            )
            (stage / "request.json").write_text(json.dumps(request))
            with patch.dict(os.environ, DUBSTUDIO_PROJECT_STAGE=temp):
                self.assertEqual(worker_main(stage), 0)
            result = json.loads((stage / "result.json").read_bytes())
            yield (
                None if saved_project else stage / key,
                result["warnings"],
                result["game"],
                None,
            )

    def prepare(self, options, report, *, project_id, metadata):
        project_dir(project_id).mkdir()
        save(fixture(project_id, options.get("named_only")))
        return project_id

    def start(self, **options):
        key = server.handle_api("prepare", options, {})["job"]
        self.wait(key)
        return key

    def wait(self, key):
        stop = time.monotonic() + 5
        while time.monotonic() < stop:
            with server.lock:
                if server.pending[key]["status"] not in ("working", "queued"):
                    return
            time.sleep(0.01)
        self.fail("Job did not finish")

    def test_review_restores_validates_names_and_resumes_once(self):
        key = self.start(install=True, reviewTrackNames=True)
        self.assertFalse(self.installed.called)
        server.pending.clear()
        (restored,) = server.inventory()["jobs"]
        self.assertTrue(restored["nameTracks"])
        info = server.handle_api("track-names", {"job": key}, {})
        (track,) = info["tracks"]
        self.assertEqual(
            (track["text"], track["start"], track["end"]), ("Solo passage", 2, 4)
        )
        p = load(key)
        old_cues = p["cues"]
        server.safe_save(p)
        submit = {
            "job": key,
            "names": {track["id"]: "Mara"},
            "revision": info["revision"],
        }
        with self.assertRaisesRegex(ValueError, "changed"):
            server.handle_api("confirm-track-names", submit, {})
        submit["revision"] = load(key)["revision"]
        with self.assertRaisesRegex(ValueError, "distinct"):
            server.handle_api(
                "confirm-track-names", {**submit, "names": {track["id"]: "R2-D2"}}, {}
            )
        with self.assertRaisesRegex(ValueError, "80"):
            server.handle_api(
                "confirm-track-names", {**submit, "names": {track["id"]: "a" * 81}}, {}
            )
        for _ in range(2):
            self.assertEqual(
                server.handle_api("confirm-track-names", submit, {}), {"job": key}
            )
        self.wait(key)
        result = load(key)
        self.assertEqual(result["cues"], old_cues)
        self.assertEqual(
            [r["name"] for r in result["roles"]], ["R2-D2", "Mara", "Overlapping voice"]
        )
        self.assertNotIn("trackNameReview", result)
        self.assertEqual(self.installed.call_count, 1)

    def test_studio_only_skip_does_not_install(self):
        key = self.start(reviewTrackNames=True)
        self.assertEqual(server.pending[key]["status"], "attention")
        server.handle_api(
            "confirm-track-names", {"job": key, "names": {}, "revision": 0}, {}
        )
        self.wait(key)
        self.assertEqual(server.pending[key]["status"], "ready")
        self.assertEqual(load(key)["roles"][1]["name"], "Voice 1")
        self.assertFalse(self.installed.called)

    def test_edit_pending_review_after_relaunch_keeps_draft(self):
        key = self.start(
            source="scene.mp4", install=True, reviewTrackNames=True, speakerCount=4
        )
        cues = load(key)["cues"]
        server.pending.clear()
        server.import_requests.clear()
        (restored,) = server.inventory()["jobs"]
        self.assertTrue(restored["canEdit"])
        info = server.handle_api("track-names", {"job": key}, {})
        self.assertTrue(info["canEditImport"])
        self.assertEqual(server.cancel_import(key)["options"]["speakerCount"], 4)
        self.assertEqual(server.inventory()["jobs"][0]["status"], "cancelled")
        self.assertNotIn("trackNameReview", load(key))
        self.assertEqual(load(key)["cues"], cues)
        self.assertFalse(self.installed.called)

    def test_codex_suggestions_precede_review_and_protect_caption_names(self):
        def suggest(project, cast):
            return {
                "assignments": [
                    {"cue": line["id"], "name": "Mara"}
                    for line in project["cues"]
                    if line["text"] in ("Opening line", "Solo passage")
                ]
            }

        with patch("studio.cast.suggest", side_effect=suggest):
            key = self.start(install=True, reviewTrackNames=True, nameVoices=True)
        info = server.handle_api("track-names", {"job": key}, {})
        self.assertEqual([t["text"] for t in info["tracks"]], ["Shared passage"])
        project = load(key)
        names = {r["id"]: r["name"] for r in project["roles"]}
        self.assertEqual(names[project["cues"][0]["role"]], "R2-D2")
        self.assertEqual(names[project["cues"][2]["role"]], "Mara")

    def test_fixed_count_codex_names_tracks_and_flags_disagreement(self):
        tracks = [role("Voice 1"), role("Voice 2")]
        for track in tracks:
            track["detectedName"] = track["name"]
        turns = [0, 1, 0, 1, 0]
        lines = [cue(i, i + 1, "Line", tracks[n]["id"]) for i, n in enumerate(turns)]
        project = dict(id="duet", roles=tracks, cues=lines, speakerCount=2)
        def name(*names):
            suggestions = [{"cue": line["id"], "name": label} for line, label in zip(lines, names)]
            with patch("studio.cast.suggest", return_value={"assignments": suggestions}), patch.object(server, "safe_save"):
                server.name_draft_voices(project, "", lambda _: None)
        # When both lanes claim one name, keep the two voices distinct for review.
        name("Mara", "Mara", "Mara", "Mara", "Mara")
        self.assertEqual([r["name"] for r in project["roles"]], ["Voice 1", "Voice 2"])
        self.assertTrue(all(line["review"] for line in lines))
        for line in lines:
            line["review"] = False
            line.pop("reviewReason", None)
        name("Mara", "Kit", "MARA", "Kit", "Moira")
        self.assertEqual([r["name"] for r in project["roles"]], ["Mara", "Kit"])
        self.assertEqual([line["role"] for line in lines], [tracks[n]["id"] for n in turns])
        self.assertEqual([line["review"] for line in lines], [False, False, False, False, True])

    def test_optional_step_bypassed_for_known_cast_or_when_disabled(self):
        for options in (
            dict(install=True),
            dict(install=True, reviewTrackNames=True, named_only=True),
        ):
            key = self.start(**options)
            self.assertEqual(server.pending[key]["status"], "ready")
            self.assertNotIn("trackNameReview", load(key))
        self.assertEqual(self.installed.call_count, 2)

    def test_naming_then_uncertain_lines_resumes_once_with_corrected_snapshot(self):
        key = self.start(install=True, reviewTrackNames=True, reviewUncertainLines=True)
        self.assertTrue(server.pending[key]["nameTracks"])
        self.installed.assert_not_called()
        naming_in_mixer = server.handle_api("track-names", {"project": key}, {})
        self.assertFalse(any(naming_in_mixer[k] for k in ("pendingReview", "install", "canEditImport")))
        (_, unknown, _) = load(key)["roles"]
        names = {"job": key, "revision": 0, "assignments": {unknown["id"]: {"name": "Mara"}}}
        for _ in range(2):
            self.assertTrue(server.handle_api("confirm-track-names", names, {})["reviewLines"])
        server.pending.clear()
        (job,) = server.inventory()["jobs"]
        self.assertTrue(job["reviewLines"])
        info = server.handle_api("uncertain-lines", {"job": key}, {})
        mixer = server.handle_api("uncertain-lines", {"project": key}, {})
        self.assertEqual(mixer["lines"], info["lines"])
        self.assertFalse(any(mixer[k] for k in ("pendingReview", "install", "canEditImport")))
        self.assertEqual(server.handle_api("confirm-uncertain-lines",
                                          {"project": key, "revision": mixer["revision"], "edits": {}}, {}),
                         {"project": key})
        self.assertTrue(server.inventory()["jobs"][0]["reviewLines"])
        (line,) = info["lines"]
        self.assertEqual((line["start"], line["end"], line["text"]), (5, 6, ""))
        self.assertTrue(info["pendingReview"])
        self.assertEqual(server.handle_api("install", {"id": key}, {}), {"job": key})
        self.installed.assert_not_called()

        edits = {"job": key, "revision": info["revision"],
                 "edits": {line["id"]: {"text": "At dawn", "role": unknown["id"], "review": False}}}
        for _ in range(2):
            self.assertEqual(server.handle_api("confirm-uncertain-lines", edits, {}), {"job": key})
        self.wait(key)
        self.assertEqual(self.installed.call_count, 1)
        encoded = self.installed.call_args.args[0]["cues"][-1]
        self.assertEqual((encoded["start"], encoded["end"], encoded["text"], encoded["role"], encoded["review"]),
                         (5, 6, "At dawn", unknown["id"], False))
        self.assertNotIn("importReview", load(key))

    def test_skip_cancel_clean_and_legacy_editor(self):
        key = self.start(install=False, reviewUncertainLines=True, source="test.mp4")
        server.pending.clear()
        self.assertTrue(server.inventory()["jobs"][0]["reviewLines"])
        self.assertEqual(server.cancel_import(key)["options"]["source"], "test.mp4")
        self.assertNotIn("importReview", load(key))
        # The cancelled draft still offers its original flagged cues in the editor.
        editor = server.handle_api("uncertain-lines", {"project": key}, {})
        self.assertFalse(editor["pendingReview"])
        self.assertTrue(editor["lines"][0]["reviewReason"])
        key = self.start(install=True, reviewUncertainLines=True)
        server.handle_api("confirm-uncertain-lines", {"job": key, "revision": 0, "edits": {}}, {})
        self.wait(key)
        self.assertTrue(load(key)["cues"][-1]["review"])
        clean = self.start(install=True, reviewUncertainLines=True, named_only=True)
        self.assertTrue(server.pending[clean]["installed"])
        self.assertEqual(self.installed.call_count, 2)

    def test_edit_during_encoding_reopens_review_without_publishing_a_stale_map(self):
        key = self.start(install=True, reviewUncertainLines=True)

        @contextmanager
        def edit_during_encoding(*args, **kwargs):
            with self.in_process(*args, **kwargs) as staged:
                edited = load(key)
                edited["cues"][-1]["text"] = "Latest correction"
                server.safe_save(edited)
                yield staged

        with (patch.object(server, "prepared_import", edit_during_encoding),
              patch.object(server, "publish_game_result") as publish):
            server.handle_api("confirm-uncertain-lines", {"job": key, "revision": 0, "edits": {}}, {})
            self.wait(key)
            publish.assert_not_called()
        self.assertTrue(server.pending[key]["reviewLines"])
        info = server.handle_api("uncertain-lines", {"job": key}, {})
        self.assertEqual(info["lines"][0]["text"], "Latest correction")
        server.handle_api("confirm-uncertain-lines", {"job": key, "revision": info["revision"]}, {})
        self.wait(key)
        self.assertTrue(server.pending[key]["installed"])

    def test_worker_failure_keeps_confirmed_edits_and_allows_retry(self):
        key = self.start(install=True, reviewUncertainLines=True)
        (line,) = server.handle_api("uncertain-lines", {"job": key}, {})["lines"]
        submit = {"job": key, "revision": 0, "edits": {line["id"]: {"text": "A reply", "review": False}}}
        with (patch.object(server, "prepared_import", side_effect=OSError("media temporarily unavailable")),
              self.assertLogs(server.log, "ERROR")):
            server.handle_api("confirm-uncertain-lines", submit, {})
            self.wait(key)
        failed = server.pending[key]
        self.assertTrue(failed["reviewLines"])
        self.assertIn("media temporarily unavailable", failed["warnings"])
        self.installed.assert_not_called()
        info = server.handle_api("uncertain-lines", {"job": key}, {})
        self.assertEqual(info["lines"], [])
        server.handle_api("confirm-uncertain-lines", {"job": key, "revision": info["revision"]}, {})
        self.wait(key)
        self.assertEqual(self.installed.call_args.args[0]["cues"][-1]["text"], "A reply")

    def test_editor_review_changes_only_flagged_lines_and_preserves_takes(self):
        key = self.start(install=True, reviewTrackNames=True, reviewUncertainLines=True)
        editor = server.handle_api("uncertain-lines", {"project": key}, {})
        self.assertFalse(editor["pendingReview"])
        project = load(key)
        first, last = project["cues"][0], project["cues"][-1]
        take = "take-" + "1" * 32 + ".wav"
        (project_dir(key) / take).touch()
        last.update(takes=[{"file": take, "offset": 0.1}], active=take, reviewReason="Overlap")
        server.safe_save(project)

        def submit(revision, edits):
            return server.handle_api("confirm-uncertain-lines",
                                     {"project": key, "revision": revision, "edits": edits}, {})
        with self.assertRaisesRegex(ValueError, "changed"):
            submit(editor["revision"], {last["id"]: {"text": "Old draft"}})
        for invalid in ({first["id"]: {"text": "Overwrite"}}, {last["id"]: {"start": 0}},
                        {last["id"]: {"role": "missing"}}, {last["id"]: {"review": "no"}}):
            with self.assertRaises(ValueError):
                submit(1, invalid)
        self.assertEqual(submit(1, {last["id"]: {"role": first["role"], "text": "Echo", "review": False}}),
                         {"project": key})
        updated = load(key)
        self.assertEqual(updated["cues"][-1]["takes"], last["takes"])
        self.assertEqual(updated["cues"][-1]["active"], take)
        self.assertEqual(updated["cues"][0], first)
        self.assertTrue(server.inventory()["jobs"][0]["nameTracks"])
        self.installed.assert_not_called()

    def test_review_can_rename_tracks_without_confirming_or_changing_lines(self):
        key = self.start(install=True, reviewUncertainLines=True)
        before = load(key)
        first, second, marker = before["roles"]
        server.handle_api("confirm-uncertain-lines", {
            "project": key, "revision": 0,
            "trackNames": {first["id"]: second["name"], second["id"]: first["name"]},
        }, {})
        saved = load(key)
        self.assertEqual(saved["roles"], [
            {**first, "name": second["name"]},
            {k: (first["name"] if k == "name" else v) for k, v in second.items() if k != "detectedName"},
            marker,
        ])
        self.assertEqual(saved["cues"], before["cues"])
        self.assertEqual(saved["revision"], 1)
        self.assertTrue(server.inventory()["jobs"][0]["reviewLines"])
        self.installed.assert_not_called()

    def test_invalid_track_rename_or_line_edit_leaves_draft_and_job_untouched(self):
        key = self.start(install=True, reviewUncertainLines=True)
        before = load(key)
        named, second, _ = before["roles"]
        marker = before["cues"][-1]["id"]
        submit = {"job": key, "revision": 0, "edits": {marker: {"text": "Can't be partially saved"}}}
        for bad in (None, [], {"unknown": "New role"}, {second["id"]: " "}, {second["id"]: 77},
                    {second["id"]: "x" * 81}, {second["id"]: "  ｒ2-Ｄ2  "},
                    {named["id"]: "The Lead", second["id"]: " THE   LEAD "}):
            with self.subTest(track_names=bad), self.assertRaises(ValueError):
                server.handle_api("confirm-uncertain-lines", {**submit, "trackNames": bad}, {})
        for invalid in ({"revision": 7}, {"edits": {marker: {"role": "unknown"}}}):
            with self.assertRaises(ValueError):
                server.handle_api("confirm-uncertain-lines",
                                  {**submit, "trackNames": {second["id"]: "Narrator"}, **invalid}, {})
        self.assertEqual(load(key), before)
        self.assertTrue(server.pending[key]["reviewLines"])
        self.installed.assert_not_called()

    def test_corrected_line_and_global_rename_install_as_one_revision(self):
        key = self.start(install=True, reviewUncertainLines=True)
        project = load(key)
        second = project["roles"][1]["id"]
        line = project["cues"][-1]
        take = "take-" + "e" * 32 + ".wav"
        (project_dir(key) / take).touch()
        line.update(takes=[{"file": take, "offset": .2}], active=take)
        server.safe_save(project)
        submit = {
            "job": key, "revision": 1, "trackNames": {second: "  Skyler   White "},
            "edits": {line["id"]: {"text": "Excuse me", "role": second, "review": False}},
        }
        server.handle_api("confirm-uncertain-lines", submit, {})
        self.wait(key)
        saved = load(key)
        installed = self.installed.call_args.args[0]
        self.assertEqual(saved["roles"], installed["roles"])
        self.assertEqual(saved["cues"], installed["cues"])
        self.assertEqual(saved["revision"], 2)
        self.assertEqual(saved["roles"][1]["name"], "Skyler White")
        self.assertEqual(saved["roles"][1]["id"], second)
        self.assertEqual(saved["cues"][:-1], project["cues"][:-1])
        self.assertEqual(saved["cues"][-1], {**line, "text": "Excuse me", "role": second, "review": False})
