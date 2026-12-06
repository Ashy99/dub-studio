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
