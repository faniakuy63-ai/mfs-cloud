"""SQLite 数据层。

表结构一次建全：账号、网络配置、系统状态、每日任务、选题、脚本、素材、成品、
发布任务、数据统计、事件日志。后续阶段只写数据，不改结构。
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from . import config, security

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    code              TEXT NOT NULL UNIQUE,
    name              TEXT NOT NULL,
    name_zh           TEXT,
    group_code        TEXT NOT NULL DEFAULT 'A',
    group_name        TEXT,
    niche             TEXT,
    content_direction TEXT,
    audience          TEXT,
    posting_slots     TEXT,
    default_hashtags  TEXT,
    tiktok_username   TEXT,
    auth_status       TEXT NOT NULL DEFAULT '未授权',
    followers         INTEGER NOT NULL DEFAULT 0,
    posts_per_day     INTEGER NOT NULL DEFAULT 3,
    status            TEXT NOT NULL DEFAULT 'active',
    video_dir         TEXT,
    notes             TEXT,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS network_config (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    proxy_type       TEXT NOT NULL DEFAULT 'socks5',
    host             TEXT NOT NULL DEFAULT '',
    port             INTEGER NOT NULL DEFAULT 0,
    username         TEXT NOT NULL DEFAULT '',
    password_enc     TEXT NOT NULL DEFAULT '',
    enabled          INTEGER NOT NULL DEFAULT 0,
    expected_country TEXT NOT NULL DEFAULT 'MX',
    last_ip          TEXT NOT NULL DEFAULT '',
    last_country     TEXT NOT NULL DEFAULT '',
    last_latency_ms  INTEGER NOT NULL DEFAULT 0,
    last_check       TEXT NOT NULL DEFAULT '',
    notes            TEXT NOT NULL DEFAULT '',
    updated_at       TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS system_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id  INTEGER NOT NULL,
    task_date   TEXT NOT NULL,
    seq         INTEGER NOT NULL,
    stage       TEXT NOT NULL DEFAULT '选题',
    status      TEXT NOT NULL DEFAULT '排队',
    slot_time   TEXT,
    error       TEXT,
    retries     INTEGER NOT NULL DEFAULT 0,
    started_at  TEXT,
    finished_at TEXT,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    UNIQUE (account_id, task_date, seq),
    FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS topics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     INTEGER,
    account_id  INTEGER NOT NULL,
    topic_date  TEXT NOT NULL,
    title_es    TEXT,
    title_zh    TEXT,
    angle       TEXT,
    reference   TEXT,
    fingerprint TEXT,
    status      TEXT NOT NULL DEFAULT '草稿',
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scripts (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id        INTEGER,
    account_id     INTEGER NOT NULL,
    title_es       TEXT,
    hook_es        TEXT,
    narration_es   TEXT,
    translation_zh TEXT,
    scenes         TEXT,
    image_prompt   TEXT,
    video_prompt   TEXT,
    cta_es         TEXT,
    hashtags       TEXT,
    status         TEXT NOT NULL DEFAULT '草稿',
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER,
    account_id INTEGER,
    kind       TEXT NOT NULL,
    file_path  TEXT NOT NULL,
    duration   REAL,
    meta       TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_usage (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path  TEXT NOT NULL UNIQUE,
    task_id    INTEGER,
    account_id INTEGER,
    used_date  TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS videos (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    INTEGER,
    account_id INTEGER,
    file_path  TEXT,
    duration   REAL,
    width      INTEGER,
    height     INTEGER,
    size_bytes INTEGER,
    status     TEXT NOT NULL DEFAULT '待审核',
    qc_notes   TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS publish_jobs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id   INTEGER,
    account_id INTEGER NOT NULL,
    mode       TEXT NOT NULL DEFAULT '人工发布',
    scheduled  TEXT,
    status     TEXT NOT NULL DEFAULT '待发布',
    post_id    TEXT,
    error      TEXT,
    retries    INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS metrics (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id    INTEGER,
    account_id  INTEGER,
    stat_date   TEXT NOT NULL,
    views       INTEGER,
    likes       INTEGER,
    comments    INTEGER,
    shares      INTEGER,
    follows     INTEGER,
    watch_avg   REAL,
    finish_rate REAL,
    raw         TEXT,
    UNIQUE (video_id, stat_date)
);

CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    level      TEXT NOT NULL DEFAULT 'INFO',
    source     TEXT,
    message    TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS network_logs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    checked_at   TEXT NOT NULL,
    mode         TEXT NOT NULL DEFAULT '直连',
    online       INTEGER NOT NULL DEFAULT 0,
    ip           TEXT,
    country      TEXT,
    country_code TEXT,
    latency_ms   INTEGER,
    note         TEXT
);

CREATE TABLE IF NOT EXISTS tiktok_app (
    id                INTEGER PRIMARY KEY CHECK (id = 1),
    client_key        TEXT NOT NULL DEFAULT '',
    client_secret_enc TEXT NOT NULL DEFAULT '',
    redirect_uri      TEXT NOT NULL DEFAULT 'http://127.0.0.1:8787/callback',
    updated_at        TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS tiktok_tokens (
    account_id        INTEGER PRIMARY KEY,
    open_id           TEXT,
    access_token_enc  TEXT,
    refresh_token_enc TEXT,
    expires_at        TEXT,
    scope             TEXT,
    updated_at        TEXT
);

CREATE TABLE IF NOT EXISTS reports (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL UNIQUE,
    path        TEXT NOT NULL,
    summary     TEXT,
    created_at  TEXT NOT NULL
);

-- 管理员登录安全（第一阶段新增，只新增表，不改动任何原有表/数据）
CREATE TABLE IF NOT EXISTS admin_users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    must_change   INTEGER NOT NULL DEFAULT 0,
    failed_count  INTEGER NOT NULL DEFAULT 0,
    locked_until  TEXT,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_sessions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    username   TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    ip         TEXT,
    ua         TEXT,
    revoked    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS admin_audit (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,
    username TEXT,
    action   TEXT NOT NULL,
    detail   TEXT,
    ip       TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_date ON tasks (task_date, status);
CREATE INDEX IF NOT EXISTS idx_tasks_account ON tasks (account_id, task_date);
CREATE INDEX IF NOT EXISTS idx_events_time ON events (created_at);
CREATE INDEX IF NOT EXISTS idx_netlogs_time ON network_logs (checked_at);
"""


