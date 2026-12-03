-- 可重复执行。账号由交互命令创建，数据库不含供应商密钥。
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
BEGIN;
CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('admin', 'developer')),
    salt BLOB NOT NULL,
    password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash BLOB PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    csrf TEXT NOT NULL,
    expires INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS session_expiry ON sessions (expires);
CREATE TABLE IF NOT EXISTS login_limits (
    peer TEXT PRIMARY KEY,
    attempts INTEGER NOT NULL,
    expires INTEGER NOT NULL
);
-- 旧版全局配置，供新安装默认值和旧库升级使用。
CREATE TABLE IF NOT EXISTS settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    llm_base_url TEXT NOT NULL,
    llm_model TEXT NOT NULL,
    persona TEXT NOT NULL,
    tts_model TEXT NOT NULL,
    tts_voice TEXT NOT NULL
);
INSERT OR IGNORE INTO settings VALUES (
    1, 'https://dashscope.aliyuncs.com/compatible-mode/v1', 'qwen-plus',
    '你是一个说中文的陪伴玩偶。请用一到两句简短、自然的话回应对方。',
    'speech-2.8-hd', 'female-shaonv'
);
-- 旧 settings 用于首次迁移。运行时读写角色模板及实体，重复启动保留成长值。
CREATE TABLE IF NOT EXISTS templates (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    blocked TEXT NOT NULL DEFAULT '', world TEXT NOT NULL DEFAULT '',
    light INTEGER NOT NULL DEFAULT 0 CHECK(light IN (0,1)),
    persona TEXT NOT NULL, llm_base_url TEXT NOT NULL, llm_model TEXT NOT NULL,
    tts_model TEXT NOT NULL, tts_voice TEXT NOT NULL,
    e INTEGER NOT NULL DEFAULT 50 CHECK(e BETWEEN 0 AND 100),
    s INTEGER NOT NULL DEFAULT 50 CHECK(s BETWEEN 0 AND 100),
    t INTEGER NOT NULL DEFAULT 50 CHECK(t BETWEEN 0 AND 100),
    j INTEGER NOT NULL DEFAULT 50 CHECK(j BETWEEN 0 AND 100),
    revision INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO templates(id,name,persona,llm_base_url,llm_model,tts_model,tts_voice)
SELECT 1,'默认角色',persona,llm_base_url,llm_model,tts_model,tts_voice FROM settings WHERE id=1;

CREATE TABLE IF NOT EXISTS dolls (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    template_id INTEGER NOT NULL REFERENCES templates(id),
    token_hash BLOB UNIQUE, -- 默认实体使用部署环境中的令牌。额外实体只保存散列。
    e INTEGER NOT NULL CHECK(e BETWEEN 0 AND 100), s INTEGER NOT NULL CHECK(s BETWEEN 0 AND 100),
    t INTEGER NOT NULL CHECK(t BETWEEN 0 AND 100), j INTEGER NOT NULL CHECK(j BETWEEN 0 AND 100),
    growth INTEGER NOT NULL DEFAULT 1 CHECK(growth IN (0,1)),
    evidence TEXT NOT NULL DEFAULT '{}',
    turns INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO dolls(id,name,template_id,e,s,t,j)
SELECT 1,'默认玩偶',id,e,s,t,j FROM templates WHERE id=1;

-- 各层状态按实体隔离。访问时只取固定数量的近况。
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY, doll_id INTEGER NOT NULL REFERENCES dolls(id),
    kind TEXT NOT NULL CHECK(kind IN ('short','long','nfc')),
    source TEXT, content TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (strftime('%s','now')),
    UNIQUE(doll_id,kind,source)
);
CREATE INDEX IF NOT EXISTS memory_lookup ON memories(doll_id,kind,id);
CREATE TABLE IF NOT EXISTS light_state (
    doll_id INTEGER PRIMARY KEY REFERENCES dolls(id), enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
);
CREATE TABLE IF NOT EXISTS mbti_styles (type TEXT PRIMARY KEY, prompt TEXT NOT NULL);
INSERT OR IGNORE INTO mbti_styles(type,prompt)
SELECT a.k||b.k||c.k||d.k, a.p||'，'||b.p||'，'||c.p||'，'||d.p||'。'
FROM (SELECT 'E' k,'主动接话' p UNION ALL SELECT 'I','留出回应空间') a
CROSS JOIN (SELECT 'S' k,'用具体例子' p UNION ALL SELECT 'N','尝试联想') b
CROSS JOIN (SELECT 'T' k,'说明理由' p UNION ALL SELECT 'F','先照顾感受') c
CROSS JOIN (SELECT 'J' k,'给出明确步骤' p UNION ALL SELECT 'P','留下选择空间') d;
COMMIT;
