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
-- 一套服务器设置供本实例的玩偶使用；变更将在下一轮语音请求生效。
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
COMMIT;
