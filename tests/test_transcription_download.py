import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.request import Request, urlopen

import soundfile as sf

from studio import analysis, server


class MediumDownloadTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "snapshot"
        self.cache.mkdir()
        self.audio = self.root / "speech.wav"
        sf.write(self.audio, [0.0] * 1600, 16000)
        self.files = {
            "config.json": b'{"lang_ids":[1]}', "model.bin": b"weights",
            "tokenizer.json": b'{"model":{"type":"BPE"}}', "vocabulary.txt": b"sample\n",
        }
        self.snapshot = self.enterContext(patch("huggingface_hub.snapshot_download", return_value=str(self.cache)))
        self.loader = self.enterContext(patch("faster_whisper.WhisperModel"))
        self.loader.return_value.transcribe.return_value = ([], SimpleNamespace(duration=.1, language="en"))

    def complete(self):
        for name, content in self.files.items():
            (self.cache / name).write_bytes(content)

    def test_get_and_post_are_local_only_and_agree_on_partial_and_complete_snapshots(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:
            thread = threading.Thread(target=http.serve_forever)
            thread.start()
            try:
                url = f"http://127.0.0.1:{http.server_port}/{server.TOKEN}/api/transcription-model"
                for expected in (False, True):
                    if expected:
                        self.complete()
                    for data in (None, b"{}"):
                        req = Request(url, data=data, headers={"Content-Type": "application/json"})
                        with urlopen(req, timeout=3) as response:
                            self.assertEqual(json.load(response), {"cached": expected})
            finally:
                http.shutdown()
                thread.join(3)
        self.assertTrue(all(call.kwargs["local_files_only"] for call in self.snapshot.call_args_list))
        self.loader.assert_not_called()

    def test_missing_truncated_metadata_and_lost_cache_never_trigger_network(self):
        self.complete()
        self.assertTrue(server.handle_api("transcription-model", {}, {})["cached"])
        for name in self.files:
            with self.subTest(name=name):
                file = self.cache / name
                file.unlink()
                (self.cache / (name + ".incomplete")).write_bytes(b"partial transfer")
                self.assertIsNone(analysis.cached_transcription_model("medium"))
                with self.assertRaisesRegex(analysis.MediumDownloadRequired, "approve.*Fast"):
                    analysis.transcribe(self.audio, "en", lambda _: None, mode="accurate", windows=[(0,.1)])
                file.write_bytes(self.files[name])
        (self.cache / "tokenizer.json").write_bytes(b'{"model":')
        self.assertIsNone(analysis.cached_transcription_model("medium"))
        with self.assertRaises(analysis.MediumDownloadRequired):
            analysis.transcribe(self.audio, "en", lambda _: None, mode="accurate", allow_medium_download="true")
        self.assertTrue(all(call.kwargs["local_files_only"] for call in self.snapshot.call_args_list))
        self.loader.assert_not_called()

    def test_approved_import_resumes_partial_cache_and_subsequent_decodes_stay_offline(self):
        (self.cache / "model.bin.incomplete").write_bytes(b"partial transfer")
        def fetch(repo, *, local_files_only=False, **kwargs):
            self.assertEqual(repo, "Systran/faster-whisper-medium")
            if not local_files_only:
                self.assertNotIn("force_download", kwargs)
                self.complete()
            return str(self.cache)
        self.snapshot.side_effect = fetch
        analysis.transcribe(self.audio, "en", lambda _: None, mode="accurate", allow_medium_download=True)
        analysis.transcribe(self.audio, "en", lambda _: None, mode="accurate")
        self.assertEqual([c.kwargs.get("local_files_only", False) for c in self.snapshot.call_args_list],
                         [True, False, True])
        for call in self.loader.call_args_list:
            self.assertEqual(call.args, (str(self.cache),))
            self.assertTrue(call.kwargs["local_files_only"])

    def test_one_import_consent_is_excluded_from_cancel_and_fast_worker_options(self):
        with (
            patch.object(server, "APP", self.root),
            patch.object(server, "pending", {}),
            patch.object(server, "import_requests", {}),
            patch.object(server.executor, "submit") as submit,
            patch.object(server, "prepared_import", side_effect=ValueError("stopped before media")) as stage,
            self.assertLogs(server.log, "ERROR"),
        ):
            for mode in ("fast", "accurate"):
                original = {"source": "sample.mp4", "transcriptionMode": mode, "allowMediumDownload": True}
                key = server.prepare_job(original)["job"]
                self.assertNotIn("allowMediumDownload", server.cancel_import(key)["options"])
                server.prepare_job(original)
                submit.call_args.args[0]()
                passed = stage.call_args.args[0]
                self.assertEqual(passed.get("allowMediumDownload"), True if mode == "accurate" else None)
            with self.assertRaisesRegex(ValueError, "whether to allow"):
                server.prepare_job({"allowMediumDownload": "yes"})
