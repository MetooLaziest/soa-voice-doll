import http.client
import io
import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import app
import console


def recording():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as writer:
        writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        writer.writeframes(bytes(3200))
    return stream.getvalue()


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = Path(tmp.name) / "test.sqlite3"
        console.initialize(db)
        self.token = "test-only-" + "0" * 32
        self.httpd = app.make_server("127.0.0.1", 0, db, self.token)
        self.worker = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.worker.start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def submit(self, body, token=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=4)
        try:
            conn.request("POST", "/api/turn", body, {
                "Content-Type": "audio/wav", "Authorization": "Bearer " + (token or self.token)})
            resp = conn.getresponse()
            return resp.status, resp.getheader("Content-Type"), resp.read()
        finally:
            conn.close()

    def test_firmware_contract(self):
        keys = {name: "test-value" for name in app.CLOUD_KEYS}
        with patch.dict(os.environ, keys, clear=True), patch.object(app.providers, "run_turn", return_value=bytes(320)) as mocked:
            status, mime, body = self.submit(recording())
            self.assertEqual((status, mime, body), (200, "audio/pcm", bytes(320)))
            wav, settings, supplied = mocked.call_args.args
            self.assertEqual(wav, recording())
            self.assertEqual(supplied, keys)
            self.assertEqual(settings["llm_model"], "qwen-plus")
            self.assertEqual(self.submit(wav, "wrong")[0], 401)
            self.assertEqual(self.submit(wav[:-2])[0], 400)
            self.assertEqual(mocked.call_count, 1)

    def test_configuration_is_checked_before_cloud_call(self):
        keys = {name: "test-value" for name in app.CLOUD_KEYS}
        with patch.object(app.providers, "run_turn") as mocked:
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(self.submit(recording())[0], 503)
            with patch.dict(os.environ, dict(keys, LLM_ALLOWED_BASE_URLS="https://unselected.example/v1"), clear=True):
                self.assertEqual(self.submit(recording())[0], 503)
            mocked.assert_not_called()

    def test_init_keeps_existing_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / ".env"
            app.init_env(dest)
            first = dest.read_bytes()
            app.init_env(dest)
            self.assertEqual(first, dest.read_bytes())
            self.assertNotIn(b"GENERATE_ON_INIT", first)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
