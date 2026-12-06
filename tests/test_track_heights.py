from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from studio import server
from studio.project import uid


class LocalTrackHeightsTests(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(server, "APP", Path(home)))
        self.project = uid()
        self.path = server.track_heights_path(self.project)

    def update(self, key, height):
        server.update_track_height(dict(project=self.project, track=key, height=height))

    def test_merge_concurrent_changes_and_reset_only_one_track(self):
        self.assertEqual(server.read_track_heights(self.path), {})
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(self.update, ["role:a", "stem:guide", "role:b"], [114, 61, 90]))
        self.update("role:a", None)
        self.assertEqual(server.read_track_heights(self.path), {"stem:guide":61, "role:b":90})
        self.assertEqual(server.read_track_heights(server.track_heights_path(uid())), {})
        self.update("role:b", None)
        self.update("stem:guide", None)
        self.assertFalse(self.path.exists())

    def test_invalid_or_old_settings_do_not_block_opening_the_timeline(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("incomplete")
        self.assertEqual(server.read_track_heights(self.path), {})
        self.update("role:c", 44)
        for invalid in (True, "45", 80000, 0):
            with self.assertRaises(ValueError):
                self.update("role:c", invalid)
        with self.assertRaises(ValueError):
            server.track_heights_path("../outside")
        self.assertEqual(server.read_track_heights(self.path), {"role:c":44})

    def test_project_response_releases_save_lock_after_reading_both_files(self):
        lock = Lock()

        def read_project(key):
            self.assertTrue(lock.locked())
            self.assertEqual(key, self.project)
            return {"id": key}

        def read_heights(path):
            self.assertTrue(lock.locked())
            self.assertEqual(path, self.path)
            return {"stem:guide": 64}

        def response(project):
            self.assertFalse(lock.locked())
            return project

        request = SimpleNamespace(route=lambda: ("api/project", {"id": [self.project]}), reply=response)
        with (
            patch.object(server, "lock", lock),
            patch.object(server, "load", read_project),
            patch.object(server, "read_track_heights", read_heights),
        ):
            self.assertEqual(
                server.Handler.do_GET(request),
                {"id": self.project, "trackHeights": {"stem:guide": 64}},
            )
