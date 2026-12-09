"""管理员身份验证（服务端校验）。

设计要点：
* 密码只保存 bcrypt 哈希（cost=12），代码里不存在任何明文或默认密码。
* 登录失败计数、锁定、会话全部落库，重启进程不清零。
* 会话 token 仅在浏览器 session_state 里，服务端只存 sha256 摘要；
  每次页面渲染都回库校验（是否吊销 / 是否过期 / 是否空闲超时）。
"""

from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any

import bcrypt

from . import config, db

# ---------------------------------------------------------------- 安全参数
IDLE_MINUTES = 30          # 空闲多久自动退出
ABSOLUTE_HOURS = 12       # 单次登录最长有效
MAX_FAILED = 5            # 连续失败几次锁账号
LOCK_MINUTES = 15         # 锁多久
IP_MAX_FAILED = 12        # 同一 IP 15 分钟内最多失败次数
IP_WINDOW_MINUTES = 15
MIN_PASSWORD_LEN = 10
BCRYPT_ROUNDS = 12

_DUMMY_HASH = bcrypt.hashpw(b"mfs-dummy-password", bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode()


# ---------------------------------------------------------------- 基础工具
def _iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- 密码哈希
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=BCRYPT_ROUNDS)).decode()


def verify_password(password: str, stored: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), stored.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    """返回不满足要求的原因；None 表示合格。"""
    if len(password or "") < MIN_PASSWORD_LEN:
        return f"密码至少 {MIN_PASSWORD_LEN} 位"
    if password.isdigit() or password.isalpha():
        return "密码需要同时包含字母和数字（可加符号）"
    weak = {"12345678910", "password123", "mexicofaith", "admin123456"}
    if password.lower() in weak:
        return "这个密码太常见，请换一个"
    return None


# ---------------------------------------------------------------- 账号
def admin_row(username: str | None = None) -> Any:
    if username:
        return db.query_one("SELECT * FROM admin_users WHERE username = ?", (username,))
    return db.query_one("SELECT * FROM admin_users ORDER BY id LIMIT 1")


def setup_required() -> bool:
    return db.scalar("SELECT COUNT(*) FROM admin_users", default=0) == 0


def list_admins() -> list[Any]:
    return db.query("SELECT username, must_change, failed_count, locked_until, created_at, last_login_at FROM admin_users ORDER BY id")


def create_admin(username: str, password: str, must_change: bool = False, source: str = "cli") -> None:
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    now = config.now_iso()
    db.execute(
        """
        INSERT INTO admin_users (username, password_hash, must_change, failed_count, locked_until,
                                 created_at, updated_at)
        VALUES (?, ?, ?, 0, NULL, ?, ?)
        ON CONFLICT(username) DO UPDATE SET
            password_hash = excluded.password_hash,
            must_change   = excluded.must_change,
            failed_count  = 0,
            locked_until  = NULL,
            updated_at    = excluded.updated_at
        """,
        (username.strip(), hash_password(password), 1 if must_change else 0, now, now),
    )
    audit("create_admin", username, f"must_change={int(must_change)} source={source}")


def set_password(username: str, new_password: str, must_change: bool = False, source: str = "ui") -> None:
    problem = password_problem(new_password)
    if problem:
        raise ValueError(problem)
    db.execute(
        "UPDATE admin_users SET password_hash = ?, must_change = ?, failed_count = 0, locked_until = NULL, updated_at = ? WHERE username = ?",
        (hash_password(new_password), 1 if must_change else 0, config.now_iso(), username),
    )
    revoke_all(username, reason="password_changed")
    audit("change_password", username, f"source={source}")


def change_password(username: str, old_password: str, new_password: str) -> tuple[bool, str]:
    row = admin_row(username)
    if not row or not verify_password(old_password, row["password_hash"]):
        audit("change_password_fail", username, "旧密码不正确")
        return False, "当前密码不正确"
    if old_password == new_password:
        return False, "新密码不能与当前密码相同"
    set_password(username, new_password, must_change=False, source="ui")
    return True, "密码已更新，其他已登录设备已退出"


def locked_seconds_left(username: str) -> int:
    row = admin_row(username)
    until = _parse(row["locked_until"]) if row else None
    if not until:
        return 0
    left = (until - config.now()).total_seconds()
    return int(left) if left > 0 else 0


def _ip_recent_failures(ip: str) -> int:
    if not ip:
        return 0
    since = _iso(config.now() - timedelta(minutes=IP_WINDOW_MINUTES))
    return int(
        db.scalar(
            "SELECT COUNT(*) FROM admin_audit WHERE action = 'login_fail' AND ip = ? AND at >= ?",
            (ip, since),
            default=0,
        )
    )


