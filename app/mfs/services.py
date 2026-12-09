"""业务服务层：系统启停、每日任务队列、账号视图与导入、环境与网络自检。

界面只调用这里，不直接写 SQL。
"""

from __future__ import annotations

import csv
import ctypes
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config, db

GROUP_OPTIONS: dict[str, str] = {
    "A": "每日祈祷（01–02）",
    "B": "耶稣安慰 · 困难 · 希望 · 宽恕（03–04）",
    "C": "圣经故事 · 耶稣生平 · 门徒（05–06）",
    "D": "神迹 · 信仰 · 救赎（07–08）",
    "E": "家庭祝福 · 感恩 · 平安 · 亲情（09–10）",
}

STATUS_OPTIONS = {"active": "启用", "paused": "暂停"}
AUTH_OPTIONS = ["未授权", "已授权", "待审核", "已过期"]
STAGES = ["选题", "脚本", "图片", "视频", "配音", "剪辑", "审核", "发布"]

CSV_COLUMNS = [
    "编号", "账号名称", "中文名", "主题组", "子定位", "内容方向", "目标受众",
    "发布时段", "默认标签", "TikTok用户名", "授权状态", "粉丝数", "每日条数", "状态",
]

_health_cache: dict[str, Any] = {}


# ------------------------------------------------------------------ 统计

def daily_plan_total() -> int:
    return int(db.scalar("SELECT SUM(posts_per_day) FROM accounts WHERE status = 'active'") or 0)


def console_snapshot(day: str | None = None) -> dict[str, Any]:
    day = day or config.today()
    accounts = int(db.scalar("SELECT COUNT(*) FROM accounts"))
    active = int(db.scalar("SELECT COUNT(*) FROM accounts WHERE status = 'active'"))
    tasks = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ?", (day,)))
    done = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ? AND status = '完成'", (day,)))
    failed = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ? AND status = '失败'", (day,)))
    queued = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ? AND status = '排队'", (day,)))
    running = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ? AND status = '进行中'", (day,)))
    paused = int(db.scalar("SELECT COUNT(*) FROM tasks WHERE task_date = ? AND status = '已暂停'", (day,)))
    # 成品按任务去重：同一条任务重跑（改字幕、重试）只算 1 条成品
    videos = int(db.scalar(
        "SELECT COUNT(*) FROM (SELECT MAX(v.id) FROM videos v JOIN tasks t ON t.id = v.task_id "
        "WHERE t.task_date = ? GROUP BY v.task_id)",
        (day,),
    ))
    published = int(db.scalar("SELECT COUNT(*) FROM publish_jobs WHERE status = '已发布' AND updated_at LIKE ?", (f"{day}%",)))
    plan = daily_plan_total()
    return {
        "day": day,
        "plan": plan,
        "accounts": accounts,
        "active": active,
        "tasks": tasks,
        "done": done,
        "failed": failed,
        "queued": queued,
        "running": running,
        "paused": paused,
        "videos": videos,
        "published": published,
        "run_state": db.get_state("run_state"),
        "progress": 0.0 if plan == 0 else min(done / plan, 1.0),
    }


# ------------------------------------------------------------------ 系统启停

def start_system() -> tuple[bool, str]:
    day = config.today()
    accounts = db.list_accounts(active_only=True)
    if not accounts:
        return False, "没有启用的账号，请先到「账号管理」启用账号。"

    created = 0
    now_iso = config.now_iso()
    with db.connect() as conn:
        for account in accounts:
            slots = [s.strip() for s in (account["posting_slots"] or "").split(",") if s.strip()]
            for seq in range(1, int(account["posts_per_day"]) + 1):
                exists = conn.execute(
                    "SELECT 1 FROM tasks WHERE account_id = ? AND task_date = ? AND seq = ?",
                    (account["id"], day, seq),
                ).fetchone()
                if exists:
                    continue
                conn.execute(
                    """
                    INSERT INTO tasks (account_id, task_date, seq, stage, status, slot_time, created_at, updated_at)
                    VALUES (?, ?, ?, '选题', '排队', ?, ?, ?)
                    """,
                    (
                        account["id"], day, seq,
                        slots[seq - 1] if seq - 1 < len(slots) else "",
                        now_iso, now_iso,
                    ),
                )
                created += 1

    db.set_state("run_state", "运行中")
    db.set_state("started_at", now_iso)
    msg = f"系统已启动，今日新增 {created} 条任务" if created else "系统已启动，今日任务已存在，未重复创建"
    db.log_event("INFO", "system", msg)
    return True, msg


