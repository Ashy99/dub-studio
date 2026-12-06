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

    def test_optional_step_bypassed_for_known_cast_or_when_disabled(self):
        for options in (
            dict(install=True),
            dict(install=True, reviewTrackNames=True, named_only=True),
        ):
            key = self.start(**options)
            self.assertEqual(server.pending[key]["status"], "ready")
            self.assertNotIn("trackNameReview", load(key))
        self.assertEqual(self.installed.call_count, 2)
