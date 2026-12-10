"""云端运行适配层（只给 Streamlit Community Cloud 用；本地运行自动跳过）。

原理：Streamlit Cloud 没有持久磁盘，所以把整个 SQLite 库放在 Cloudflare KV 里，
通过自家 Worker（带共享密钥）读写。启动时拉取、每次 commit 后回写。
本地运行时 MFS_CLOUD 不为 1，本模块什么都不做，行为与原来完全一致。
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

def _secrets_section() -> dict:
    """读 secrets 的 [mfs] 段。

    刻意不优先走 st.secrets：在没有 secrets 文件的环境里，Streamlit 会往页面里塞一条
    “No secrets found” 错误，抢在 set_page_config 之前执行会让整页报
    StreamlitSetPageConfigMustBeFirstCommandError。
    所以先按文件读，实在找不到、又确实在云端容器里，才回退到 st.secrets。
    """
    try:
        import tomllib
    except Exception:  # pragma: no cover
        return {}
    import glob

    here = Path.cwd()
    cands = [
        here / ".streamlit" / "secrets.toml",
        here.parent / ".streamlit" / "secrets.toml",
        Path.home() / ".streamlit" / "secrets.toml",
    ]
    cands += [Path(p) for p in glob.glob("/mount/src/*/.streamlit/secrets.toml")]
    cands += [Path(p) for p in glob.glob("/mount/src/*/*/.streamlit/secrets.toml")]
    for p in cands:
        try:
            if p.exists():
                data = tomllib.loads(p.read_text(encoding="utf-8"))
                sec = data.get("mfs") or {}
                if sec:
                    print(f"[cloudsync] secrets 来自 {p}", file=getattr(sys, "__stderr__", sys.stderr), flush=True)
                    return sec
        except Exception:
            continue

    # 云端兜底：只有容器特征存在时才碰 st.secrets，避免本地触发那条错误提示
    if Path("/mount/src").exists() or Path("/home/adminuser").exists():
        try:
            import streamlit as st

            sec = st.secrets.get("mfs", {})
            if sec:
                return dict(sec)
        except Exception:
            pass
    return {}


_SECRETS_CACHE: dict | None = None


def _from_secrets(name: str) -> str:
    """优先环境变量，其次 secrets.toml 的 [mfs] 段。"""
    global _SECRETS_CACHE
    val = os.environ.get(name, "").strip()
    if val:
        return val
    if _SECRETS_CACHE is None:
        _SECRETS_CACHE = _secrets_section()
    sec = _SECRETS_CACHE
    mapped = {
        "MFS_WORKER_URL": sec.get("worker_url", ""),
        "MFS_WORKER_KEY": sec.get("worker_key", ""),
        "MFS_CLOUD": "1" if sec.get("cloud") else "",
    }
    return str(mapped.get(name, "") or "").strip()


WORKER = _from_secrets("MFS_WORKER_URL").rstrip("/")
KEY = _from_secrets("MFS_WORKER_KEY")
ENABLED = (_from_secrets("MFS_CLOUD") or "0") == "1" and bool(WORKER and KEY)

_LOCK = threading.RLock()
_last_flush = 0.0
_last_sha = ""
_DB_PATH: Path | None = None
LAST_ERROR = ""  # 供页面自检展示（不含密钥）
_SYNC_OK = False  # 本次启动是否成功从云端拿到了最新库
_NOTED = set()


def _warn_once_not_synced() -> None:
    if "nosync" in _NOTED:
        return
    _NOTED.add("nosync")
    _log("本次启动未拿到云端最新库（网络失败），已停用回写，避免覆盖云端数据")


def _log(msg: str) -> None:
    global LAST_ERROR
    LAST_ERROR = msg
    # 必须写原始 stderr：Streamlit 会把 sys.stderr 的写入当成页面元素，
    # 在 set_page_config 之前触发就会整页报错。
    stream = getattr(sys, "__stderr__", None) or sys.stderr
    try:
        print(f"[cloudsync] {msg}", file=stream, flush=True)
    except Exception:
        pass


def _request(method: str, path: str, data: bytes | None = None, timeout: int = 60):
    url = f"{WORKER}{path}"
    req = urllib.request.Request(url, data=data, method=method)
    # 密钥走请求头，避免部分边缘节点重写查询串后鉴权失败
    req.add_header("x-mfs-key", KEY)
    req.add_header("user-agent", "MFS-CloudSync/1.0")
    if data is not None:
        req.add_header("content-type", "application/octet-stream")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()[:300]
        except Exception:
            body = b""
        _log(f"{method} {path} 被拒：{exc.code} {body!r}")
        raise


def _target_path() -> Path:
    explicit = os.environ.get("MFS_DB_PATH")
    if explicit:
        return Path(explicit)
    return Path(tempfile.gettempdir()) / "mfs_cloud" / "faith_studio.db"


def pull(timeout: int = 90) -> bool:
    """从云端拉取整库；本地已有同名且 sha 一致则跳过。"""
    global _DB_PATH, _last_sha, _SYNC_OK
    target = _target_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        status, headers, body = _request("GET", "/db", timeout=timeout)
    except Exception as exc:
        _log(f"拉取云端数据库失败（继续用本地缓存）：{exc}")
        return False
    if status == 404:
        _log("云端还没有数据库，按空库启动（首次初始化会生成并回写）")
        _SYNC_OK = True  # 云端确实是空的，允许首次写入
        return False
    if status != 200 or not body:
        _log(f"拉取返回异常状态 {status}")
        return False
    remote_sha = headers.get("x-mfs-sha256") or headers.get("X-Mfs-Sha256") or ""
    _last_sha = remote_sha
    if target.exists():
        import hashlib

        local = hashlib.sha256(target.read_bytes()).hexdigest()
        if remote_sha and local == remote_sha:
            _DB_PATH = target
            _SYNC_OK = True
            _log("本地缓存与云端一致，直接使用")
            return True
    tmp = target.with_suffix(".pulling")
    tmp.write_bytes(body)
    for suffix in ("-wal", "-shm"):
        stale = Path(str(target) + suffix)
        if stale.exists():
            stale.unlink()
    if target.exists():
        shutil.copy2(target, target.with_suffix(".prev"))
    os.replace(tmp, target)
    _DB_PATH = target
    _SYNC_OK = True
    _log(f"已从云端拉取数据库 {len(body)} 字节")
    return True


def flush(force: bool = False, min_interval: float = 1.5) -> bool:
    """把本地整库回写到云端（先 checkpoint，把 WAL 合并进主文件）。"""
    global _last_flush, _last_sha
    if not ENABLED:
        return False
    if not _SYNC_OK:
        # 本次启动没拿到云端最新库（网络失败），手里只是旧的本地缓存。
        # 这时绝不能回写，否则会用过期数据覆盖云端。
        _warn_once_not_synced()
        return False
    with _LOCK:
        if not force and (time.time() - _last_flush) < min_interval:
            return False
        target = _DB_PATH or _target_path()
        if not target.exists():
            return False
        try:
            tmp_conn = sqlite3.connect(str(target), timeout=10)
            try:
                tmp_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                tmp_conn.close()
        except Exception as exc:
            _log(f"checkpoint 失败：{exc}")
        body = target.read_bytes()
        try:
            status, _headers, resp = _request("PUT", "/db", data=body, timeout=90)
        except Exception as exc:
            _log(f"回写云端失败：{exc}")
            return False
        if status != 200:
            _log(f"回写返回 {status}：{resp[:120]!r}")
            return False
        _last_flush = time.time()
        _log(f"已回写云端 {len(body)} 字节")
        return True


if ENABLED:
    if pull():
        os.environ["MFS_DB_PATH"] = str(_DB_PATH)
    else:
        fallback = _target_path()
        fallback.parent.mkdir(parents=True, exist_ok=True)
        os.environ["MFS_DB_PATH"] = str(fallback)
        _DB_PATH = fallback

    _real_connect = sqlite3.connect

    class _SyncConnection(sqlite3.Connection):
        """每次 commit 之后触发一次整库回写。"""

        def commit(self):  # noqa: D102
            super().commit()
            try:
                flush()
            except Exception as exc:  # 回写失败绝不影响业务
                _log(f"commit 后回写异常：{exc}")

    def _patched_connect(database, *args, **kwargs):
        if isinstance(database, (str, os.PathLike)) and "factory" not in kwargs:
            if str(database) == os.environ.get("MFS_DB_PATH", ""):
                kwargs["factory"] = _SyncConnection
        return _real_connect(database, *args, **kwargs)

    sqlite3.connect = _patched_connect  # type: ignore[assignment]
    atexit.register(lambda: flush(force=True))
    _log(f"云端模式已启用，Worker={WORKER}，密钥长度={len(KEY)}，库路径={os.environ.get('MFS_DB_PATH')}")


def asset_key(path) -> str:
    """本地路径 → KV 里的素材 key（videos/… 、images/… 、subtitles/…）。

    库里存的是 Windows 绝对路径（`E:\\…\\06_视频成品\\MX01\\…`），而云端是 Linux。
    所以先统一分隔符再切分，否则在云上只能得到文件名，拼出来的 key 一定 404。
    """
    raw = str(path).replace("\\", "/")
    parts = [x for x in raw.split("/") if x]
    for anchor, prefix in (("06_视频成品", "videos"), ("08_图片素材", "images")):
        if anchor in parts:
            idx = parts.index(anchor)
            rel = "/".join(parts[idx + 1 :])
            if prefix == "videos" and rel.lower().endswith(".srt"):
                prefix = "subtitles"
            return prefix + "/" + rel
    return parts[-1] if parts else str(path)


def put_asset(path, data: bytes, timeout: int = 180) -> bool:
    """把本地生成的素材/成片写回 KV，这样容器重启后还在。"""
    if not ENABLED or not data:
        return False
    key = asset_key(path)
    if len(data) > 24 * 1024 * 1024:
        _log(f"素材超过 KV 单值上限，跳过上传：{key}")
        return False
    try:
        status, _headers, body = _request("PUT", "/asset/" + urllib.parse.quote(key), data=data, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        _log(f"上传素材失败 {key}：{exc}")
        return False
    if status != 200:
        _log(f"上传素材返回 {status}：{body[:120]!r}")
        return False
    _log(f"已上传素材 {key}（{len(data)} 字节）")
    return True


def list_assets(prefix: str, timeout: int = 60) -> list[dict]:
    """列出 KV 里某前缀下的对象（云端要把素材清单取回来才知道有什么）。"""
    if not ENABLED:
        return []
    try:
        status, _headers, body = _request("GET", "/assets?prefix=" + urllib.parse.quote(prefix), timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        _log(f"列素材失败 {prefix}：{exc}")
        return []
    if status != 200:
        _log(f"列素材返回 {status}")
        return []
    try:
        return json.loads(body.decode("utf-8")).get("keys") or []
    except Exception:  # noqa: BLE001
        return []


def fetch_asset(path, timeout: int = 120) -> bytes | None:
    """由服务端取素材字节。

    这样浏览器只跟 streamlit.app 通信，不再需要能访问 workers.dev，
    同时密钥也不会出现在页面上的媒体地址里。
    """
    if not ENABLED:
        return None
    key = asset_key(path)
    try:
        status, _headers, body = _request(
            "GET", "/asset/" + urllib.parse.quote(key), timeout=timeout
        )
    except Exception as exc:  # noqa: BLE001
        _log(f"取素材失败 {key}：{exc}")
        return None
    if status != 200 or not body:
        _log(f"取素材返回异常 {key}：{status}")
        return None
    return body


def display_url(path) -> str:
    """把本地素材路径映射成云端可播放地址；非云端模式原样返回本地路径。"""
    if not ENABLED:
        return str(path)
    return f"{WORKER}/asset/{urllib.parse.quote(asset_key(path))}?k={urllib.parse.quote(KEY)}"
