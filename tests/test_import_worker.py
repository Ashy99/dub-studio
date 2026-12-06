import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from studio import import_worker


class ImportWorkerTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows sharing violations")
    def test_staging_cleanup_waits_for_the_last_encoder_handle(self):
        with tempfile.TemporaryDirectory() as root:
            with import_worker._staging_directory(root) as stage:
                output = stage / "clip.webm"
                output.write_bytes(b"media")
                reader = output.open("rb")
                release = threading.Timer(0.3, reader.close)
                release.start()
                self.addCleanup(release.join)
            self.assertFalse(stage.exists())

    def test_stop_terminates_encoder_descendants_and_spares_another_job(self):
        # A media worker launching an encoder mirrors yt-dlp, Codex and Sherpa.
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            gate = root / "start"
            ready = root / "encoding"
            survivor = root / "finished"
            child = (
                "import pathlib, time, sys; "
                "pathlib.Path(sys.argv[1]).touch(); time.sleep(1); "
                "pathlib.Path(sys.argv[2]).touch()"
            )
            worker = (
                "import pathlib, subprocess, sys, time\n"
                "while not pathlib.Path(sys.argv[1]).exists(): time.sleep(.01)\n"
                "subprocess.run([sys.executable, '-c', *sys.argv[2:]], check=True)"
            )
            outsider = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"]
            )
            try:
                command = [
                    sys.executable,
                    "-c",
                    worker,
                    str(gate),
                    child,
                    str(ready),
                    str(survivor),
                ]
                with import_worker._process_tree(
                    command, dict(os.environ), gate
                ) as proc:
                    deadline = time.monotonic() + 8
                    while not ready.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertTrue(ready.exists())
                self.assertIsNotNone(proc.returncode)
                time.sleep(1.1)
                self.assertFalse(survivor.exists())
                self.assertIsNone(outsider.poll())
            finally:
                outsider.kill()
                outsider.wait()

    def test_cancel_before_start_creates_no_staging(self):
        cancel = threading.Event()
        cancel.set()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.dict(os.environ, DUBSTUDIO_LIBRARY=folder),
        ):
            with self.assertRaises(import_worker.ImportCancelled):
                with import_worker.prepared_import(
                    {}, "1" * 32, lambda _: None, cancel
                ):
                    self.fail("Cancelled import published a project")
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_resumed_import_only_encodes_the_saved_snapshot(self):
        project = {"id": "5" * 32, "revision": 3}
        with tempfile.TemporaryDirectory() as folder:
            stage = Path(folder)
            (stage / "start").touch()
            (stage / "request.json").write_text(
                json.dumps(
                    {
                        "options": {
                            "install": True,
                            "nameVoices": True,
                            "reviewTrackNames": True,
                        },
                        "key": project["id"],
                        "savedProject": project,
                        "gameStage": folder,
                        "stagingError": None,
                    }
                ),
                encoding="utf8",
            )
            with (
                patch("studio.prepare.prepare") as prepare,
                patch("studio.server.name_draft_voices") as naming,
                patch("studio.server.wants_track_review") as review,
                patch(
                    "studio.server.stage_game_import", return_value={"installed": True}
                ) as encode,
            ):
                self.assertEqual(import_worker.worker_main(stage), 0)
            prepare.assert_not_called()
            naming.assert_not_called()
            review.assert_not_called()
            self.assertEqual(encode.call_args.args[0], project)
            self.assertEqual(encode.call_args.args[2], stage)
            self.assertTrue(
                json.loads((stage / "result.json").read_bytes())["game"]["installed"]
            )
