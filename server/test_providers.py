"""Provider contracts exercised without network access or real credentials."""

import base64
import io
import os
import unittest
import wave
from unittest.mock import patch
from urllib.error import URLError

import providers


def make_wav(pcm, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        f.writeframes(pcm)
    return out.getvalue()


def message(value):
    return {"choices": [{"message": {"content": value}}]}


class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.settings = dict(llm_base_url=providers.BEIJING_BASE, llm_model="qwen-plus",
                             persona="讲故事", tts_model="speech-2.8-hd", tts_voice="female-shaonv")
        self.keys = {"DASHSCOPE_API_KEY": "asr-test", "LLM_API_KEY": "llm-test",
                     "MINIMAX_API_KEY": "tts-test"}
        self.pcm = b"\x02\x01\x04\x03" * 10
        self.wav = make_wav(self.pcm)
        env = patch.dict(os.environ, {"LLM_ALLOWED_BASE_URLS": providers.BEIJING_BASE,
                                      "DASHSCOPE_WORKSPACE_ID": ""})
        env.start()
        self.addCleanup(env.stop)

    @patch("providers._post")
    def test_device_audio_round_trip(self, post):
        post.side_effect = [message("你好"), message("嗨"), {
            "base_resp": {"status_code": 0}, "data": {"audio": self.wav.hex()},
        }]
        self.assertEqual(providers.run_turn(self.wav, self.settings, self.keys), self.pcm)
        asr, llm, tts = [call.args for call in post.call_args_list]
        uri = asr[3]["messages"][0]["content"][0]["input_audio"]["data"]
        self.assertEqual(uri, "data:audio/wav;base64," + base64.b64encode(self.wav).decode())
        self.assertEqual([req[2] for req in (asr, llm, tts)], ["asr-test", "llm-test", "tts-test"])
        self.assertIn(self.settings["persona"], llm[3]["messages"][0]["content"])
        self.assertEqual(llm[3]["messages"][1], {"role": "user", "content": "你好"})
        self.assertEqual(tts[3]["text"], "嗨")
        self.assertEqual(tts[3]["voice_setting"]["voice_id"], self.settings["tts_voice"])
        self.assertEqual(tts[3]["audio_setting"], {"format": "wav", "sample_rate": 16000, "channel": 1})

    @patch("providers._post")
    def test_asr_workspace_is_limited_to_a_provider_subdomain(self, post):
        with patch.dict(os.environ, DASHSCOPE_WORKSPACE_ID="ws-example-123"):
            post.return_value = message("")
            with self.assertRaises(providers.NoSpeech):
                providers.run_turn(self.wav, self.settings, self.keys)
        self.assertEqual(post.call_args.args[1],
                         "https://ws-example-123.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions")
        post.reset_mock()
        for invalid in ["a.b", "ws/path", "-test", "a" * 64, "test@", "bad:443"]:
            with self.subTest(workspace=invalid), patch.dict(os.environ, DASHSCOPE_WORKSPACE_ID=invalid):
                with self.assertRaisesRegex(providers.ProviderError, "^asr$"):
                    providers.run_turn(self.wav, self.settings, self.keys)
        post.assert_not_called()

    @patch("providers._post")
    def test_no_speech_stops_before_chat(self, post):
        post.return_value = message("  ")
        with self.assertRaises(providers.NoSpeech):
            providers.run_turn(self.wav, self.settings, self.keys)
        self.assertEqual(post.call_count, 1)

    @patch("providers._post")
    def test_wrong_audio_never_leaves_the_server(self, post):
        for audio in (self.wav[:-2], make_wav(b""), make_wav(self.pcm, 8000)):
            with self.subTest(length=len(audio)), self.assertRaises(ValueError):
                providers.run_turn(audio, self.settings, self.keys)
        post.assert_not_called()

    @patch("providers._post")
    def test_rejects_unapproved_endpoint(self, post):
        self.settings["llm_base_url"] = "https://unconfigured.example/v1"
        with self.assertRaisesRegex(providers.ProviderError, "^llm$"):
            providers.run_turn(self.wav, self.settings, self.keys)
        post.assert_not_called()

    @patch("providers._post")
    def test_tts_failures_keep_audio_and_messages_private(self, post):
        for status, payload in [(1, self.wav.hex()), (0, "malformed"),
                                (0, make_wav(self.pcm, 24000).hex()), (0, "")]:
            post.side_effect = [message("你好"), message("嗨"), {
                "base_resp": {"status_code": status, "status_msg": "private"},
                "data": {"audio": payload},
            }]
            with self.subTest(status=status, length=len(payload)), self.assertRaisesRegex(
                    providers.ProviderError, "^tts$"):
                providers.run_turn(self.wav, self.settings, self.keys)

    @patch("providers.build_opener")
    def test_http_limits_and_connection_failure(self, opener):
        values = (b"[]", b'{"oversize": 1}', b"invalid")
        for data in values:
            opener.return_value.open.return_value = io.BytesIO(data)
            with self.subTest(data=data), self.assertRaisesRegex(providers.ProviderError, "^llm$"):
                providers._post("llm", providers.BEIJING_BASE, "test", {}, limit=8)
        opener.return_value.open.side_effect = URLError("transport details")
        with self.assertRaisesRegex(providers.ProviderError, "^tts$"):
            providers._post("tts", providers.TTS_URL, "test", {})


if __name__ == "__main__":
    unittest.main()