def pause_tasks() -> tuple[bool, str]:
    day = config.today()
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = '已暂停', updated_at = ? WHERE task_date = ? AND status IN ('排队','进行中')",
            (config.now_iso(), day),
        )
    db.set_state("run_state", "已暂停")
    db.log_event("WARN", "system", f"暂停任务 {cur.rowcount} 条")
    return True, f"已暂停 {cur.rowcount} 条任务"


def resume_tasks() -> tuple[bool, str]:
    day = config.today()
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = '排队', error = CASE WHEN error LIKE '网络异常%' OR error LIKE '%SOCKS%' "
            "THEN NULL ELSE error END, updated_at = ? WHERE task_date = ? AND status = '已暂停'",
            (config.now_iso(), day),
        )
    db.set_state("run_state", "运行中")
    db.log_event("INFO", "system", f"恢复任务 {cur.rowcount} 条")
    return True, f"已恢复 {cur.rowcount} 条任务"


def stop_system() -> tuple[bool, str]:
    day = config.today()
    with db.connect() as conn:
        conn.execute(
            "UPDATE tasks SET status = '已暂停', updated_at = ? WHERE task_date = ? AND status IN ('排队','进行中')",
            (config.now_iso(), day),
        )
    db.set_state("run_state", "停止")
    db.log_event("WARN", "system", "系统已停止")
    return True, "系统已停止，未完成任务转为已暂停"


# ------------------------------------------------------------------ 账号

def account_rows(day: str | None = None) -> list[dict[str, Any]]:
    day = day or config.today()
    rows = db.query(
        """
        SELECT a.*,
            (SELECT COUNT(*) FROM tasks t WHERE t.account_id = a.id AND t.task_date = ?) AS tasks_today,
            (SELECT COUNT(*) FROM tasks t WHERE t.account_id = a.id AND t.task_date = ? AND t.status = '完成') AS tasks_done,
            (SELECT COUNT(*) FROM tasks t WHERE t.account_id = a.id AND t.task_date = ? AND t.status = '失败') AS tasks_failed,
            (SELECT t.stage FROM tasks t WHERE t.account_id = a.id AND t.task_date = ?
                AND t.status IN ('排队','进行中') ORDER BY t.seq LIMIT 1) AS current_stage
        FROM accounts a ORDER BY a.code
        """,
        (day, day, day, day),
    )
    result = []
    for row in rows:
        item = dict(row)
        item["tasks_today"] = int(item["tasks_today"] or 0)
        item["tasks_done"] = int(item["tasks_done"] or 0)
        item["tasks_failed"] = int(item["tasks_failed"] or 0)
        item["current_stage"] = item["current_stage"] or ("已完成" if item["tasks_done"] else "未开始")
        result.append(item)
    return result


def save_account(payload: dict, account_id: int | None = None) -> tuple[bool, str]:
    try:
        if account_id:
            db.update_account(account_id, payload)
            if payload.get("video_dir"):
                Path(payload["video_dir"]).mkdir(parents=True, exist_ok=True)
            db.log_event("INFO", "accounts", f"更新账号 {payload['code']}")
            return True, f"账号 {payload['code']} 已保存"
        new_id = db.create_account(payload)
        return True, f"账号 {payload['code']} 已创建（ID {new_id}）"
    except Exception as exc:
        db.log_event("ERROR", "accounts", f"保存失败：{exc}")
        return False, f"保存失败：{exc}"


def remove_account(account_id: int) -> tuple[bool, str]:
    row = db.get_account(account_id)
    if not row:
        return False, "账号不存在"
    db.delete_account(account_id)
    return True, f"账号 {row['code']} 已删除（磁盘上的视频文件保留）"


def next_account_code() -> str:
    """下一个可用编号（供界面新建账号时预填）。"""
    return db.next_account_code()


def write_template_csv() -> Path:
    target = config.dir_of("accounts") / "账号导入模板.csv"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        writer.writerow([
            "MX11", "Ejemplo de Cuenta", "示例账号", "A", "oración de prueba / 测试定位",
            "示例内容方向", "示例受众", "08:00,13:00,20:00", "#fe #Dios", "@ejemplo",
            "未授权", "0", "3", "active",
        ])
    return target


def export_accounts_csv() -> Path:
    target = config.dir_of("accounts") / "账号导出.csv"
    rows = db.list_accounts()
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(CSV_COLUMNS)
        for r in rows:
            writer.writerow([
                r["code"], r["name"], r["name_zh"] or "", r["group_code"], r["niche"] or "",
                r["content_direction"] or "", r["audience"] or "", r["posting_slots"] or "",
                r["default_hashtags"] or "", r["tiktok_username"] or "", r["auth_status"],
                r["followers"], r["posts_per_day"],
                "active" if r["status"] == "active" else "paused",
            ])
    return target


