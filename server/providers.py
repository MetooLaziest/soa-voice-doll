"""按一次按键处理一轮语音。ASR、LLM、TTS 接口各自只收到所需数据。"""

import base64
import binascii
import http.client
import io
import json
import os
import re
import struct
import wave
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

if __package__:
    from . import agent
else:
    import agent


BEIJING_BASE = "https://dashscope.aliyuncs.com/compatible-mode/v1"
TTS_URL = "https://api.minimax.cn/v1/t2a_v2"
RATE = 16_000
MAX_RECORD_SECONDS = 8
MAX_REPLY_SECONDS = 30
SOCKET_TIMEOUT = 18
TEXT_RESPONSE_LIMIT = 64 * 1024
# Hex represents each WAV byte with two characters. Allow space for WAV chunks and JSON.
TTS_RESPONSE_LIMIT = 2 * RATE * MAX_REPLY_SECONDS * 2 + 128 * 1024


class ProviderError(Exception):
    """Safe for diagnostics. Never attach upstream payloads, headers or transcripts."""

    def __init__(self, stage):
        self.stage = stage
        super().__init__(stage)


class NoSpeech(ProviderError):
    """ASR accepted the audio and returned an empty transcription."""


def _asr_base():
    # Only substitute a single DNS label under the provider's official Beijing domain.
    workspace = os.environ.get("DASHSCOPE_WORKSPACE_ID", "").strip().lower()
    if not workspace:
        return BEIJING_BASE
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", workspace, re.ASCII):
        raise ProviderError("asr")
    return f"https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"


def allowed_llm_bases():
    """Only the deployment operator can approve destinations for LLM_API_KEY."""
    bases = set()
    for entry in os.environ.get("LLM_ALLOWED_BASE_URLS", BEIJING_BASE).split(","):
        base = entry.strip().rstrip("/")
        try:
            url = urlsplit(base)
            if (url.scheme == "https" and url.hostname and url.port != 0 and url.username is None
                    and url.password is None and not url.query and not url.fragment
                    and not any(c.isspace() or ord(c) < 32 or c == "\\" for c in base)):
                bases.add(base)
        except ValueError:
            continue
    return bases


class _NoRedirect(HTTPRedirectHandler):
    # Never forward an API token to a Location returned by the provider.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post(stage, url, key, payload, limit=TEXT_RESPONSE_LIMIT):
    if not key or any(ord(ch) < 33 or ord(ch) > 126 for ch in key):
        raise ProviderError(stage)
    request = Request(url, data=json.dumps(payload).encode(), headers={
        "Authorization": f"Bearer {key}", "Content-Type": "application/json",
        "Accept": "application/json",
    })
    try:
        with build_opener(_NoRedirect()).open(request, timeout=SOCKET_TIMEOUT) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ProviderError(stage)
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ProviderError(stage)
        return result
    except HTTPError as exc:
        exc.close()
        raise ProviderError(stage) from None
    except (URLError, OSError, http.client.HTTPException, ValueError, RecursionError):
        raise ProviderError(stage) from None


def wave_pcm(audio, seconds):
    """Extract complete mono signed 16-bit little-endian samples from a bounded WAV."""
    if audio[:4] != b"RIFF" or len(audio) != 8 + int.from_bytes(audio[4:8], "little"):
        raise ValueError("invalid WAV size")
    try:
        with wave.open(io.BytesIO(audio), "rb") as wav:
            frames = wav.getnframes()
            if (wav.getnchannels() != 1 or wav.getsampwidth() != 2
                    or wav.getframerate() != RATE or wav.getcomptype() != "NONE"
                    or not 0 < frames <= RATE * seconds):
                raise ValueError("invalid PCM format or duration")
            pcm = wav.readframes(frames)
            if len(pcm) != 2 * frames or wav.readframes(1):
                raise ValueError("incomplete PCM frame")
            return pcm
    except (wave.Error, EOFError, struct.error, OSError, RuntimeError):
        raise ValueError("invalid WAV") from None


def _text(stage, result):
    try:
        content = result["choices"][0]["message"]["content"]
        if not isinstance(content, str):
            raise ProviderError(stage)
        content = content.strip()
        if not content:
            if stage == "asr":
                raise NoSpeech(stage)
            raise ProviderError(stage)
        return content
    except (KeyError, TypeError, IndexError):
        raise ProviderError(stage) from None


def transcribe(wav_bytes, secrets):
    """校验 WAV，转写为本轮文本，不保存录音。"""
    wave_pcm(wav_bytes, MAX_RECORD_SECONDS)
    # Send a data URI so the ASR service can transcribe without a public upload or storage URL.
    audio_uri = "data:audio/wav;base64," + base64.b64encode(wav_bytes).decode("ascii")
    asr = _post("asr", _asr_base() + "/chat/completions", secrets.get("DASHSCOPE_API_KEY"), {
        "model": "qwen3-asr-flash", "stream": False,
        "messages": [{"role": "user", "content": [
            {"type": "input_audio", "input_audio": {"data": audio_uri}},
        ]}],
    })
    return _text("asr", asr)


def generate(messages, settings, secrets):
    base = settings["llm_base_url"].strip().rstrip("/")
    if base not in allowed_llm_bases():
        raise ProviderError("llm")
    llm = _post("llm", base + "/chat/completions", secrets.get("LLM_API_KEY"), {
        "model": settings["llm_model"], "stream": False, "max_tokens": 256, "messages": messages,
    })
    return _text("llm", llm)


def synthesize(answer, settings, secrets):
    speech = _post("tts", TTS_URL, secrets.get("MINIMAX_API_KEY"), {
        "model": settings["tts_model"], "text": answer, "stream": False,
        "voice_setting": {"voice_id": settings["tts_voice"]},
        "audio_setting": {"format": "wav", "sample_rate": RATE, "channel": 1},
        "output_format": "hex",
    }, TTS_RESPONSE_LIMIT)
    try:
        if speech["base_resp"]["status_code"] != 0:
            raise ProviderError("tts")
        audio = binascii.unhexlify(speech["data"]["audio"])
        return wave_pcm(audio, MAX_REPLY_SECONDS)
    except (KeyError, TypeError, ValueError):
        raise ProviderError("tts") from None

def run_agent_turn(wav_bytes, settings, secrets):
    if settings["llm_base_url"].rstrip("/") not in allowed_llm_bases():
        raise ProviderError("llm")
    transcript = transcribe(wav_bytes, secrets)
    try:
        result = agent.decide(settings, transcript, lambda msgs: generate(msgs, settings, secrets))
    except (ValueError, RecursionError):
        raise ProviderError("llm") from None
    return synthesize(result.answer, settings, secrets), result


def run_turn(wav_bytes, settings, secrets):
    """Legacy stateless adapter for integrations which supply a settings dictionary."""
    if settings["llm_base_url"].rstrip("/") not in allowed_llm_bases():
        raise ProviderError("llm")
    transcript = transcribe(wav_bytes, secrets)
    answer = generate([{"role": "system", "content": settings["persona"] +
                        "\n用适合扬声器朗读的一两句话回答，尽量在60个汉字以内。"},
                       {"role": "user", "content": transcript}], settings, secrets)
    return synthesize(answer, settings, secrets)
