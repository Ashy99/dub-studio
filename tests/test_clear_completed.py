from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from studio import server


class ClearCompletedTests(unittest.TestCase):
    def setUp(self):
        self.library = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=str(self.library)))
        self.enterContext(patch.object(server, "pending", {}))
        self.enterContext(patch.object(server, "import_requests", {}))

    def clear(self):
        return server.handle_api("clear-completed", {}, {})["cleared"]

    def test_only_successful_history_is_cleared_and_library_survives_restart(self):
        draft = server.open_demo()["id"]
        project_file = self.library / draft / "project.json"
        project = json.loads(project_file.read_bytes())
        review_id = "f" * 32
        review_dir = self.library / review_id
        review_dir.mkdir()
        (review_dir / "project.json").write_text(json.dumps({
            **project, "id": review_id, "title": "Project to review",
            "importReview": {"step": "lines", "install": True, "warnings": []},
        }), encoding="utf8")
        finished = self.library / draft / "exports" / "a completed dub.mp4"
        finished.parent.mkdir()
        finished.write_bytes(b"media")
        saved_project = project_file.read_bytes()
        statuses = ("ready", "working", "queued", "cancelling", "cancelled", "failed", "attention")
        for status in statuses:
            server.pending[status] = {"id": status, "status": status}
        server.import_requests.update({s: object() for s in statuses})
        self.assertEqual(self.clear(), 1)
        self.assertEqual(self.clear(), 0)
        kept = set(statuses) - {"ready"}
        self.assertEqual(set(server.pending), kept)
        self.assertEqual(set(server.import_requests), kept)
        inventory = server.inventory()
        self.assertEqual({job["id"] for job in inventory["jobs"]}, kept | {review_id})
        self.assertEqual(project_file.read_bytes(), saved_project)
        self.assertEqual(finished.read_bytes(), b"media")
        server.pending.clear()
        restored = server.inventory()
        self.assertEqual({job["id"] for job in restored["jobs"]}, {review_id})
        by_id = {p["id"]: p for p in restored["projects"]}
        self.assertEqual(set(by_id), {draft, review_id})
        self.assertEqual(by_id[draft]["characters"], len(project["roles"]))
        self.assertEqual(by_id[draft]["lines"], len(project["cues"]))

    def test_work_finishing_after_clear_stays_in_activity(self):
        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(server, "executor", pool):
            started, finish = threading.Event(), threading.Event()
            def work(report):
                started.set()
                finish.wait(5)
                report("Complete")
                return {"message": "Done"}

            server.pending["finished"] = {"id": "finished", "status": "ready"}
            key = server.job(work, "Working")["job"]
            try:
                self.assertTrue(started.wait(5))
                self.assertEqual(self.clear(), 1)
                self.assertEqual(server.pending[key]["status"], "working")
            finally:
                finish.set()
            pool.submit(lambda: None).result(timeout=5)
            self.assertEqual(server.pending[key]["status"], "ready")
            self.assertEqual(self.clear(), 1)
            self.assertEqual(server.inventory()["jobs"], [])