@contextmanager
def connect():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query(sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(sql, tuple(params)).fetchall()


def query_one(sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def scalar(sql: str, params: Iterable[Any] = (), default: Any = 0) -> Any:
    row = query_one(sql, params)
    if row is None:
        return default
    return default if row[0] is None else row[0]


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    with connect() as conn:
        cur = conn.execute(sql, tuple(params))
        return cur.lastrowid or cur.rowcount


def log_event(level: str, source: str, message: str) -> None:
    execute(
        "INSERT INTO events (level, source, message, created_at) VALUES (?, ?, ?, ?)",
        (level, source, message, config.now_iso()),
    )
    try:  # 同时落到 07_系统日志\app_YYYYMMDD.log，方便直接发日志
        from . import logsetup

        logsetup.get_logger("mfs.event").log(
            getattr(logging, level.upper(), logging.INFO), "[%s] %s", source, message
        )
    except Exception:
        pass


def init_db(seed: bool = True) -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR IGNORE INTO system_state (key, value, updated_at) VALUES ('run_state', '停止', ?)",
            (config.now_iso(),),
        )
        conn.execute(
            "INSERT OR IGNORE INTO network_config (id, updated_at) VALUES (1, ?)",
            (config.now_iso(),),
        )
    if seed:
        seed_accounts()


# ------------------------------------------------------------------ 系统状态

def get_state(key: str = "run_state", default: str = "停止") -> str:
    row = query_one("SELECT value FROM system_state WHERE key = ?", (key,))
    return row["value"] if row else default


def set_state(key: str, value: str) -> None:
    execute(
        """
        INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, value, config.now_iso()),
    )


# ------------------------------------------------------------------ 账号

def seed_accounts() -> int:
    from .seed import ACCOUNTS

    if scalar("SELECT COUNT(*) FROM accounts") > 0:
        return 0
    created = 0
    now_iso = config.now_iso()
    with connect() as conn:
        for item in ACCOUNTS:
            video_dir = config.output_root() / item["code"]
            video_dir.mkdir(parents=True, exist_ok=True)
            conn.execute(
                """
                INSERT INTO accounts (
                    code, name, name_zh, group_code, group_name, niche, content_direction,
                    audience, posting_slots, default_hashtags, tiktok_username, auth_status,
                    followers, posts_per_day, status, video_dir, notes, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    item["code"],
                    item["name"],
                    item.get("name_zh", ""),
                    item["group_code"],
                    item["group_name"],
                    item.get("niche", ""),
                    item.get("content_direction", ""),
                    item.get("audience", ""),
                    ",".join(item.get("posting_slots", [])),
                    item.get("default_hashtags", ""),
                    "",
                    "未授权",
                    0,
                    int(item.get("posts_per_day", 3)),
                    "active",
                    str(video_dir),
                    item.get("notes", ""),
                    now_iso,
                    now_iso,
                ),
            )
            created += 1
    log_event("INFO", "db", f"初始化 {created} 个账号")
    return created


def list_accounts(active_only: bool = False) -> list[sqlite3.Row]:
    sql = "SELECT * FROM accounts"
    if active_only:
        sql += " WHERE status = 'active'"
    return query(sql + " ORDER BY code")


def get_account(account_id: int) -> sqlite3.Row | None:
    return query_one("SELECT * FROM accounts WHERE id = ?", (account_id,))


def get_account_by_code(code: str) -> sqlite3.Row | None:
    return query_one("SELECT * FROM accounts WHERE code = ?", (code,))


def next_account_code() -> str:
    row = query_one("SELECT code FROM accounts ORDER BY code DESC LIMIT 1")
    if not row:
        return "MX01"
    digits = "".join(ch for ch in str(row["code"]) if ch.isdigit())
    return f"MX{int(digits) + 1 if digits else 1:02d}"


def create_account(payload: dict) -> int:
    now_iso = config.now_iso()
    video_dir = payload.get("video_dir") or str(config.output_root() / payload["code"])
    Path(video_dir).mkdir(parents=True, exist_ok=True)
    new_id = execute(
        """
        INSERT INTO accounts (
            code, name, name_zh, group_code, group_name, niche, content_direction, audience,
            posting_slots, default_hashtags, tiktok_username, auth_status, followers,
            posts_per_day, status, video_dir, notes, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            payload["code"],
            payload["name"],
            payload.get("name_zh", ""),
            payload.get("group_code", "A"),
            payload.get("group_name", ""),
            payload.get("niche", ""),
            payload.get("content_direction", ""),
            payload.get("audience", ""),
            payload.get("posting_slots", ""),
            payload.get("default_hashtags", ""),
            payload.get("tiktok_username", ""),
            payload.get("auth_status", "未授权"),
            int(payload.get("followers", 0) or 0),
            int(payload.get("posts_per_day", 3)),
            payload.get("status", "active"),
            video_dir,
            payload.get("notes", ""),
            now_iso,
            now_iso,
        ),
    )
    log_event("INFO", "accounts", f"新建账号 {payload['code']}")
    return int(new_id)


def update_account(account_id: int, payload: dict) -> None:
    execute(
        """
        UPDATE accounts SET
            name=?, name_zh=?, group_code=?, group_name=?, niche=?, content_direction=?,
            audience=?, posting_slots=?, default_hashtags=?, tiktok_username=?, auth_status=?,
            followers=?, posts_per_day=?, status=?, video_dir=?, notes=?, updated_at=?
        WHERE id = ?
        """,
        (
            payload["name"],
            payload.get("name_zh", ""),
            payload.get("group_code", "A"),
            payload.get("group_name", ""),
            payload.get("niche", ""),
            payload.get("content_direction", ""),
            payload.get("audience", ""),
            payload.get("posting_slots", ""),
            payload.get("default_hashtags", ""),
            payload.get("tiktok_username", ""),
            payload.get("auth_status", "未授权"),
            int(payload.get("followers", 0) or 0),
            int(payload.get("posts_per_day", 3)),
            payload.get("status", "active"),
            payload.get("video_dir", ""),
            payload.get("notes", ""),
            config.now_iso(),
            account_id,
        ),
    )


def delete_account(account_id: int) -> None:
    row = get_account(account_id)
    execute("DELETE FROM accounts WHERE id = ?", (account_id,))
    if row:
        log_event("WARN", "accounts", f"删除账号 {row['code']}")


# ------------------------------------------------------------------ 网络配置

def get_network() -> sqlite3.Row:
    row = query_one("SELECT * FROM network_config WHERE id = 1")
    if row is None:
        execute("INSERT OR IGNORE INTO network_config (id, updated_at) VALUES (1, ?)", (config.now_iso(),))
        row = query_one("SELECT * FROM network_config WHERE id = 1")
    return row


def save_network(payload: dict, password: str = "") -> None:
    password_enc = security.encrypt(password) if password else None
    if password_enc:
        execute(
            """
            UPDATE network_config SET proxy_type=?, host=?, port=?, username=?, password_enc=?,
                enabled=?, expected_country=?, notes=?, updated_at=? WHERE id = 1
            """,
            (
                payload["proxy_type"],
                payload["host"],
                int(payload["port"]),
                payload.get("username", ""),
                password_enc,
                int(bool(payload.get("enabled"))),
                payload.get("expected_country", "MX"),
                payload.get("notes", ""),
                config.now_iso(),
            ),
        )
    else:
        execute(
            """
            UPDATE network_config SET proxy_type=?, host=?, port=?, username=?,
                enabled=?, expected_country=?, notes=?, updated_at=? WHERE id = 1
            """,
            (
                payload["proxy_type"],
                payload["host"],
                int(payload["port"]),
                payload.get("username", ""),
                int(bool(payload.get("enabled"))),
                payload.get("expected_country", "MX"),
                payload.get("notes", ""),
                config.now_iso(),
            ),
        )


def get_network_password() -> str:
    row = query_one("SELECT password_enc FROM network_config WHERE id = 1")
    if not row or not row["password_enc"]:
        return ""
    try:
        return security.decrypt(row["password_enc"])
    except Exception:
        return ""


# ------------------------------------------------------------------ 网络监控记录

def log_network_check(result: dict, mode: str = "直连", note: str = "") -> None:
    execute(
        """
        INSERT INTO network_logs (checked_at, mode, online, ip, country, country_code, latency_ms, note)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            config.now_iso(),
            mode,
            1 if result.get("ok") else 0,
            result.get("ip", ""),
            result.get("country", ""),
            result.get("country_code", ""),
            int(result.get("latency_ms", 0) or 0),
            note or ("" if result.get("ok") else str(result.get("error", ""))[:200]),
        ),
    )


