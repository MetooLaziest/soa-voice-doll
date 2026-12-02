"""管理端。设备端只读取 settings，本模块负责账号、会话与表单。"""
import hashlib
import hmac
import html
import os
import re
import secrets
import sqlite3
import ssl
import time
from contextlib import closing
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from urllib.parse import parse_qs

if __package__:
    from .providers import allowed_llm_bases
else:
    from providers import allowed_llm_bases


SESSION_TTL = 8 * 3600
LOGIN_WINDOW = 15 * 60
MAX_ATTEMPTS = 10
FIELDS = {
    "llm_base_url": "LLM 接口地址",
    "llm_model": "LLM 模型 ID",
    "persona": "玩偶人格",
    "tts_model": "MiniMax 语音模型 ID",
    "tts_voice": "MiniMax 音色 ID",
}


def _connect(db_path):
    db = sqlite3.connect(db_path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def initialize(db_path):
    sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
    with closing(_connect(db_path)) as db:
        db.executescript(sql)


def _digest(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1,
                          dklen=32, maxmem=64 * 1024**2)


def create_account(db_path, username, role, password):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", username):
        raise ValueError("用户名需为 3–64 个英文字母、数字、下划线、点或连字符。")
    if role not in ("admin", "developer"):
        raise ValueError("角色必须为 admin 或 developer。")
    if not 12 <= len(password) <= 256:
        raise ValueError("密码长度需为 12–256 个字符。")
    salt = secrets.token_bytes(16)
    digest = _digest(password, salt)
    try:
        with closing(_connect(db_path)) as db, db:
            db.execute("INSERT INTO accounts(username,role,salt,password_hash) VALUES(?,?,?,?)",
                       (username, role, salt, digest))
    except sqlite3.IntegrityError as error:
        raise ValueError("用户名已存在。") from error


def get_settings(db_path):
    with closing(_connect(db_path)) as db:
        row = db.execute("SELECT llm_base_url,llm_model,persona,tts_model,tts_voice "
                         "FROM settings WHERE id=1").fetchone()
        return dict(row)


def _validated(settings):
    values = {key: settings.get(key, "").strip() for key in FIELDS}
    values["llm_base_url"] = values["llm_base_url"].rstrip("/")
    if values["llm_base_url"] not in allowed_llm_bases():
        raise ValueError("该 LLM 地址尚未列入服务端允许列表。")
    if not 1 <= len(values["persona"]) <= 4000:
        raise ValueError("请输入 1–4000 个字符的人格描述。")
    for name in ("llm_model", "tts_model", "tts_voice"):
        value = values[name]
        if not 1 <= len(value) <= 160 or not value.isprintable():
            raise ValueError(f"{FIELDS[name]}需为 1–160 个可打印字符。")
    return values


def _cookies(handler):
    jar = SimpleCookie()
    try:
        jar.load(handler.headers.get("Cookie", ""))
    except CookieError:
        return {}
    return {name: morsel.value for name, morsel in jar.items()}


def _cookie(handler, name, token, age):
    secure = isinstance(handler.connection, ssl.SSLSocket) or os.environ.get("ADMIN_COOKIE_SECURE") == "1"
    value = f"{name}={token}; Path=/admin; Max-Age={age}; HttpOnly; SameSite=Strict"
    return value + ("; Secure" if secure else "")


def _form(handler):
    if handler.headers.get_content_type() != "application/x-www-form-urlencoded":
        raise ValueError("仅接受网页表单。")
    try:
        size = int(handler.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536:
            raise ValueError()
        body = handler.rfile.read(size).decode("utf-8")
        pairs = parse_qs(body, keep_blank_values=True, strict_parsing=True,
                         max_num_fields=12, errors="strict")
        if any(len(entries) != 1 for entries in pairs.values()):
            raise ValueError()
    except (UnicodeError, ValueError):
        raise ValueError("表单内容或大小无效。") from None
    return {key: entries[0] for key, entries in pairs.items()}


def _token_hash(value):
    return hashlib.sha256(value.encode()).digest()


def _matches(left, right):
    return bool(left and right and hmac.compare_digest(left.encode(), right.encode()))


def _reply(handler, status, body="", *, cookies=(), redirect=False):
    handler.send_response(status)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; "
                        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
    for cookie in cookies:
        handler.send_header("Set-Cookie", cookie)
    if redirect:
        handler.send_header("Location", "/admin")
    encoded = body.encode()
    handler.send_header("Content-Type", "text/html; charset=utf-8")
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    if encoded:
        handler.wfile.write(encoded)
    return True


def _page(title, content):
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · SOA 对话玩偶</title><style>
*{{box-sizing:border-box}}body{{font:16px/1.6 system-ui,sans-serif;color:#243330;background:#f1f4ef;margin:0}}
main{{width:min(100%,46rem);margin:4vh auto;padding:clamp(1rem,4vw,2.5rem);background:white;border-radius:1rem}}
h1{{font-size:1.65rem}}label{{display:block;font-weight:650;margin:1.2rem 0 .35rem}}
input,textarea,select,button{{font:inherit;border:1px solid #8e9f97;border-radius:.45rem;padding:.55rem .7rem}}
input,textarea,select{{width:100%;color:inherit}}textarea{{resize:vertical;min-height:7rem}}
button{{margin-top:1.25rem;background:#245446;color:white;cursor:pointer}}dd{{margin:0;overflow-wrap:anywhere;white-space:pre-wrap}}
dt{{font-weight:650;margin-top:1rem}}a{{color:#245446}}</style></head>
<body><main><h1>{title}</h1>{content}</main></body></html>"""


def _message(handler, status, info):
    return _reply(handler, status, _page("管理后台", f"<p>{html.escape(info)}</p>"
                                        '<p><a href="/admin">返回后台</a></p>'))


def _login_page(handler):
    token = secrets.token_urlsafe(32)
    content = f"""<form method="post" action="/admin/login">
<input type="hidden" name="csrf" value="{token}">
<label for="username">用户名</label><input id="username" name="username" autocomplete="username" required>
<label for="password">密码</label><input id="password" name="password" type="password" autocomplete="current-password" required>
<button>登录</button></form>"""
    return _reply(handler, 200, _page("对话玩偶后台", content),
                  cookies=[_cookie(handler, "soa_login", token, LOGIN_WINDOW)])


def _session(db, token):
    if not token:
        return None
    return db.execute("SELECT a.username,a.role,s.csrf FROM sessions s JOIN accounts a ON a.id=s.account_id "
                      "WHERE s.token_hash=? AND s.expires>?", (_token_hash(token), int(time.time()))).fetchone()


def _login(handler, db, data, jar):
    if not _matches(data.get("csrf"), jar.get("soa_login")):
        return _message(handler, 403, "登录表单已失效，请重新打开。")
    now = int(time.time())
    # 按直接连接的来源限速。与反向代理同用时，可在代理层另设逐客户端限速。
    peer = handler.client_address[0]
    with db:
        db.execute("DELETE FROM login_limits WHERE expires<=?", (now,))
        result = db.execute("INSERT INTO login_limits(peer,attempts,expires) VALUES(?,1,?) "
                            "ON CONFLICT(peer) DO UPDATE SET attempts=attempts+1 WHERE attempts<?",
                            (peer, now + LOGIN_WINDOW, MAX_ATTEMPTS))
        permitted = result.rowcount == 1
    if not permitted:
        return _message(handler, 429, "登录尝试过多，请在 15 分钟后再试。")
    row = db.execute("SELECT id,salt,password_hash FROM accounts WHERE username=?",
                     (data.get("username", ""),)).fetchone()
    password = data.get("password", "")
    if len(password) > 256:
        return _message(handler, 401, "用户名或密码错误。")
    # 即便用户名不存在也执行同样的慢哈希。
    digest = _digest(password, row["salt"] if row else bytes(16))
    if not row or not hmac.compare_digest(row["password_hash"], digest):
        return _message(handler, 401, "用户名或密码错误。")
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("DELETE FROM login_limits WHERE peer=?", (peer,))
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("INSERT INTO sessions(token_hash,account_id,csrf,expires) VALUES(?,?,?,?)",
                   (_token_hash(token), row["id"], secrets.token_urlsafe(32), now + SESSION_TTL))
    return _reply(handler, 303, redirect=True, cookies=[
        _cookie(handler, "soa_session", token, SESSION_TTL), _cookie(handler, "soa_login", "", 0)])


def _dashboard(handler, session, settings):
    esc = html.escape
    admin = session["role"] == "admin"
    role = "管理员" if admin else "开发者（只读）"
    content = [f"<p>{esc(session['username'])} · {role}</p>"]
    csrf = f'<input type="hidden" name="csrf" value="{esc(session["csrf"])}">'
    if admin:
        content += ['<form method="post" action="/admin/settings">', csrf]
        for name, label in FIELDS.items():
            value = esc(settings[name])
            content.append(f'<label for="{name}">{label}</label>')
            if name == "llm_base_url":
                choices = [f'<option{" selected" if url == settings[name] else ""} value="{esc(url)}">{esc(url)}</option>'
                           for url in sorted(allowed_llm_bases())]
                content.append(f'<select id="{name}" name="{name}" required>{"".join(choices)}</select>')
            elif name == "persona":
                content.append(f'<textarea id="{name}" name="{name}" maxlength="4000" required>{value}</textarea>')
            else:
                content.append(f'<input id="{name}" name="{name}" value="{value}" maxlength="160" required>')
        content.append("<button>保存配置</button></form>")
    else:
        content.append("<dl>" + "".join(f"<dt>{label}</dt><dd>{esc(settings[name])}</dd>"
                                        for name, label in FIELDS.items()) + "</dl>")
    content.append("<p>供应商密钥由部署者在服务端 .env 配置。保存的设置在下一轮对话生效。</p>")
    content.append(f'<form method="post" action="/admin/logout">{csrf}<button>退出登录</button></form>')
    return _reply(handler, 200, _page("玩偶语音配置", "".join(content)))


def handle_web(handler, db_path):
    """已匹配的请求会直接写入响应并返回 True，其余请求留给设备服务。"""
    path = handler.path.split("?", 1)[0].rstrip("/")
    if path != "/admin" and not path.startswith("/admin/"):
        return False
    jar = _cookies(handler)
    token = jar.get("soa_session", "")
    with closing(_connect(db_path)) as db:
        session = _session(db, token)
        if handler.command == "GET" and path == "/admin":
            return _dashboard(handler, session, get_settings(db_path)) if session else _login_page(handler)
        if handler.command != "POST" or path not in ("/admin/login", "/admin/settings", "/admin/logout"):
            return _message(handler, 404, "此页面不存在。")
        try:
            data = _form(handler)
        except ValueError as error:
            return _message(handler, 400, str(error))
        if path == "/admin/login":
            return _login(handler, db, data, jar)
        if not session:
            return _message(handler, 401, "请先登录。")
        if not _matches(data.get("csrf"), session["csrf"]):
            return _message(handler, 403, "表单已失效，请重新打开。")
        if path == "/admin/logout":
            with db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))
            return _reply(handler, 303, redirect=True, cookies=[_cookie(handler, "soa_session", "", 0)])
        if session["role"] != "admin":
            return _message(handler, 403, "只有管理员可以修改设置。")
        try:
            settings = _validated(data)
        except ValueError as error:
            return _message(handler, 400, str(error))
        with db:
            db.execute("UPDATE settings SET llm_base_url=:llm_base_url,llm_model=:llm_model,"
                       "persona=:persona,tts_model=:tts_model,tts_voice=:tts_voice WHERE id=1", settings)
        return _reply(handler, 303, redirect=True)