def import_accounts_csv(path: str | Path, overwrite: bool = True) -> tuple[bool, str]:
    """按编号导入/覆盖账号；编号不存在则新建。"""
    path = Path(path)
    if not path.exists():
        return False, f"文件不存在：{path}"
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = list(reader)
    except Exception as exc:
        return False, f"读取 CSV 失败：{exc}"

    if not rows:
        return False, "CSV 没有数据行"
    missing = [c for c in ("编号", "账号名称") if c not in rows[0]]
    if missing:
        return False, f"缺少必需列：{', '.join(missing)}（请用「下载导入模板」）"

    created = updated = skipped = 0
    for row in rows:
        code = (row.get("编号") or "").strip()
        name = (row.get("账号名称") or "").strip()
        if not code or not name:
            skipped += 1
            continue
        group_code = (row.get("主题组") or "A").strip().upper()[:1] or "A"
        payload = {
            "code": code,
            "name": name,
            "name_zh": (row.get("中文名") or "").strip(),
            "group_code": group_code,
            "group_name": GROUP_OPTIONS.get(group_code, group_code),
            "niche": (row.get("子定位") or "").strip(),
            "content_direction": (row.get("内容方向") or "").strip(),
            "audience": (row.get("目标受众") or "").strip(),
            "posting_slots": (row.get("发布时段") or "").strip(),
            "default_hashtags": (row.get("默认标签") or "").strip(),
            "tiktok_username": (row.get("TikTok用户名") or "").strip(),
            "auth_status": (row.get("授权状态") or "未授权").strip(),
            "followers": int(row.get("粉丝数") or 0) if str(row.get("粉丝数") or "0").strip().isdigit() else 0,
            "posts_per_day": int(row.get("每日条数") or 3) if str(row.get("每日条数") or "3").strip().isdigit() else 3,
            "status": "active" if (row.get("状态") or "active").strip() != "paused" else "paused",
        }
        existing = db.get_account_by_code(code)
        if existing and not overwrite:
            skipped += 1
            continue
        if existing:
            payload["video_dir"] = existing["video_dir"]
            ok, _ = save_account(payload, account_id=int(existing["id"]))
            updated += 1 if ok else 0
        else:
            ok, _ = save_account(payload)
            created += 1 if ok else 0

    db.log_event("INFO", "accounts", f"CSV 导入：新增 {created}，更新 {updated}，跳过 {skipped}")
    return True, f"导入完成：新增 {created} 个，更新 {updated} 个，跳过 {skipped} 行"


# ------------------------------------------------------------------ 环境检测

def _mem_total_gb() -> float:
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    try:
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return round(stat.ullTotalPhys / 1024**3, 1)
    except Exception:
        return 0.0


