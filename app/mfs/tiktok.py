"""TikTok 官方开放接口（Content Posting API）接入。

只对接免费官方接口，不使用任何第三方代发、不模拟点击、不绕过验证码：
- OAuth 2.0 授权（Authorization Code + PKCE 简化版：state 防伪）
- Direct Post（直接发布）/ 草稿上传（Upload to inbox）
- 发布状态查询
- 用户信息与视频数据（播放/点赞/评论/分享）

注意（写死在界面里，避免误解）：
- 必须先有 TikTok for Developers 应用，并通过审核拿到 client_key / client_secret；
- 未审核通过的应用只能发草稿（inbox），不能公开直发；
- 没有凭据时，软件只做「人工发布模式」，不会伪造发布成功。
"""

from __future__ import annotations

import csv
import json
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import requests

from . import config, db, services

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
API = "https://open.tiktokapis.com/v2"
SCOPES = "user.info.basic,user.info.stats,video.list,video.upload,video.publish"
DEFAULT_REDIRECT = "http://127.0.0.1:8787/callback"


def app_config() -> dict[str, Any]:
    row = db.get_tiktok_app()
    return {
        "client_key": row["client_key"] or "",
        "has_secret": bool(row["client_secret_enc"]),
        "redirect_uri": row["redirect_uri"] or DEFAULT_REDIRECT,
        "configured": bool(row["client_key"] and row["client_secret_enc"]),
    }


def save_app(client_key: str, client_secret: str, redirect_uri: str) -> tuple[bool, str]:
    if not client_key.strip():
        return False, "client_key 不能为空"
    db.save_tiktok_app(client_key.strip(), client_secret.strip(), redirect_uri.strip() or DEFAULT_REDIRECT)
    db.log_event("INFO", "tiktok", "保存 TikTok 应用凭据")
    return True, "TikTok 应用凭据已保存" + ("（secret 已加密）" if client_secret.strip() else "（未修改 secret）")


def authorize_url(account_code: str) -> tuple[bool, str]:
    cfg = app_config()
    if not cfg["configured"]:
        return False, "还没有填写 client_key / client_secret，无法生成授权链接"
    state = f"{account_code}:{secrets.token_urlsafe(12)}"
    db.set_state(f"tt_state_{account_code}", state)
    query = urlencode({
        "client_key": cfg["client_key"],
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": cfg["redirect_uri"],
        "state": state,
    })
    return True, f"{AUTH_URL}?{query}"


def exchange_code(account_code: str, code: str, state: str) -> tuple[bool, str]:
    expected = db.get_state(f"tt_state_{account_code}", "")
    if expected and state != expected:
        return False, "state 校验失败（可能不是本机发起的授权），已拒绝"
    cfg = app_config()
    secret = db.get_tiktok_secret()
    if not cfg["configured"]:
        return False, "应用凭据不完整"
    payload = {
        "client_key": cfg["client_key"],
        "client_secret": secret,
        "code": code,
        "grant_type": "authorization_code",
        "redirect_uri": cfg["redirect_uri"],
    }
    try:
        resp = requests.post(TOKEN_URL, data=payload, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=20)
        data = resp.json()
    except Exception as exc:
        return False, f"换取 token 失败：{exc}"
    if data.get("error") or not data.get("access_token"):
        return False, f"TikTok 返回错误：{data.get('error_description') or data}"

    account = db.get_account_by_code(account_code)
    if not account:
        return False, f"账号 {account_code} 不存在"
    expires = (config.now() + timedelta(seconds=int(data.get("expires_in", 86400)))).replace(microsecond=0).isoformat()
    db.save_token(
        int(account["id"]), data.get("open_id", ""), data.get("access_token", ""),
        data.get("refresh_token", ""), expires, data.get("scope", SCOPES),
    )
    db.update_account(int(account["id"]), {"auth_status": "已授权"})
    db.log_event("INFO", "tiktok", f"{account_code} 授权成功（open_id {data.get('open_id','')[:8]}…）")
    return True, f"{account_code} 授权成功"


def refresh(account_id: int) -> tuple[bool, str]:
    token = db.get_token(account_id)
    if not token or not token.get("refresh_token"):
        return False, "没有可刷新的 refresh_token"
    cfg = app_config()
    payload = {
        "client_key": cfg["client_key"],
        "client_secret": db.get_tiktok_secret(),
        "grant_type": "refresh_token",
        "refresh_token": token["refresh_token"],
    }
    try:
        data = requests.post(TOKEN_URL, data=payload, timeout=20).json()
    except Exception as exc:
        return False, f"刷新失败：{exc}"
    if not data.get("access_token"):
        return False, f"刷新被拒绝：{data.get('error_description') or data}"
    expires = (config.now() + timedelta(seconds=int(data.get("expires_in", 86400)))).replace(microsecond=0).isoformat()
    db.save_token(account_id, token.get("open_id", ""), data["access_token"],
                  data.get("refresh_token", token["refresh_token"]), expires, data.get("scope", ""))
    return True, "token 已刷新"


