"""后台的模板、实体、MBTI 与记忆管理。写入仅由 console 的管理员 + CSRF 校验后调用。"""
import hashlib
import html
import json
import secrets

if __package__:
    from . import agent, roster
else:
    import agent
    import roster

esc = html.escape


def label(data, key, limit=80, required=True):
    value = data.get(key, "").strip()
    if len(value) > limit or (required and not value):
        raise ValueError("请检查名称或文本长度。")
    return value


def number(data, key, low=0, high=100):
    try:
        value = int(data[key])
    except (KeyError, ValueError):
        raise ValueError("需要整数。") from None
    if not low <= value <= high:
        raise ValueError(f"数值范围为 {low}–{high}。")
    return value


def scores(data):
    return {k: number(data, k) for k in agent.AXES}


def form(path, csrf, content, button):
    return (f'<form method="post" action="/admin/{path}">{csrf}{content}'
            f'<button>{button}</button></form>')


def hidden(key, value):
    return f'<input type="hidden" name="{key}" value="{esc(str(value))}">'


def field(key, title, value, limit, multiline=False):
    value = esc(str(value))
    if multiline:
        control = f'<textarea name="{key}" maxlength="{limit}">{value}</textarea>'
    else:
        control = f'<input name="{key}" value="{value}" maxlength="{limit}" required>'
    return f'<label>{title}{control}</label>'


def score_fields(row):
    return "".join(f'<label>{text}<input type="number" name="{k}" min="0" max="100" required '
                   f'value="{row[k]}"></label>' for k, text in agent.LABELS.items())


def toggle(name, checked, title):
    state = " checked" if checked else ""
    return f'<label><input style="width:auto" type="checkbox" name="{name}" value="1"{state}> {title}</label>'


def template_editor(row, csrf, bases, fields):
    items = [hidden("id", row["id"]), hidden("revision", row["revision"]),
             field("name", "模板名称", row["name"], 80)]
    for key, title in fields.items():
        if key == "llm_base_url":
            options = "".join(f'<option{" selected" if b == row[key] else ""}>{esc(b)}</option>' for b in sorted(bases))
            items.append(f'<label>{title}<select name="{key}">{options}</select></label>')
        else:
            items.append(field(key, title, row[key], 4000 if key == "persona" else 160, key == "persona"))
    items.extend([field("blocked", "拦截词（每行一个）", row["blocked"], 2000, True),
                  field("world", "IP 世界观", row["world"], 2000, True),
                  score_fields(row), toggle("light", row["light"], "允许小灯技能")])
    return form("template", csrf, "".join(items), "保存角色模板")


def dashboard(db, admin, csrf, bases, fields):
    templates = [dict(row) for row in db.execute("SELECT * FROM templates ORDER BY id")]
    titles = {r["id"]: r["name"] for r in templates}
    parts = ["<h2>角色模板</h2><p>模板提供人设、世界观、音色与初始 MBTI。已有实体保留当前分值。</p>"]
    for row in templates:
        parts.append(f'<details><summary>{esc(row["name"])} · 基线 {agent.type_code(row)}</summary>')
        if admin:
            parts.append(template_editor(row, csrf, bases, fields))
            if row["id"] != 1:
                parts.append(form("delete-template", csrf, hidden("id", row["id"]), "删除未绑定的模板"))
        else:
            for k, title in {**fields, "blocked":"拦截词", "world":"IP 世界观"}.items():
                parts.append(f'<p>{title} · {esc(row[k])}</p>')
            parts.append(f'<p>{esc(str({k:row[k] for k in agent.AXES}))} · 小灯技能 {bool(row["light"])}</p>')
        parts.append("</details>")
    if admin:
        blank = dict(templates[0], id=0, revision=0, name="")
        parts.append("<details><summary>新建模板</summary>" + template_editor(blank, csrf, bases, fields) + "</details>")
    parts.append("<h2>玩偶实体</h2>")
    def select(current):
        options = "".join(f'<option value="{k}"{" selected" if k == current else ""}>{esc(v)}</option>'
                          for k, v in titles.items())
        return f'<label>角色模板<select name="template_id">{options}</select></label>'
    for d in db.execute("SELECT id,name,template_id,e,s,t,j,turns,growth,revision,evidence FROM dolls ORDER BY id"):
        parts.append(f'<details><summary>{esc(d["name"])} · {agent.type_code(d)} · {d["turns"]} 轮</summary>'
                     f'<p>绑定 {esc(titles[d["template_id"]])} · 成长{"开启" if d["growth"] else "关闭"}</p>')
        parts.append("<p>" + " · ".join(f'{k.upper()} {d[k]}' for k in agent.AXES) + "</p>")
        pending = json.loads(d["evidence"])
        parts.append("<p>累计反馈 " + " · ".join(f'{k.upper()} {pending.get(k,0):+d}' for k in agent.AXES) + "</p>")
        common = hidden("id", d["id"]) + hidden("revision", d["revision"])
        if admin:
            counts = {r["kind"]: r["n"] for r in db.execute(
                "SELECT kind,count(*) AS n FROM memories WHERE doll_id=? GROUP BY kind", (d["id"],))}
            parts.append(f'<p>已保存 {counts.get("short", 0)} 轮对话、{counts.get("long", 0)} 条长期记忆、'
                         f'{counts.get("nfc", 0)} 个 NFC 事件。</p>')
            parts.append(form("entity", csrf, common + field("name", "实体名称", d["name"], 80) + score_fields(d)
                              + toggle("growth", d["growth"], "允许随对话成长"), "保存实体数值并清零累计反馈"))
            parts.append(form("rebind", csrf, common + select(d["template_id"])
                              + toggle("confirm", False, "确认清除该实体的记忆、技能状态与成长记录"),
                              "按所选模板重新初始化"))
            parts.append(form("forget", csrf, common + toggle("confirm", False, "确认清除长短期记忆与 NFC 事件"),
                              "仅清空记忆"))
            if d["id"] != 1:
                parts.append(form("rotate", csrf, common + toggle("confirm", False, "确认旧令牌立即失效"), "轮换设备令牌"))
            else:
                parts.append("<p>默认实体使用服务端 .env 中的 DEVICE_TOKEN。</p>")
        parts.append("</details>")
    if admin:
        parts.append(form("create-device", csrf, field("name", "新玩偶名称", "", 80)+select(1), "绑定并生成独立设备令牌"))
    parts.append("<h2>16 型对话风格</h2>")
    for row in db.execute("SELECT type,prompt FROM mbti_styles ORDER BY type"):
        content = (form("style", csrf, hidden("type", row["type"])+field("prompt", "风格说明", row["prompt"], 800, True),
                        "保存风格") if admin else f'<p>{esc(row["prompt"])}</p>')
        parts.append(f'<details><summary>{row["type"]}</summary>{content}</details>')
    return "".join(parts)