def _tool_version(binary: str, refresh: bool = False) -> dict[str, Any]:
    key = f"tool::{binary}"
    if not refresh and key in _health_cache:
        return _health_cache[key]
    info = {"ok": False, "version": "", "path": "", "error": ""}
    path = shutil.which(binary)
    if not path:
        info["error"] = "未安装或不在 PATH"
        _health_cache[key] = info
        return info
    try:
        out = subprocess.run(
            [path, "--version"], capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
        text = (out.stdout or out.stderr or "").strip().splitlines()
        info["ok"] = out.returncode == 0
        info["version"] = text[0][:90] if text else ""
        info["path"] = path
        if not info["ok"]:
            info["error"] = "命令返回非 0"
    except Exception as exc:
        info["error"] = str(exc)[:120]
    _health_cache[key] = info
    return info


def _python_package(name: str) -> dict[str, Any]:
    import importlib.util

    spec = importlib.util.find_spec(name)
    return {"ok": spec is not None, "path": getattr(spec, "origin", "") or ""}


def system_health(refresh: bool = False) -> dict[str, Any]:
    cfg = config.settings()
    usage = shutil.disk_usage(config.PROJECT_ROOT)
    db_size = config.DB_PATH.stat().st_size / 1024 / 1024 if config.DB_PATH.exists() else 0.0
    quick = "ok"
    try:
        row = db.query_one("PRAGMA quick_check")
        quick = row[0] if row else "unknown"
    except Exception as exc:
        quick = f"error: {exc}"

    tools = {
        "ffmpeg": _tool_version(cfg["free_tools"]["ffmpeg"], refresh),
        "ffprobe": _tool_version(cfg["free_tools"]["ffprobe"], refresh),
        "whisper": _tool_version(cfg["free_tools"]["whisper"], refresh),
        "piper": _tool_version(cfg["free_tools"]["piper"], refresh),
    }
    packages = {
        "torch": _python_package("torch"),
        "diffusers": _python_package("diffusers"),
        "whisper": _python_package("whisper"),
        "piper": _python_package("piper"),
    }
    return {
        "db_path": str(config.DB_PATH),
        "db_size_mb": round(db_size, 2),
        "db_check": quick,
        "disk_free_gb": round(usage.free / 1024**3, 1),
        "ram_gb": _mem_total_gb(),
        "cpu_cores": os.cpu_count() or 0,
        "python": sys.version.split()[0],
        "tools": tools,
        "packages": packages,
        "venv_ok": (config.PROJECT_ROOT / ".venv" / "Scripts" / "python.exe").exists(),
        "timezone": cfg["app"]["timezone"],
    }


def open_folder(path: str | Path) -> tuple[bool, str]:
    target = Path(path)
    if not target.exists():
        return False, f"目录不存在：{target}"
    try:
        if sys.platform == "win32":
            os.startfile(str(target))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True, f"已打开 {target}"
    except Exception as exc:
        return False, f"打开失败：{exc}"


# ------------------------------------------------------------------ 网络

def public_ip_check(use_proxy: bool = False, timeout: int = 8) -> dict[str, Any]:
    """检测公网出口 IP 与国家（免费接口 ip-api.com，无需 Key）。"""
    proxies = None
    if use_proxy:
        net = db.get_network()
        if not net["host"] or not net["port"]:
            return {"ok": False, "error": "尚未配置代理地址与端口"}
        password = db.get_network_password()
        auth = f"{net['username']}:{password}@" if net["username"] else ""
        url = f"{net['proxy_type']}://{auth}{net['host']}:{net['port']}"
        proxies = {"http": url, "https": url}

    started = datetime.now()
    try:
        import requests

        resp = requests.get(
            "http://ip-api.com/json/?fields=status,country,countryCode,query,isp",
            proxies=proxies, timeout=timeout,
        )
        data = resp.json()
        latency = int((datetime.now() - started).total_seconds() * 1000)
        if data.get("status") != "success":
            return {"ok": False, "error": f"接口返回异常：{data}"}
        return {
            "ok": True,
            "ip": data.get("query", ""),
            "country": data.get("country", ""),
            "country_code": data.get("countryCode", ""),
            "isp": data.get("isp", ""),
            "latency_ms": latency,
            "via_proxy": use_proxy,
        }
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:160]}


def network_summary() -> dict[str, Any]:
    net = db.get_network()
    configured = bool(net["host"] and net["port"])
    return {
        "configured": configured,
        "enabled": bool(net["enabled"]),
        "proxy_type": net["proxy_type"],
        "host": net["host"],
        "port": net["port"],
        "username": net["username"],
        "has_password": bool(net["password_enc"]),
        "expected_country": net["expected_country"],
        "last_ip": net["last_ip"],
        "last_country": net["last_country"],
        "last_latency_ms": net["last_latency_ms"],
        "last_check": net["last_check"],
        "updated_at": net["updated_at"],
    }


def save_network_check(result: dict[str, Any]) -> None:
    if not result.get("ok"):
        return
    db.execute(
        "UPDATE network_config SET last_ip=?, last_country=?, last_latency_ms=?, last_check=? WHERE id = 1",
        (result.get("ip", ""), result.get("country", ""), int(result.get("latency_ms", 0)), config.now_iso()),
    )


# ------------------------------------------------------------------ 数据统计

def stats_snapshot() -> dict[str, Any]:
    rows = db.query(
        """
        SELECT a.code, a.name, a.name_zh,
               COALESCE(SUM(m.views),0) AS views,
               COALESCE(SUM(m.likes),0) AS likes,
               COALESCE(SUM(m.comments),0) AS comments,
               COALESCE(SUM(m.shares),0) AS shares,
               COALESCE(SUM(m.follows),0) AS follows,
               COUNT(m.id) AS records
        FROM accounts a LEFT JOIN metrics m ON m.account_id = a.id
        GROUP BY a.id ORDER BY a.code
        """
    )
    totals = {
        "views": sum(int(r["views"]) for r in rows),
        "likes": sum(int(r["likes"]) for r in rows),
        "comments": sum(int(r["comments"]) for r in rows),
        "shares": sum(int(r["shares"]) for r in rows),
        "follows": sum(int(r["follows"]) for r in rows),
        "records": sum(int(r["records"]) for r in rows),
    }
    return {"rows": [dict(r) for r in rows], "totals": totals}