def _headers(account_id: int) -> dict[str, str] | None:
    token = db.get_token(account_id)
    if not token or not token.get("access_token"):
        return None
    return {"Authorization": f"Bearer {token['access_token']}", "Content-Type": "application/json; charset=UTF-8"}


def user_info(account_id: int) -> dict[str, Any]:
    headers = _headers(account_id)
    if not headers:
        return {"ok": False, "error": "未授权"}
    try:
        resp = requests.get(f"{API}/user/info/?fields=open_id,display_name,follower_count,likes_count,video_count",
                            headers=headers, timeout=20)
        data = resp.json()
        if data.get("error", {}).get("code") not in (None, "ok"):
            return {"ok": False, "error": data["error"]}
        return {"ok": True, "data": data.get("data", {}).get("user", {})}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}


def init_direct_post(account_id: int, video_path: str, title: str, privacy: str = "SELF_ONLY") -> dict[str, Any]:
    """初始化直发。privacy_level 默认 SELF_ONLY（仅自己可见），审核通过后再改 PUBLIC_TO_EVERYONE。"""
    headers = _headers(account_id)
    if not headers:
        return {"ok": False, "error": "该账号未授权"}
    size = services_path_size(video_path)
    payload = {
        "post_info": {
            "title": title[:2200],
            "privacy_level": privacy,
            "disable_duet": False,
            "disable_comment": False,
            "disable_stitch": False,
        },
        "source_info": {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": size, "total_chunk_count": 1},
    }
    try:
        resp = requests.post(f"{API}/post/publish/video/init/", headers=headers, json=payload, timeout=25)
        data = resp.json()
    except Exception as exc:
        return {"ok": False, "error": f"请求失败：{exc}"}
    if data.get("error", {}).get("code") not in (None, "ok"):
        return {"ok": False, "error": data.get("error")}
    return {"ok": True, "data": data.get("data", {})}


def upload_file(upload_url: str, video_path: str) -> dict[str, Any]:
    try:
        size = services_path_size(video_path)
        with open(video_path, "rb") as fh:
            resp = requests.put(
                upload_url, data=fh,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Range": f"bytes 0-{size - 1}/{size}",
                    "Content-Length": str(size),
                },
                timeout=600,
            )
        if resp.status_code in (200, 201, 206):
            return {"ok": True}
        return {"ok": False, "error": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:200]}


def publish_status(account_id: int, publish_id: str) -> dict[str, Any]:
    headers = _headers(account_id)
    if not headers:
        return {"ok": False, "error": "未授权"}
    try:
        data = requests.post(f"{API}/post/publish/status/fetch/", headers=headers,
                             json={"publish_id": publish_id}, timeout=25).json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}
    if data.get("error", {}).get("code") not in (None, "ok"):
        return {"ok": False, "error": data.get("error")}
    return {"ok": True, "data": data.get("data", {})}


def video_list(account_id: int, limit: int = 20) -> dict[str, Any]:
    headers = _headers(account_id)
    if not headers:
        return {"ok": False, "error": "未授权"}
    try:
        data = requests.post(
            f"{API}/video/list/?fields=id,title,view_count,like_count,comment_count,share_count,create_time,duration",
            headers=headers, json={"max_count": min(limit, 20)}, timeout=25,
        ).json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}
    if data.get("error", {}).get("code") not in (None, "ok"):
        return {"ok": False, "error": data.get("error")}
    return {"ok": True, "videos": data.get("data", {}).get("videos", [])}


def services_path_size(path: str) -> int:
    from pathlib import Path

    p = Path(path)
    return p.stat().st_size if p.exists() else 0


def publish_job(job_id: int, privacy: str = "SELF_ONLY") -> tuple[bool, str]:
    """真正调用官方接口发布一条成品（人工点一次，不会自动批量发）。"""
    job = db.query_one("SELECT * FROM publish_jobs WHERE id = ?", (job_id,))
    if not job:
        return False, "发布任务不存在"
    video = db.query_one("SELECT * FROM videos WHERE id = ?", (job["video_id"],))
    if not video or not video["file_path"]:
        return False, "找不到对应的成品视频"
    account_id = int(job["account_id"])
    token = db.get_token(account_id)
    if not token:
        return False, "该账号还没有授权 TikTok 官方接口，只能走人工发布"

    title = video["file_path"].rsplit("\\", 1)[-1]
    script = db.query_one(
        "SELECT title_es, hashtags FROM scripts WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (video["task_id"],),
    )
    if script:
        title = f"{script['title_es']}\n{(script['hashtags'] or '')}"[:2200]

    init = init_direct_post(account_id, video["file_path"], title, privacy)
    if not init.get("ok"):
        db.execute("UPDATE publish_jobs SET status='失败', error=?, updated_at=? WHERE id=?",
                   (str(init.get("error"))[:300], config.now_iso(), job_id))
        return False, f"初始化发布失败：{init.get('error')}"

    upload_url = init["data"].get("upload_url", "")
    publish_id = init["data"].get("publish_id", "")
    up = upload_file(upload_url, video["file_path"])
    if not up.get("ok"):
        db.execute("UPDATE publish_jobs SET status='失败', error=?, updated_at=? WHERE id=?",
                   (str(up.get("error"))[:300], config.now_iso(), job_id))
        return False, f"视频上传失败：{up.get('error')}"

    db.execute(
        "UPDATE publish_jobs SET status='已提交', post_id=?, updated_at=? WHERE id=?",
        (publish_id, config.now_iso(), job_id),
    )
    db.log_event("INFO", "tiktok", f"发布任务 {job_id} 已提交，publish_id={publish_id[:12]}…")
    return True, f"已提交官方接口（publish_id {publish_id[:12]}…），稍后可在「发布记录」刷新状态"


