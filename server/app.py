"""HTTP bridge between a push-to-talk ESP32 and the three cloud APIs."""
import argparse
import getpass
from contextlib import closing
import json
import os
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

if __package__:
    from . import console, providers, roster
else:
    import console
    import providers
    import roster


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_RATE = 16000
MAX_FRAMES = 8 * SAMPLE_RATE
MAX_UPLOAD = MAX_FRAMES * 2 + 4096
CLOUD_KEYS = ("DASHSCOPE_API_KEY", "LLM_API_KEY", "MINIMAX_API_KEY")


def init_env(path):
    """Never overwrite local credentials on a repeated deployment."""
    template = (ROOT / ".env.example").read_text(encoding="utf-8")
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return
    with os.fdopen(fd, "w", encoding="utf-8") as output:
        output.write(template.replace("GENERATE_ON_INIT", secrets.token_urlsafe(32)))


def load_env(path):
    # The example uses literal KEY=value lines; process environment takes precedence.
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            value = line.strip()
            if value and not value.startswith("#"):
                key, sep, content = value.partition("=")
                if not sep or not key.isidentifier():
                    raise ValueError(".env 中需要使用 KEY=value")
                os.environ.setdefault(key, content.strip())


def valid_wav(body):
    if len(body) < 44 or body[:4] != b"RIFF" or body[8:12] != b"WAVE":
        return False
    if int.from_bytes(body[4:8], "little") + 8 != len(body):
        return False
    try:
        providers.wave_pcm(body, 8)
        return True
    except ValueError:
        return False


class Handler(BaseHTTPRequestHandler):
    server_version = "SOAVoiceDoll/1"
    timeout = 12

    def log_message(self, fmt, *args):
        # Paths, headers and provider messages can contain personal information.
        pass

    def reply(self, code, content_type, body):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def status(self, code, message):
        self.reply(code, "application/json", json.dumps({"status": message}).encode())

    def doll_id(self):
        with closing(console._connect(self.server.db_path)) as db:
            return roster.device_id(db, self.headers.get("Authorization", ""), self.server.authorization)

    def do_GET(self):
        if self.path == "/healthz":
            self.status(200, "ok")
        elif self.path == "/api/skills/light":
            doll_id = self.doll_id()
            if not doll_id:
                return self.status(401, "invalid_device_token")
            with closing(console._connect(self.server.db_path)) as db:
                row = db.execute("SELECT t.light,l.enabled FROM dolls d JOIN templates t ON t.id=d.template_id "
                                 "LEFT JOIN light_state l ON l.doll_id=d.id WHERE d.id=?", (doll_id,)).fetchone()
            if not row["light"]:
                return self.status(403, "skill_disabled")
            state = row["enabled"]
            self.reply(200, "application/json", json.dumps({"on": None if state is None else bool(state)}).encode())
        elif not console.handle_web(self, self.server.db_path):
            self.status(404, "not_found")

    def do_POST(self):
        if self.path not in ("/api/turn", "/api/nfc-memory"):
            if not console.handle_web(self, self.server.db_path):
                self.status(404, "not_found")
            return
        doll_id = self.doll_id()
        if not doll_id:
            self.status(401, "invalid_device_token")
            return
        if self.path == "/api/nfc-memory":
            if self.headers.get_content_type() != "application/json":
                return self.status(415, "expected_json")
            sizes = self.headers.get_all("Content-Length", [])
            if (len(sizes) != 1 or not sizes[0].isascii() or not sizes[0].isdigit()
                    or len(sizes[0]) > 4 or not 0 < int(sizes[0]) <= 4096 or self.headers.get("Transfer-Encoding")):
                return self.status(400, "invalid_length")
            try:
                data = json.loads(self.rfile.read(int(sizes[0])))
                if not isinstance(data, dict):
                    raise ValueError()
                with closing(console._connect(self.server.db_path)) as db, db:
                    db.execute("BEGIN IMMEDIATE")
                    roster.add_nfc(db, doll_id, data.get("event_id"), data.get("memory"))
            except (ValueError, RecursionError):
                return self.status(400, "invalid_event")
            return self.status(200, "ok")
        if self.headers.get_content_type() != "audio/wav":
            self.status(415, "expected_audio_wav")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit() or len(lengths[0]) > 9 or self.headers.get("Transfer-Encoding"):
            self.status(400, "expected_content_length")
            return
        length = int(lengths[0])
        if not 44 <= length <= MAX_UPLOAD:
            self.status(413, "wrong_length")
            return
        if not self.server.turn_slot.acquire(blocking=False):
            self.status(429, "device_busy")
            return
        try:
            body = self.rfile.read(length)
            if len(body) != length or not valid_wav(body):
                self.status(400, "expected_16khz_mono_pcm16_wav")
                return
            with closing(console._connect(self.server.db_path)) as db:
                settings = roster.profile(db, doll_id)
            base = settings["llm_base_url"].rstrip("/")
            keys = {key: os.environ.get(key, "").strip() for key in CLOUD_KEYS}
            if base not in providers.allowed_llm_bases() or not all(keys.values()):
                self.status(503, "check_server_config")
                return
            try:
                pcm, result = providers.run_agent_turn(body, settings, keys)
            except providers.NoSpeech:
                self.status(422, "no_speech")
                return
            except providers.ProviderError as err:
                stage = getattr(err, "stage", "")
                self.status(502, stage + "_failed" if stage in {"asr", "llm", "tts"} else "provider_failed")
                return
            with closing(console._connect(self.server.db_path)) as db, db:
                if not roster.finish_turn(db, settings, result):
                    return self.status(409, "profile_changed")
            self.reply(200, "audio/pcm", pcm)
        finally:
            self.server.turn_slot.release()


def make_server(host, port, db_path, device_token):
    if len(device_token) < 32 or not device_token.isascii() or not device_token.isprintable():
        raise ValueError("DEVICE_TOKEN 需要至少 32 位可打印 ASCII 字符。运行 init 可自动生成。")
    server = ThreadingHTTPServer((host, port), Handler)
    server.db_path = db_path
    server.authorization = "Bearer " + device_token
    # This reference build supports one paid turn in flight across registered toys.
    server.turn_slot = threading.BoundedSemaphore(1)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="创建私有配置文件和数据库")
    acct = sub.add_parser("create-account", help="交互式创建后台账号")
    acct.add_argument("role", choices=["admin", "developer"])
    acct.add_argument("username")
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    os.umask(0o077)
    env_path = ROOT / ".env"
    if args.command == "init":
        init_env(env_path)
    load_env(env_path)
    data = ROOT / "data"
    data.mkdir(exist_ok=True, mode=0o700)
    db_path = data / "doll.sqlite3"
    console.initialize(db_path)
    if args.command == "init":
        print("配置与数据库已就绪，已有内容会保留。请填写 .env 内的云服务密钥。")
    elif args.command == "create-account":
        pwd = getpass.getpass("新密码: ")
        if pwd != getpass.getpass("再次输入密码: "):
            raise ValueError("两次密码不一致")
        console.create_account(db_path, args.username, args.role, pwd)
        print("账号已创建。")
    else:
        with make_server(args.host, args.port, db_path, os.environ.get("DEVICE_TOKEN", "")) as httpd:
            print(f"Listening on {args.host}:{args.port}", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as e:
        raise SystemExit(str(e))
