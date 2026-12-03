import http.client
import io
import json
from contextlib import closing
import os
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import agent
import app
import console
import roster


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
        with patch.dict(os.environ, keys, clear=True), patch.object(app.providers, "run_agent_turn", return_value=(bytes(320), agent.Turn("你好", "你好呀"))) as mocked:
            status, mime, body = self.submit(recording())
            self.assertEqual((status, mime, body), (200, "audio/pcm", bytes(320)))
            wav, settings, supplied = mocked.call_args.args
            self.assertEqual(wav, recording())
            self.assertEqual(supplied, keys)
            self.assertEqual(settings["llm_model"], "qwen-plus")
            self.assertEqual(self.submit(wav, "wrong")[0], 401)
            self.assertEqual(self.submit(wav[:-2])[0], 400)
            self.assertEqual(mocked.call_count, 1)

    def test_two_devices_nfc_voice_growth_and_light(self):
        path = self.httpd.db_path
        with closing(console._connect(path)) as db, db:
            db.execute("UPDATE templates SET world='远星港', light=1, blocked='停用词'")
            db.execute("UPDATE dolls SET e=49")
            second = roster.new_device(db, "第二只", 1)

        def api(method, route, token, data=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=4)
            try:
                conn.request(method, route, json.dumps(data) if data else None, headers={
                    "Authorization": "Bearer " + token, "Content-Type":"application/json"})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()

        event = {"event_id":"port-1", "memory":"在第七码头捡到贝壳"}
        self.assertEqual(api("POST", "/api/nfc-memory", "wrong", event)[0], 401)
        for _ in range(2):
            self.assertEqual(api("POST", "/api/nfc-memory", self.token, event)[0], 200)
        prompts, spoken = [], []
        transcript = "以后可以多主动和我聊聊吗"
        def cloud(stage, url, key, payload, *args):
            if stage == "asr":
                value = transcript
            elif stage == "llm":
                prompts.append(payload["messages"])
                value = json.dumps({"reply":"我们聊聊星港吧。", "signal":"E"})
            else:
                spoken.append(payload["text"])
                return {"base_resp":{"status_code":0}, "data":{"audio":recording().hex()}}
            return {"choices":[{"message":{"content":value}}]}
        keys = {name:"test-key" for name in app.CLOUD_KEYS}
        with patch.dict(os.environ, keys, clear=True), patch.object(app.providers, "_post", side_effect=cloud):
            for _ in range(4):
                self.assertEqual(self.submit(recording())[0], 200)
            self.assertIn("ESTJ", prompts[-1][0]["content"])
            self.assertIn("ISTJ", prompts[0][0]["content"])
            self.assertTrue(any("贝壳" in m["content"] for m in prompts[0]))
            self.assertEqual(self.submit(recording(), second)[0], 200)
            self.assertEqual(len(prompts[-1]), 2)
            transcript = "打开小灯"
            self.assertEqual(self.submit(recording())[0], 200)
            self.assertEqual(api("GET", "/api/skills/light", self.token), (200, {"on":True}))
            self.assertEqual(api("GET", "/api/skills/light", second), (200, {"on":None}))
            transcript = "停用词"
            self.assertEqual(self.submit(recording())[0], 200)
            self.assertEqual(len(prompts), 5)
            self.assertEqual(spoken[-1], "我们换个话题聊聊吧。")
        with closing(console._connect(path)) as db:
            self.assertEqual(db.execute("SELECT turns FROM dolls ORDER BY id").fetchall()[0][0], 5)
        def failed_tts(stage, *args):
            if stage == "tts":
                raise app.providers.ProviderError("tts")
            return cloud(stage, *args)
        transcript = "请记住这句话"
        with patch.dict(os.environ, keys, clear=True), patch.object(app.providers, "_post", side_effect=failed_tts):
            self.assertEqual(self.submit(recording())[0], 502)
        with closing(console._connect(path)) as db:
            self.assertFalse(roster.profile(db, 1)["memories"]["long"])

    def test_configuration_is_checked_before_cloud_call(self):
        keys = {name: "test-value" for name in app.CLOUD_KEYS}
        with patch.object(app.providers, "run_agent_turn") as mocked:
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