def check_credentials(username: str, password: str, ip: str = "") -> tuple[bool, str]:
    """校验用户名密码，含失败限流与锁定。"""
    username = (username or "").strip()

    # 先看来源 IP 是否在刷：无论用户名对不对都拦，防止拿假用户名撞库
    if _ip_recent_failures(ip) >= IP_MAX_FAILED:
        audit("login_blocked_ip", username, f"IP {IP_WINDOW_MINUTES} 分钟内失败过多", ip)
        return False, f"当前网络尝试次数过多，请 {IP_WINDOW_MINUTES} 分钟后再试"

    row = admin_row(username)
    if not row:
        verify_password(password or "", _DUMMY_HASH)  # 抹平时间差，避免枚举用户名
        audit("login_fail", username, "用户名不存在", ip)
        return False, "用户名或密码不正确"

    left = locked_seconds_left(username)
    if left > 0:
        audit("login_locked", username, f"锁定中，剩余 {left}s", ip)
        return False, f"失败次数过多，账号已锁定，请 {max(1, left // 60 + 1)} 分钟后再试"

    if not verify_password(password or "", row["password_hash"]):
        failed = int(row["failed_count"] or 0) + 1
        locked_until = None
        if failed >= MAX_FAILED:
            locked_until = _iso(config.now() + timedelta(minutes=LOCK_MINUTES))
            db.execute(
                "UPDATE admin_users SET failed_count = ?, locked_until = ?, updated_at = ? WHERE username = ?",
                (failed, locked_until, config.now_iso(), username),
            )
            audit("login_fail", username, f"第 {failed} 次失败，已锁定 {LOCK_MINUTES} 分钟", ip)
            return False, f"连续失败 {MAX_FAILED} 次，账号已锁定 {LOCK_MINUTES} 分钟"
        db.execute(
            "UPDATE admin_users SET failed_count = ?, updated_at = ? WHERE username = ?",
            (failed, config.now_iso(), username),
        )
        audit("login_fail", username, f"第 {failed} 次失败", ip)
        return False, f"用户名或密码不正确（还可尝试 {MAX_FAILED - failed} 次）"

    db.execute(
        "UPDATE admin_users SET failed_count = 0, locked_until = NULL, last_login_at = ?, updated_at = ? WHERE username = ?",
        (config.now_iso(), config.now_iso(), username),
    )
    audit("login_ok", username, "登录成功", ip)
    return True, "登录成功"


# ---------------------------------------------------------------- 会话
def start_session(username: str, ip: str = "", ua: str = "") -> str:
    token = secrets.token_urlsafe(32)
    now = config.now()
    db.execute(
        """INSERT INTO admin_sessions (token_hash, username, created_at, last_seen, expires_at, ip, ua, revoked)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
        (
            _token_hash(token),
            username,
            _iso(now),
            _iso(now),
            _iso(now + timedelta(hours=ABSOLUTE_HOURS)),
            ip or "",
            (ua or "")[:200],
        ),
    )
    # 顺手清理过期会话，避免表无限增长
    db.execute("DELETE FROM admin_sessions WHERE expires_at < ?", (_iso(now - timedelta(days=1)),))
    return token


def verify_session(token: str | None) -> Any:
    """服务端校验会话；有效则刷新 last_seen 并返回管理员行，否则返回 None。"""
    if not token:
        return None
    sess = db.query_one("SELECT * FROM admin_sessions WHERE token_hash = ?", (_token_hash(token),))
    if not sess or int(sess["revoked"] or 0) == 1:
        return None
    now = config.now()
    expires = _parse(sess["expires_at"])
    last_seen = _parse(sess["last_seen"])
    if not expires or now >= expires:
        revoke(token, reason="expired")
        return None
    if last_seen and (now - last_seen) > timedelta(minutes=IDLE_MINUTES):
        revoke(token, reason="idle_timeout")
        return None
    db.execute("UPDATE admin_sessions SET last_seen = ? WHERE token_hash = ?", (_iso(now), _token_hash(token)))
    row = admin_row(sess["username"])
    if not row:
        return None
    return row


def revoke(token: str | None, reason: str = "logout") -> None:
    if not token:
        return
    db.execute(
        "UPDATE admin_sessions SET revoked = 1 WHERE token_hash = ?",
        (_token_hash(token),),
    )
    audit("logout", "", reason)


def revoke_all(username: str, reason: str = "revoke_all") -> None:
    db.execute("UPDATE admin_sessions SET revoked = 1 WHERE username = ? AND revoked = 0", (username,))
    audit("revoke_all", username, reason)


def active_sessions() -> list[Any]:
    return db.query(
        "SELECT username, created_at, last_seen, expires_at, ip FROM admin_sessions WHERE revoked = 0 ORDER BY last_seen DESC LIMIT 20"
    )


# ---------------------------------------------------------------- 审计
def audit(action: str, username: str = "", detail: str = "", ip: str = "") -> None:
    try:
        db.execute(
            "INSERT INTO admin_audit (at, username, action, detail, ip) VALUES (?, ?, ?, ?, ?)",
            (config.now_iso(), username or "", action, detail or "", ip or ""),
        )
    except Exception:
        pass


def recent_audit(limit: int = 30) -> list[Any]:
    return db.query("SELECT * FROM admin_audit ORDER BY id DESC LIMIT ?", (limit,))
