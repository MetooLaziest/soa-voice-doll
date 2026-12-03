"""Exercise the normal browser form flow without a socket or paid API calls."""
import io
import os
import re
import sqlite3
import tempfile
import unittest
from email.message import Message
from http.cookies import SimpleCookie
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import console


class Request:
    def __init__(self, method, path, cookies, data):
        self.command = method
        self.path = path
        self.client_address = ("127.0.0.1", 45555)
        self.connection = None
        self.headers = Message()
        self.response_headers = Message()
        body = urlencode(data).encode()
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.headers["Content-Type"] = "application/x-www-form-urlencoded"
        self.headers["Content-Length"] = str(len(body))
        self.headers["Cookie"] = "; ".join(f"{key}={value}" for key, value in cookies.items())

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.response_headers[name] = value

    def end_headers(self):
        pass


class ConsoleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "console.db"
        console.initialize(self.db)
        self.cookies = {}
        self.password = "test-only demo passphrase!"
        env = patch.dict(os.environ, {"LLM_ALLOWED_BASE_URLS": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                                      "ADMIN_COOKIE_SECURE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def request(self, method, path, **data):
        req = Request(method, path, self.cookies, data)
        self.assertTrue(console.handle_web(req, self.db))
        for value in req.response_headers.get_all("Set-Cookie", []):
            jar = SimpleCookie()
            jar.load(value)
            self.cookies.update({name: c.value for name, c in jar.items()})
        return req

    def login(self, role):
        console.create_account(self.db, "tester", role, self.password)
        self.assertEqual(self.request("GET", "/admin").status, 200)
        response = self.request("POST", "/admin/login", csrf=self.cookies["soa_login"],
                                username="tester", password=self.password)
        self.assertEqual(response.status, 303)
        self.assertIn("Secure", response.response_headers.get("Set-Cookie"))
        page = self.request("GET", "/admin")
        self.assertEqual(page.status, 200)
        return re.search(r'name="csrf" value="([^"]+)"', page.wfile.getvalue().decode())[1]

    def test_admin_settings_and_logout(self):
        csrf = self.login("admin")
        settings = console.get_settings(self.db)
        settings["persona"] = "测试新角色"
        self.assertEqual(self.request("POST", "/admin/settings", csrf="invalid", **settings).status, 403)
        invalid = dict(settings, llm_base_url="https://invalid.example/v1")
        self.assertEqual(self.request("POST", "/admin/settings", csrf=csrf, **invalid).status, 400)
        self.assertEqual(self.request("POST", "/admin/settings", csrf=csrf, **settings).status, 303)
        console.initialize(self.db)
        self.assertEqual(console.get_settings(self.db), settings)
        session = self.cookies["soa_session"]
        self.assertEqual(self.request("POST", "/admin/logout", csrf=csrf).status, 303)
        self.cookies["soa_session"] = session
        self.assertEqual(self.request("POST", "/admin/settings", csrf=csrf, **settings).status, 401)

    def test_template_entity_and_style_forms(self):
        csrf = self.login("admin")
        fields = dict(console.get_settings(self.db), id=0, revision=0, name="星港值班员",
                      e=48, s=52, t=21, j=88, blocked="暗号", world="星港", light="1")
        def post(action, **data):
            return self.request("POST", "/admin/" + action, csrf=csrf, **data)
        self.assertEqual(post("template", **dict(fields, e=120)).status, 400)
        self.assertEqual(post("template", **fields).status, 303)
        response = post("create-device", name="二号", template_id=2)
        self.assertEqual(response.status, 200)
        token = re.search(r"DEVICE_TOKEN：([A-Za-z0-9_-]+)", response.wfile.getvalue().decode())[1]
        page = self.request("GET", "/admin").wfile.getvalue().decode()
        self.assertNotIn(token, page)
        self.assertIn("ISFJ", page)
        self.assertEqual(post("delete-template", id=2).status, 400)
        self.assertEqual(post("style", type="ISFJ", prompt="先问候，再讲星港故事").status, 303)
        edited = dict(fields, id=2, revision=0, e=99, world="新星港")
        self.assertEqual(post("template", **edited).status, 303)
        self.assertEqual(post("template", **edited).status, 400)
        with sqlite3.connect(self.db) as db:
            db.row_factory = sqlite3.Row
            view = console.management.roster.profile(db, 2)
            self.assertEqual((view["e"], view["world"], view["style"]), (48, "新星港", "先问候，再讲星港故事"))
        self.assertEqual(post("entity", id=2, revision=0, name="二号", e=12, s=15, t=25, j=35).status, 303)
        self.assertEqual(post("rebind", id=2, revision=1, template_id=1).status, 400)
        self.assertEqual(post("rebind", id=2, revision=1, template_id=1, confirm="1").status, 303)
        self.assertEqual(post("delete-template", id=2).status, 303)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT template_id,e FROM dolls WHERE id=2").fetchone(), (1, 50))
        self.assertEqual(post("forget", id=2, revision=2, confirm="1").status, 303)
        self.assertEqual(post("rotate", id=2, revision=3, confirm="1").status, 200)
        self.assertEqual(post("rotate", id=2, revision=3, confirm="1").status, 400)

    def test_developer_is_read_only(self):
        csrf = self.login("developer")
        self.assertNotIn(b'action="/admin/settings"', self.request("GET", "/admin").wfile.getvalue())
        self.assertEqual(self.request("POST", "/admin/settings", csrf=csrf, **console.get_settings(self.db)).status, 403)
        for action in console.management.ACTIONS:
            self.assertEqual(self.request("POST", "/admin/" + action, csrf=csrf).status, 403)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE sessions SET expires=0")
        self.assertEqual(self.request("POST", "/admin/logout", csrf=csrf).status, 401)

    def test_account_restrictions_and_throttling(self):
        console.create_account(self.db, "operator", "admin", self.password)
        with self.assertRaises(ValueError):
            console.create_account(self.db, "operator", "admin", self.password)
        with self.assertRaises(ValueError):
            console.create_account(self.db, "guest", "admin", "short")
        self.request("GET", "/admin")
        attempt = {"username": "operator", "password": "wrong", "csrf": self.cookies["soa_login"]}
        with patch.object(console, "MAX_ATTEMPTS", 2):
            self.assertEqual(self.request("POST", "/admin/login", **attempt).status, 401)
            self.assertEqual(self.request("POST", "/admin/login", **attempt).status, 401)
            self.assertEqual(self.request("POST", "/admin/login", **attempt).status, 429)


if __name__ == "__main__":
    unittest.main()
