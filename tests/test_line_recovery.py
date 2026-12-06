import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

from studio import server
from studio.project import cue, load, project_dir, role, save, uid


class LineRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, DUBSTUDIO_LIBRARY=folder))
        self.enterContext(patch.object(server, "editor_writes", {}))
        self.key = uid()
        self.first, self.second = role("Mara"), role("Kit")
        self.line = cue(1, 2, "Original", self.first["id"], True)
        self.line.update(timelineSlot=1, reviewReason="Check speaker.")
        project_dir(self.key).mkdir()
        save(dict(id=self.key, duration=3, guide=1, backing=0,
                  roles=[self.first, self.second], cues=[self.line],
                  importReview={"step":"lines"}, revision=0))

    def recover(self, *edits, write_id=None):
        return server.recover_line_edits(dict(project=self.key, edits=list(edits), writeId=write_id))

    def test_concurrent_window_preserves_newer_field_and_recovers_other_fields(self):
        other = load(self.key)
        other["cues"][0]["text"] = "Newer text"
        server.safe_save(other)
        edits = [
            [self.line["id"], "text", "Original", "Conflicting text"],
            [self.line["id"], "role", self.first["id"], self.second["id"]],
            [self.line["id"], "review", True, False],
        ]
        self.assertEqual(self.recover(*edits)["changed"], 2)
        saved = load(self.key)
        updated = saved["cues"][0]
        self.assertEqual(updated["role"], self.second["id"])
        self.assertEqual(updated["text"], "Newer text")
        self.assertFalse(updated["review"])
        for key in ("start", "end", "id", "active", "takes"):
            self.assertEqual(updated[key], self.line[key])
        self.assertNotIn("timelineSlot", updated)
        self.assertNotIn("reviewReason", updated)
        self.assertEqual(saved["roles"], [self.first, self.second])
        self.assertEqual(saved["importReview"], {"step":"lines"})
        self.assertEqual(self.recover(*edits)["revision"], saved["revision"])

    def test_intermediate_value_only_recovers_when_written_by_same_inflight_save(self):
        write_id = str(uuid.uuid4())
        draft = load(self.key)
        draft["cues"][0]["text"] = "Intermediate"
        server.safe_save(draft, write_id)
        change = [self.line["id"], "text", "Original", "Final", "Intermediate"]
        self.assertEqual(self.recover(change, write_id=str(uuid.uuid4()))["changed"], 0)
        self.assertEqual(self.recover(change, write_id=write_id)["changed"], 1)
        self.assertEqual(load(self.key)["cues"][0]["text"], "Final")

    def test_atomic_validation_and_removed_roles(self):
        edit = [self.line["id"], "text", "Original", "Edited"]
        with self.assertRaises(ValueError):
            self.recover(edit, [self.line["id"], "review", True, "false"])
        self.assertEqual(load(self.key)["cues"][0]["text"], "Original")
        self.assertEqual(self.recover([self.line["id"], "role", self.first["id"], uid()])["changed"], 0)
