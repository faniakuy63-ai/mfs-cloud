"""墨西哥静态网络中心：真实检测、异常暂停、恢复后再恢复任务、历史留痕。

设计取舍：
- 只检测，不轮换 IP、不切国家、不伪造位置；
- 检测走免费接口 ip-api.com（无需 Key），代理来自用户在界面里填的 socks5/http(s)；
- 网络异常时把今日“排队/进行中”任务转为“已暂停”，并记住“是网络导致暂停”；
- 网络恢复后先做一次复检（连续 2 次成功才算恢复），再把因网络暂停的任务放回排队。
"""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import config, db, services

MONITOR_SCRIPT = config.PROJECT_ROOT / "tools" / "network_monitor.py"
PID_FILE = config.DATA_DIR / "netmon.pid"
STOP_FILE = config.DATA_DIR / "netmon.stop"
CHECK_INTERVAL = 300  # 秒


def _state(key: str, default: str = "") -> str:
    return db.get_state(key, default)


def _set(key: str, value: str) -> None:
    db.set_state(key, value)


def run_check(use_proxy: bool | None = None, auto: bool = False) -> dict[str, Any]:
    """做一次真实检测，落库并按结果处理任务。auto=True 表示由自动监控触发。"""
    net = db.get_network()
    if use_proxy is None:
        use_proxy = bool(net["enabled"])
    mode = "代理" if use_proxy else "直连"

    result = services.public_ip_check(use_proxy=use_proxy)
    expected = (net["expected_country"] or "MX").upper()
    if result.get("ok"):
        cc = (result.get("country_code") or "").upper()
        result["expected_country"] = expected
        result["country_ok"] = cc == expected
        services.save_network_check(result)
        note = "" if result["country_ok"] else f"出口国家 {cc or '未知'}，与期望 {expected} 不一致"
    else:
        note = result.get("error", "")
        result["country_ok"] = False

    db.log_network_check(result, mode=mode, note=note)
    _set("net_last_check", config.now_iso())
    _set("net_last_ok", "1" if result.get("ok") else "0")
    _set("net_last_mode", mode)

    if result.get("ok"):
        _set("net_ok_streak", str(int(_state("net_ok_streak", "0") or 0) + 1))
        _set("net_offline_since", "")
        if _state("net_paused_tasks", "0") == "1" and int(_state("net_ok_streak", "0")) >= 2:
            _resume_after_network()
    else:
        _set("net_ok_streak", "0")
        if not _state("net_offline_since"):
            _set("net_offline_since", config.now_iso())
        _pause_for_network(note)

    result["auto"] = auto
    result["mode"] = mode
    result["checked_at"] = config.now_iso()
    return result


def _pause_for_network(reason: str) -> None:
    day = config.today()
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = '已暂停', updated_at = ?, error = ? "
            "WHERE task_date = ? AND status IN ('排队','进行中')",
            (config.now_iso(), f"网络异常：{reason}"[:200], day),
        )
        count = cur.rowcount
    if count:
        _set("net_paused_tasks", "1")
        _set("run_state", "网络异常暂停")
        db.log_event("WARN", "network", f"网络异常，暂停 {count} 条任务：{reason}"[:300])


def _resume_after_network() -> None:
    day = config.today()
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = '排队', error = NULL, updated_at = ? "
            "WHERE task_date = ? AND status = '已暂停' AND error LIKE '网络异常%'",
            (config.now_iso(), day),
        )
        count = cur.rowcount
    _set("net_paused_tasks", "0")
    if count:
        _set("run_state", "运行中")
        db.log_event("INFO", "network", f"网络恢复（连续 2 次检测通过），恢复 {count} 条任务")
    else:
        db.log_event("INFO", "network", "网络恢复（连续 2 次检测通过）")


def status() -> dict[str, Any]:
    net = db.get_network()
    last_ok = _state("net_last_ok", "")
    return {
        "configured": bool(net["host"] and net["port"]),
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
        "last_check": _state("net_last_check", net["last_check"] or ""),
        "last_ok": last_ok,
        "last_mode": _state("net_last_mode", ""),
        "ok_streak": int(_state("net_ok_streak", "0") or 0),
        "offline_since": _state("net_offline_since", ""),
        "paused_by_network": _state("net_paused_tasks", "0") == "1",
        "monitor_running": monitor_running(),
        "interval": CHECK_INTERVAL,
    }


def ensure_due_check() -> dict | None:
    """被界面调用：到了检测间隔就自动补一次检测（省得非技术用户手动点）。"""
    if _state("net_monitor_auto", "0") != "1":
        return None
    last = _state("net_last_check", "")
    if last:
        try:
            prev = datetime.fromisoformat(last)
            if config.now() - prev < timedelta(seconds=CHECK_INTERVAL):
                return None
        except Exception:
            pass
    return run_check(auto=True)


# ------------------------------------------------------------------ 后台监控进程

def monitor_running() -> bool:
    if not PID_FILE.exists():
        return False
    try:
        pid = int(PID_FILE.read_text().strip())
    except Exception:
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return str(pid) in (out.stdout or "")
    except Exception:
        return False


def start_monitor(interval: int = CHECK_INTERVAL) -> tuple[bool, str]:
    if monitor_running():
        return True, "后台监控已在运行"
    if not MONITOR_SCRIPT.exists():
        return False, "监控脚本缺失：tools\\network_monitor.py"
    python = Path(sys.executable)
    STOP_FILE.unlink(missing_ok=True)
    creation = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [str(python), "-X", "utf8", str(MONITOR_SCRIPT), "--interval", str(interval)],
        cwd=str(config.PROJECT_ROOT),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=creation,
    )
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    db.log_event("INFO", "network", f"启动后台网络监控（PID {proc.pid}，间隔 {interval}s）")
    return True, f"后台监控已启动（每 {interval // 60} 分钟检测一次）"


def stop_monitor() -> tuple[bool, str]:
    if not monitor_running():
        PID_FILE.unlink(missing_ok=True)
        return True, "后台监控未在运行"
    STOP_FILE.write_text("stop", encoding="utf-8")
    try:
        pid = int(PID_FILE.read_text().strip())
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as exc:
        return False, f"停止失败：{exc}"
    PID_FILE.unlink(missing_ok=True)
    db.log_event("WARN", "network", "停止后台网络监控")
    return True, "后台监控已停止"


def history(limit: int = 20) -> list[dict]:
    return [dict(r) for r in db.network_history(limit)]


def save_config(payload: dict, password: str = "") -> tuple[bool, str]:
    try:
        db.save_network(payload, password)
        db.log_event("INFO", "network", f"保存网络配置 {payload.get('proxy_type')}://{payload.get('host')}:{payload.get('port')}")
        return True, "网络配置已保存"
    except Exception as exc:
        return False, f"保存失败：{exc}"


def toggle_auto(enabled: bool) -> None:
    _set("net_monitor_auto", "1" if enabled else "0")


def auto_enabled() -> bool:
    return _state("net_monitor_auto", "0") == "1"


def _unused() -> None:  # 占位，避免 linters 抱怨 time 未使用
    time.sleep(0)