def network_history(limit: int = 30) -> list[sqlite3.Row]:
    return query("SELECT * FROM network_logs ORDER BY id DESC LIMIT ?", (limit,))


# ------------------------------------------------------------------ 任务

def task_row(task_id: int) -> sqlite3.Row | None:
    return query_one(
        """
        SELECT t.*, a.code AS account_code, a.name AS account_name, a.name_zh AS account_name_zh,
               a.group_code, a.content_direction, a.posting_slots, a.video_dir, a.default_hashtags
        FROM tasks t JOIN accounts a ON a.id = t.account_id WHERE t.id = ?
        """,
        (task_id,),
    )


def tasks_for_day(day: str) -> list[sqlite3.Row]:
    return query(
        """
        SELECT t.*, a.code AS account_code, a.name_zh AS account_name_zh
        FROM tasks t JOIN accounts a ON a.id = t.account_id
        WHERE t.task_date = ? ORDER BY a.code, t.seq
        """,
        (day,),
    )


def set_task(task_id: int, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = config.now_iso()
    cols = ", ".join(f"{k} = ?" for k in fields)
    execute(f"UPDATE tasks SET {cols} WHERE id = ?", (*fields.values(), task_id))


# ------------------------------------------------------------------ TikTok 应用凭据与授权

def get_tiktok_app() -> sqlite3.Row:
    row = query_one("SELECT * FROM tiktok_app WHERE id = 1")
    if row is None:
        execute("INSERT OR IGNORE INTO tiktok_app (id, updated_at) VALUES (1, ?)", (config.now_iso(),))
        row = query_one("SELECT * FROM tiktok_app WHERE id = 1")
    return row


def save_tiktok_app(client_key: str, client_secret: str, redirect_uri: str) -> None:
    get_tiktok_app()
    secret_enc = security.encrypt(client_secret) if client_secret else ""
    if secret_enc:
        execute(
            "UPDATE tiktok_app SET client_key=?, client_secret_enc=?, redirect_uri=?, updated_at=? WHERE id = 1",
            (client_key, secret_enc, redirect_uri, config.now_iso()),
        )
    else:
        execute(
            "UPDATE tiktok_app SET client_key=?, redirect_uri=?, updated_at=? WHERE id = 1",
            (client_key, redirect_uri, config.now_iso()),
        )


def get_tiktok_secret() -> str:
    row = query_one("SELECT client_secret_enc FROM tiktok_app WHERE id = 1")
    if not row or not row["client_secret_enc"]:
        return ""
    try:
        return security.decrypt(row["client_secret_enc"])
    except Exception:
        return ""


def save_token(account_id: int, open_id: str, access_token: str, refresh_token: str,
               expires_at: str, scope: str) -> None:
    execute(
        """
        INSERT INTO tiktok_tokens (account_id, open_id, access_token_enc, refresh_token_enc, expires_at, scope, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(account_id) DO UPDATE SET open_id=excluded.open_id, access_token_enc=excluded.access_token_enc,
            refresh_token_enc=excluded.refresh_token_enc, expires_at=excluded.expires_at,
            scope=excluded.scope, updated_at=excluded.updated_at
        """,
        (
            account_id, open_id, security.encrypt(access_token), security.encrypt(refresh_token),
            expires_at, scope, config.now_iso(),
        ),
    )


def get_token(account_id: int) -> dict | None:
    row = query_one("SELECT * FROM tiktok_tokens WHERE account_id = ?", (account_id,))
    if not row:
        return None
    item = dict(row)
    for field in ("access_token_enc", "refresh_token_enc"):
        value = item.get(field) or ""
        item[field.replace("_enc", "")] = security.decrypt(value) if value else ""
    return item


def delete_token(account_id: int) -> None:
    execute("DELETE FROM tiktok_tokens WHERE account_id = ?", (account_id,))
