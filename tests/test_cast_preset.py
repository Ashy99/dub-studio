import os
import tempfile
import unittest
from unittest.mock import patch

from studio.game_cast import fit, load_mapping, save_mapping
from studio.project import cue, role, uid


def project(duration):
    roles = [role("Left"), role("Right"), role("Both")]
    return {
        "id": uid(),
        "title": "Duet",
        "duration": duration,
        "sourceStart": 0,
        "roles": roles,
        "cues": [cue(1, 2, "Together", roles[2]["id"])],
    }


class CastPresetTests(unittest.TestCase):
    def test_repeat_import_reuses_cast_after_container_and_review_marker_drift(self):
        with (
            tempfile.TemporaryDirectory() as library,
            patch.dict(os.environ, DUBSTUDIO_LIBRARY=library),
        ):
            first = project(4.134)
            left, right, group = [r["id"] for r in first["roles"]]
            save_mapping(first, {group: [left, right]})

            fresh = project(4.188)
            left, right, group = [r["id"] for r in fresh["roles"]]
            fresh["sourceStart"] = 0.0
            fresh["cues"].append(cue(2, 3, "", group, review=True))
            roles, lines, _ = fit(fresh)
            self.assertEqual([r["id"] for r in roles], [left, right])
            self.assertEqual([line["role"] for line in lines], [left, right])

            fresh["sourceStart"] = 1.0
            self.assertEqual(load_mapping(fresh), {})
            fresh["sourceStart"] = 0
            fresh["cues"][0]["role"] = left
            self.assertEqual(load_mapping(fresh), {})
