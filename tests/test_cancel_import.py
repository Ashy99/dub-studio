from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from studio import server
from studio.project import cue, load, project_dir, role, save, uid


class CancelImportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(self.root)))
        self.enterContext(patch.object(server, "pending", {}))
        self.enterContext(patch.object(server, "import_requests", {}))
        self.pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.enterContext(patch.object(server, "executor", self.pool))
        self.ready_to_publish = threading.Event()
        self.proceed = threading.Event()
        self.addCleanup(self.proceed.set)
        self.enterContext(patch.object(server, "prepared_import", self.staged))

    @contextmanager
    def staged(self, options, key, report, stop):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            draft = Path(temp) / key
            draft.mkdir()
            (draft / "project.json").write_text(
                json.dumps({"id": key, "title": "Scene"})
            )
            self.ready_to_publish.set()
            if not self.proceed.wait(5):
                self.fail("Timed out at publication")
            # The worker may have finished the media even though the user
            # cancelled just before the service can publish it.
            yield draft, [], None, None

    def test_cancel_wins_before_publication_and_settings_can_be_reused(self):
        options = {"source": "scene.mp4", "speakerCount": 4}
        active = server.prepare_job(options)["job"]
        self.assertTrue(self.ready_to_publish.wait(5))
        queued = server.prepare_job({**options, "speakerCount": 3})["job"]
        self.assertEqual(server.cancel_import(queued)["options"]["speakerCount"], 3)
        edit = server.cancel_import(active)["options"]
        edit["speakerCount"] = 2
        self.assertEqual(server.cancel_import(active)["options"], options)
        replacement = server.prepare_job(edit)["job"]
        self.proceed.set()
        self.pool.submit(lambda: None).result(timeout=5)
        for key in (queued, active):
            self.assertEqual(server.pending[key]["status"], "cancelled")
            self.assertFalse((self.root / key).exists())
        self.assertEqual(server.pending[replacement]["status"], "ready")
        self.assertEqual([p.name for p in self.root.iterdir()], [replacement])
        with self.assertRaisesRegex(ValueError, "already finished"):
            server.cancel_import(replacement)

    def saved_project(self):
        actor = role("Mara")
        project = dict(id=uid(), title="Scene", roles=[actor],
                       cues=[cue(1, 2, "Ready?", actor["id"], True)],
                       duration=3, guide=1, backing=0, revision=3)
        project_dir(project["id"]).mkdir()
        save(project)
        return project

    def test_plain_cancel_persisted_review_without_import_settings(self):
        project = self.saved_project()
        key = project["id"]
        save({**project, "trackNameReview": dict(install=True, warnings=[])})
        item, = server.inventory()["jobs"]
        self.assertTrue(item["canCancel"])
        self.assertFalse(item["canEdit"])
        with self.assertRaisesRegex(ValueError, "no import settings"):
            server.cancel_import(key, edit=True)
        self.assertEqual(server.cancel_import(key), {"status":"cancelled"})
        self.assertEqual(load(key), project)
        with self.assertRaisesRegex(ValueError, "no pending review"):
            server.handle_api("confirm-track-names", dict(job=key, names={}, revision=3), {})

    def test_cancel_cast_and_caption_previews_rejects_stale_actions(self):
        project = self.saved_project()
        key = uid()
        server.pending[key] = dict(id=key, project=project["id"], status="attention",
                                   canCancel=True, mapCast=True)
        server.cancel_import(key)
        with self.assertRaisesRegex(ValueError, "submitted or cancelled"):
            server.handle_api("install", dict(job=key, id=project["id"], revision=3), {})
        self.assertEqual(load(project["id"]), project)
        key = uid()
        server.pending[key] = dict(id=key, captionProject=project["id"], status="attention",
                                   canCancel=True, captionRows=[{"text":"discard me"}])
        server.cancel_import(key)
        with self.assertRaisesRegex(ValueError, "no longer available"):
            server.handle_api("range-caption-preview", {"job":key}, {})
        self.assertEqual(server.cancel_import(key)["status"], "cancelled")
        self.assertEqual(load(project["id"]), project)

    def test_cancel_active_install_preserves_saved_draft_and_previous_game_map(self):
        project = self.saved_project()
        published = self.root / "existing-map.json"
        published.write_text("Previously installed")
        @contextmanager
        def encoding(options, project_id, report, stop, *, saved_project):
            self.assertEqual(project_id, project["id"])
            self.assertEqual(saved_project["revision"], 3)
            self.ready_to_publish.set()
            self.assertTrue(self.proceed.wait(5))
            yield None, [], {"_stagedGame": {"fake":"map"}}, self.root
        with patch.object(server, "prepared_import", encoding), patch("studio.native.publish_staged_install") as publish:
            key = server.handle_api("install", dict(id=project["id"], revision=3), {})["job"]
            self.assertTrue(self.ready_to_publish.wait(5))
            self.assertTrue(server.pending[key]["canCancel"])
            self.assertFalse(server.pending[key]["canEdit"])
            self.assertEqual(server.cancel_import(key)["status"], "cancelling")
            self.proceed.set()
            self.pool.submit(lambda: None).result(timeout=5)
            publish.assert_not_called()
        self.assertEqual(server.pending[key]["status"], "cancelled")
        self.assertEqual(load(project["id"]), project)
        self.assertEqual(published.read_text(), "Previously installed")

    def test_successful_cast_install_consumes_same_job_and_rejects_late_cancellation(self):
        project = self.saved_project()
        key = uid()
        actor = project["roles"][0]["id"]
        mapping = {actor: [actor]}
        server.pending[key] = dict(id=key, status="attention", mapCast=True,
                                   canCancel=True, project=project["id"])
        @contextmanager
        def encoded(options, project_id, report, stop, *, saved_project):
            self.assertEqual(options["castMapping"], mapping)
            yield None, [], {"project":project_id, "installed":True, "_stagedGame":{}}, self.root
        with patch.object(server, "prepared_import", encoded):
            result = server.handle_api("install", dict(id=project["id"], revision=3, job=key, castMapping=mapping), {})
            self.pool.submit(lambda: None).result(timeout=5)
        self.assertEqual(result, {"job":key})
        self.assertEqual(server.pending[key]["status"], "ready")
        self.assertTrue(server.pending[key]["installed"])
        with self.assertRaisesRegex(ValueError, "already finished"):
            server.cancel_import(key)
        saved_cast = json.loads((project_dir(project["id"]) / "native-cast.json").read_bytes())
        self.assertEqual(saved_cast["mapping"], mapping)
