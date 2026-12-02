"""Send a real microphone WAV to the local server and save its reply as a playable WAV."""
import argparse
import http.client
import os
import wave
from pathlib import Path

from app import MAX_UPLOAD, ROOT, load_env, valid_wav

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("reply", type=Path)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    load_env(ROOT / ".env")
    token = os.environ.get("DEVICE_TOKEN")
    if not token:
        parser.error("请先运行 init")
    if args.reply.exists():
        parser.error("输出文件已存在，请选择新文件名")
    with args.recording.open("rb") as stream:
        audio = stream.read(MAX_UPLOAD + 1)
    if len(audio) > MAX_UPLOAD or not valid_wav(audio):
        parser.error("需要 8 秒以内的 16 kHz 单声道 PCM16 WAV")
    conn = http.client.HTTPConnection("127.0.0.1", args.port, timeout=70)
    try:
        conn.request("POST", "/api/turn", body=audio, headers={
            "Content-Type": "audio/wav", "Authorization": "Bearer " + token})
        response = conn.getresponse()
        if response.status != 200:
            raise SystemExit(f"HTTP {response.status}: " + response.read(256).decode(errors="replace"))
        pcm = response.read(960001)
        if (response.getheader("Content-Type") != "audio/pcm" or not pcm
                or len(pcm) > 960000 or len(pcm) % 2):
            raise SystemExit("服务返回了无效音频")
    finally:
        conn.close()
    with args.reply.open("xb") as dest:
        with wave.open(dest, "wb") as writer:
            writer.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            writer.writeframes(pcm)
    print(f"已保存 {len(pcm) / 32000:.1f} 秒的回复音频。")