def refresh_job_status(job_id: int) -> tuple[bool, str]:
    job = db.query_one("SELECT * FROM publish_jobs WHERE id = ?", (job_id,))
    if not job:
        return False, "发布任务不存在"
    if not job["post_id"]:
        return False, "这条任务还没有提交到官方接口"
    result = publish_status(int(job["account_id"]), job["post_id"])
    if not result.get("ok"):
        return False, f"查询失败：{result.get('error')}"
    status = str(result["data"].get("status", ""))
    mapping = {
        "PUBLISH_COMPLETE": "已发布", "PROCESSING_UPLOAD": "上传中", "PROCESSING_DOWNLOAD": "处理中",
        "FAILED": "失败", "SEND_TO_USER_INBOX": "已入草稿箱",
    }
    display = mapping.get(status, status or "未知")
    db.execute("UPDATE publish_jobs SET status=?, error=?, updated_at=? WHERE id=?",
               (display, result["data"].get("fail_reason") or "", config.now_iso(), job_id))
    return True, f"官方状态：{status or '未知'}（本软件显示为「{display}」）"


def sync_metrics(day: str | None = None) -> tuple[bool, str]:
    """拉真实播放/点赞/评论/分享数据，只有授权账号才有；没有的就留空，不估算。"""
    day = day or config.today()
    accounts = db.query("SELECT * FROM accounts WHERE auth_status = '已授权'")
    if not accounts:
        return False, "没有任何已授权账号，平台数据暂不可用（不会用假数据填充）"
    saved = 0
    for account in accounts:
        result = video_list(int(account["id"]), limit=20)
        if not result.get("ok"):
            db.log_event("WARN", "tiktok", f"{account['code']} 数据同步失败：{result.get('error')}")
            continue
        for v in result.get("videos", []):
            db.execute(
                """
                INSERT INTO metrics (video_id, account_id, stat_date, views, likes, comments, shares, follows, raw)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(video_id, stat_date) DO UPDATE SET
                    views=excluded.views, likes=excluded.likes, comments=excluded.comments,
                    shares=excluded.shares, follows=excluded.follows, raw=excluded.raw
                """,
                (None, account["id"], day, int(v.get("view_count", 0)), int(v.get("like_count", 0)),
                 int(v.get("comment_count", 0)), int(v.get("share_count", 0)), 0, json.dumps(v, ensure_ascii=False)),
            )
            saved += 1
    if saved:
        db.log_event("INFO", "tiktok", f"同步平台数据 {saved} 条")
        return True, f"已同步 {saved} 条真实平台数据"
    return False, "官方接口没有返回数据（可能还没有已发布的视频）"


# ------------------------------------------------------------------ 人工发布清单

MANUAL_COLUMNS = ["账号", "序号", "计划时间", "成品路径", "标题(西语)", "旁白(西语)", "标签", "质检"]


def manual_rows(day: str | None = None) -> list[Any]:
    """今天所有已成品的视频，按账号+序号排序（人工发布用，绝不编造文案）。"""
    day = day or config.today()
    return db.query(
        """
        SELECT v.id AS video_id, v.file_path, v.qc_notes, t.seq, t.slot_time, a.code, a.name_zh,
               s.title_es, s.narration_es, s.hashtags
        FROM videos v JOIN tasks t ON t.id = v.task_id JOIN accounts a ON a.id = v.account_id
        LEFT JOIN scripts s ON s.task_id = t.id
        WHERE t.task_date = ? ORDER BY a.code, t.seq
        """,
        (day,),
    )


def export_manual_csv(day: str | None = None) -> Path:
    """导出发布清单 CSV（UTF-8 BOM，Excel 直接打开不乱码）。"""
    day = day or config.today()
    rows = manual_rows(day)
    target = config.dir_of("publish") / f"发布清单_{day}.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(MANUAL_COLUMNS)
        for r in rows:
            writer.writerow([r["code"], r["seq"], r["slot_time"] or "", r["file_path"],
                             r["title_es"] or "", r["narration_es"] or "", r["hashtags"] or "",
                             r["qc_notes"] or ""])
    db.log_event("INFO", "tiktok", f"导出人工发布清单 {len(rows)} 条 -> {target.name}")
    return target

