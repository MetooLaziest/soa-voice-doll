"""模板提供作者设定。当前性格、对话记忆、世界事件和技能状态属于具体玩偶。"""
import hashlib
import json
import re
import secrets

if __package__:
    from . import agent
else:
    import agent

KINDS = {"short": 4, "long": 12, "nfc": 8}


def device_id(db, bearer, default_auth):
    if not bearer.startswith("Bearer ") or not bearer.isascii():
        return None
    if secrets.compare_digest(bearer, default_auth):
        return 1
    if len(bearer) > 256:
        return None
    fingerprint = hashlib.sha256(bearer[7:].encode()).digest()
    row = db.execute("SELECT id FROM dolls WHERE token_hash=?", (fingerprint,)).fetchone()
    return row["id"] if row else None


def profile(db, doll_id):
    row = db.execute("""SELECT t.*, t.revision AS template_revision, d.id AS doll_id,
        d.revision AS doll_revision, d.name AS doll_name, d.growth, d.e AS current_e,
        d.s AS current_s,d.t AS current_t,d.j AS current_j FROM dolls d
        JOIN templates t ON t.id=d.template_id WHERE d.id=?""", (doll_id,)).fetchone()
    result = dict(row)
    result.update({key: row["current_" + key] for key in agent.AXES})
    result["style"] = db.execute("SELECT prompt FROM mbti_styles WHERE type=?",
                                 (agent.type_code(result),)).fetchone()[0]
    result["memories"] = {}
    for kind, limit in KINDS.items():
        rows = db.execute("SELECT content FROM memories WHERE doll_id=? AND kind=? "
                          "ORDER BY id DESC LIMIT ?", (doll_id, kind, limit)).fetchall()
        result["memories"][kind] = [json.loads(r[0]) for r in reversed(rows)]
    return result


def add_memory(db, doll_id, kind, value, source=None):
    db.execute("INSERT INTO memories(doll_id,kind,source,content) VALUES(?,?,?,?)",
               (doll_id, kind, source, json.dumps(value, ensure_ascii=False)))
    db.execute("DELETE FROM memories WHERE doll_id=? AND kind=? AND id NOT IN "
               "(SELECT id FROM memories WHERE doll_id=? AND kind=? ORDER BY id DESC LIMIT ?)",
               (doll_id, kind, doll_id, kind, KINDS[kind]))


def add_nfc(db, doll_id, source, content):
    if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", source):
        raise ValueError("事件 ID 需为 1–80 位英数或 ._:-")
    if not isinstance(content, str) or not 1 <= len(content.strip()) <= 300:
        raise ValueError("世界事件需为 1–300 字")
    existing = db.execute("SELECT content FROM memories WHERE doll_id=? AND kind='nfc' AND source=?",
                          (doll_id, source)).fetchone()
    if existing:
        if json.loads(existing[0]) != content.strip():
            raise ValueError("该事件 ID 已有其他内容")
        return
    add_memory(db, doll_id, "nfc", content.strip(), source)


def finish_turn(db, view, result):
    # 云调用期间管理员可能重绑、改设定或清空记忆。丢弃过期回合的全部副作用。
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT d.*,t.revision AS template_revision FROM dolls d JOIN templates t "
                     "ON t.id=d.template_id WHERE d.id=?", (view["doll_id"],)).fetchone()
    if row["revision"] != view["doll_revision"] or row["template_revision"] != view["template_revision"]:
        return False
    if result.blocked:
        return True
    scores, evidence = agent.evolve(row, json.loads(row["evidence"]), result.signal if row["growth"] else None)
    db.execute("UPDATE dolls SET e=:e,s=:s,t=:t,j=:j,evidence=:pending,turns=turns+1,"
               "revision=revision+1 WHERE id=:id",
               dict(scores, pending=json.dumps(evidence), id=row["id"]))
    add_memory(db, row["id"], "short", [result.transcript[:500], result.answer[:500]])
    if result.remember:
        add_memory(db, row["id"], "long", result.remember)
    if result.light is not None:
        db.execute("INSERT INTO light_state VALUES(?,?) ON CONFLICT(doll_id) DO UPDATE "
                   "SET enabled=excluded.enabled", (row["id"], result.light))
    return True


def new_device(db, name, template_id):
    token = secrets.token_urlsafe(32)
    digest = hashlib.sha256(token.encode()).digest()
    cursor = db.execute("INSERT INTO dolls(name,template_id,token_hash,e,s,t,j) "
                        "SELECT ?,id,?,e,s,t,j FROM templates WHERE id=?", (name, digest, template_id))
    if cursor.rowcount != 1:
        raise ValueError("模板不存在")
    return token


def rebind(db, doll_id, template_id):
    # 新身份从模板基线开始，所有属于旧角色的记忆与技能状态一并清理。
    row = db.execute("SELECT * FROM templates WHERE id=?", (template_id,)).fetchone()
    if not row:
        raise ValueError("模板不存在")
    db.execute("UPDATE dolls SET template_id=?,e=?,s=?,t=?,j=?,turns=0,evidence='{}',"
               "revision=revision+1 WHERE id=?", (template_id, *(row[k] for k in agent.AXES), doll_id))
    db.execute("DELETE FROM memories WHERE doll_id=?", (doll_id,))
    db.execute("DELETE FROM light_state WHERE doll_id=?", (doll_id,))
