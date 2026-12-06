import os
import tempfile
import unittest
from unittest.mock import patch

from studio import server
from studio.project import cue, load, project_dir, role, save, uid


class EmptyTimelineTests(unittest.TestCase):
    def test_delete_last_track_and_reload(self):
        library = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=library))
        voice = role("Narrator")
        line = cue(0, 1, "Hello", voice["id"])
        project = {
            "id": uid(),
            "title": "Scene",
            "duration": 1,
            "roles": [voice],
            "cues": [line],
            "guide": 0,
            "backing": 1,
        }
        project_dir(project["id"]).mkdir()
        save(project)

        project["roles"] = []
        with self.assertRaisesRegex(ValueError, "Invalid cue"):
            server.safe_save(project)
        self.assertEqual(load(project["id"])["roles"], [voice])

        project["cues"] = []
        server.safe_save(project)
        restored = load(project["id"])
        self.assertEqual(restored["roles"], [])
        self.assertEqual(restored["cues"], [])
        self.assertEqual(restored["revision"], 1)

        cast = server.handle_api("game-cast", {"id": project["id"]}, {})
        self.assertFalse(cast["fits"])
        self.assertEqual(cast["targets"], [])
        self.assertEqual(
            server.install_project(restored, self.fail)["status"], "attention"
        )

        with (
            patch("studio.cast.shutil.which", side_effect=AssertionError),
            self.assertRaisesRegex(ValueError, "no lines to assign"),
        ):
            server.handle_api("cast", {"id": project["id"]}, {})