ACTIONS = {"template", "delete-template", "create-device", "entity", "rebind", "forget", "rotate", "style"}


def change(db, action, data, validate_settings):
    """Caller holds a write transaction. Return a new plaintext device token only once."""
    if action == "style":
        prompt = label(data, "prompt", 800)
        if not db.execute("UPDATE mbti_styles SET prompt=? WHERE type=?", (prompt, data.get("type"))).rowcount:
            raise ValueError("未知 MBTI 类型")
        return
    if action == "create-device":
        return roster.new_device(db, label(data, "name"), number(data, "template_id", 1, 2**31))
    item = number(data, "id", 0, 2**31)
    if action == "template":
        values = dict(validate_settings(data), **scores(data), name=label(data, "name"),
                      blocked=label(data, "blocked", 2000, False), world=label(data, "world", 2000, False),
                      light=int(data.get("light") == "1"))
        # Only keys declared above can become SQL column names.
        if item == 0:
            columns = ",".join(values)
            placeholders = ",".join(":" + key for key in values)
            db.execute(f"INSERT INTO templates({columns}) VALUES({placeholders})", values)
        else:
            assign = ",".join(f"{key}=:{key}" for key in values)
            if not db.execute(f"UPDATE templates SET {assign},revision=revision+1 WHERE id=:id AND revision=:revision",
                              dict(values, id=item, revision=number(data, "revision", 0, 2**63-1))).rowcount:
                raise ValueError("模板已更新，请刷新页面。")
        return
    if action == "delete-template":
        if item <= 1 or not db.execute("DELETE FROM templates WHERE id=?", (item,)).rowcount:
            raise ValueError("请选择未绑定且非默认的模板。")
        return
    row = db.execute("SELECT * FROM dolls WHERE id=?", (item,)).fetchone()
    if not row or row["revision"] != number(data, "revision", 0, 2**63-1):
        raise ValueError("实体已更新，请刷新页面。")
    if action == "entity":
        db.execute("UPDATE dolls SET name=:name,e=:e,s=:s,t=:t,j=:j,growth=:growth,evidence='{}',"
                   "revision=revision+1 WHERE id=:id", dict(scores(data), name=label(data, "name"),
                   growth=int(data.get("growth")=="1"), id=item))
        return
    if data.get("confirm") != "1":
        raise ValueError("请勾选确认并重试。")
    if action == "rebind":
        roster.rebind(db, item, number(data, "template_id", 1, 2**31))
    elif action == "forget":
        db.execute("DELETE FROM memories WHERE doll_id=?", (item,))
        db.execute("UPDATE dolls SET revision=revision+1 WHERE id=?", (item,))
    elif action == "rotate" and item != 1:
        token = secrets.token_urlsafe(32)
        db.execute("UPDATE dolls SET token_hash=?, revision=revision+1 WHERE id=?",
                   (hashlib.sha256(token.encode()).digest(), item))
        return token
    else:
        raise ValueError("操作不可用。")
