import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import agent
import console
import roster


class PersonalityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.db"
        console.initialize(self.path)
        self.db = console._connect(self.path)
        self.addCleanup(self.db.close)

    def turn(self, transcript, signal=None, answer="我听见啦。"):
        view = roster.profile(self.db, 1)
        result = agent.decide(view, transcript, lambda _: json.dumps({"reply":answer, "signal":signal}))
        with self.db:
            self.assertTrue(roster.finish_turn(self.db, view, result))
        return roster.profile(self.db, 1)

    def test_evolution_crosses_type_after_repeated_feedback_and_survives_restart(self):
        with self.db:
            self.db.execute("UPDATE dolls SET e=49 WHERE id=1")
            roster.new_device(self.db, "另一只", 1)
        for signal in ("E", "I", "E", None, "E"):
            self.assertEqual(self.turn("以后多主动跟我聊聊。", signal)["e"], 49)
        console.initialize(self.path)
        self.assertEqual(agent.type_code(self.turn("以后也主动聊吧。", "E")), "ESTJ")
        other = roster.profile(self.db, 2)
        self.assertEqual(other["memories"]["short"], [])
        self.assertEqual(self.db.execute("SELECT turns FROM dolls WHERE id=2").fetchone()[0], 0)
        values = dict.fromkeys(agent.AXES, 100)
        self.assertEqual(agent.evolve(values, {"j":2}, "J")[0]["j"], 100)
        values["j"] = 0
        self.assertEqual(agent.evolve(values, {"j":-2}, "P")[0]["j"], 0)

    def test_world_context_memory_and_filters(self):
        with self.db:
            self.db.execute("UPDATE templates SET world='星港', blocked='拦截词', light=1")
            roster.add_nfc(self.db, 1, "dock", "灯塔徽章")
            roster.add_nfc(self.db, 1, "dock", "灯塔徽章")
            with self.assertRaises(ValueError):
                roster.add_nfc(self.db, 1, "dock", "冲突内容")
        view = self.turn("请记住我喜欢听雨")
        msg = agent.messages(view, "我昨天拿到了什么？")
        self.assertIn("星港", msg[0]["content"])
        self.assertTrue(any("灯塔徽章" in line["content"] for line in msg[1:]))
        self.assertEqual(view["memories"]["long"], ["我喜欢听雨"])
        view = self.turn("拦截词")
        self.assertEqual(len(view["memories"]["short"]), 1)
        view = self.turn("测试输出", answer="拦截词")
        self.assertEqual(len(view["memories"]["short"]), 1)
        view = self.turn("打开小灯")
        self.assertEqual(self.db.execute("SELECT enabled FROM light_state").fetchone()[0], 1)
        for i in range(6):
            view = self.turn(f"第{i}轮")
        self.assertEqual(len(view["memories"]["short"]), 4)
        self.assertEqual(view["memories"]["long"], ["我喜欢听雨"])
        with self.db:
            roster.rebind(self.db, 1, 1)
        with self.db:
            self.assertFalse(roster.finish_turn(self.db, view, agent.Turn("旧", "旧")))
        self.assertFalse(any(roster.profile(self.db, 1)["memories"].values()))
        self.assertIsNone(self.db.execute("SELECT * FROM light_state").fetchone())

    def test_old_database_migration_is_repeatable(self):
        path = self.path.with_name("legacy.db")
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE settings(id INTEGER PRIMARY KEY,llm_base_url TEXT,llm_model TEXT,"
                       "persona TEXT,tts_model TEXT,tts_voice TEXT)")
            db.execute("INSERT INTO settings VALUES(1,'https://example.com','m','旧人设','tts','voice')")
        console.initialize(path)
        with closing(console._connect(path)) as db, db:
            self.assertEqual(roster.profile(db, 1)["persona"], "旧人设")
            db.execute("UPDATE dolls SET s=33")
        console.initialize(path)
        with closing(console._connect(path)) as db:
            self.assertEqual(roster.profile(db, 1)["s"], 33)
            self.assertEqual(db.execute("SELECT count(*) FROM mbti_styles").fetchone()[0], 16)

    def test_signal_contract_and_frozen_entity(self):
        self.assertEqual(agent.read_reply('{"reply":"好","signal":900}', True), ("好", None))
        self.assertEqual(agent.read_reply("好", True), ("好", None))
        with self.assertRaises(ValueError):
            agent.read_reply('{"signal":"E"}', True)
        with self.db:
            self.db.execute("UPDATE dolls SET growth=0 WHERE id=1")
        view = roster.profile(self.db, 1)
        self.assertNotIn('"signal"', agent.messages(view, "测试")[0]["content"])
        with self.db:
            roster.finish_turn(self.db, view, agent.Turn("测试", "好", "E"))
        self.assertEqual(self.db.execute("SELECT evidence FROM dolls").fetchone()[0], "{}")
