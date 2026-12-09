"""全局配置：路径、时区、目标。

免费版原则：这里不存放任何 API Key 字段，因为整个软件不调用收费接口。
"""

from __future__ import annotations

import copy
import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_FILE = PROJECT_ROOT / "config" / "settings.json"
DATA_DIR = PROJECT_ROOT / "data"
# 默认仍是 data\faith_studio.db；仅测试/演练时可临时指定，不改动正式数据
DB_PATH = Path(os.environ.get("MFS_DB_PATH") or (DATA_DIR / "faith_studio.db"))

DEFAULT_PATHS: dict[str, str] = {
    "home": "00_主界面",
    "accounts": "01_账号管理",
    "network": "02_墨西哥网络",
    "video": "03_AI视频制作",
    "publish": "04_发布管理",
    "stats": "05_数据统计",
    "output": "06_视频成品",
    "logs": "07_系统日志",
    "images": "08_图片素材",
    "voice": "09_配音音频",
}

DEFAULTS: dict[str, Any] = {
    "app": {
        "name": "Mexico Faith Studio Free",
        "name_zh": "墨西哥信仰内容工作室 · 免费版",
        "version": "1.0.0",
        "stage": "第八阶段 · 整合 / 全量测试 / 打包交付",
        "timezone": "America/Mexico_City",
        "free_only": True,
    },
    "targets": {"account_total": 10, "posts_per_day": 3, "daily_video_target": 30, "test_days": 15},
    "paths": DEFAULT_PATHS,
    "video": {
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "codec": "libx264",
        "audio_codec": "aac",
        "container": "mp4",
    },
    "free_tools": {
        "ffmpeg": "ffmpeg",
        "ffprobe": "ffprobe",
        "whisper": "whisper",
        "piper": "piper",
        "note": "全部为本地免费开源工具",
    },
    "network": {"mode": "single_static_ip", "expected_country": "MX", "note": ""},
    "logging": {"level": "INFO", "max_bytes": 5242880, "backup_count": 10},
}

_cache: dict[str, Any] = {"mtime": None, "settings": None}


def _deep_merge(base: dict, override: dict) -> dict:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _read_config_file() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        with CONFIG_FILE.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (json.JSONDecodeError, OSError):
        return {}


def settings() -> dict:
    try:
        mtime = CONFIG_FILE.stat().st_mtime
    except OSError:
        mtime = None
    if _cache["settings"] is None or _cache["mtime"] != mtime:
        _cache["settings"] = _deep_merge(DEFAULTS, _read_config_file())
        _cache["mtime"] = mtime
    cfg = _cache["settings"]
    ensure_project_dirs(cfg)
    return cfg


def reload_settings() -> dict:
    _cache["settings"] = None
    _cache["mtime"] = None
    return settings()


def ensure_project_dirs(cfg: dict | None = None) -> list[Path]:
    cfg = cfg or _cache["settings"] or DEFAULTS
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    created = [DATA_DIR]
    for _key, name in cfg.get("paths", DEFAULT_PATHS).items():
        path = PROJECT_ROOT / name
        path.mkdir(parents=True, exist_ok=True)
        created.append(path)
    return created


def dirs() -> dict[str, Path]:
    cfg = settings()
    return {key: PROJECT_ROOT / name for key, name in cfg.get("paths", DEFAULT_PATHS).items()}


def dir_of(key: str) -> Path:
    if key == "output":
        # 测试可以改到临时目录，避免冒烟测试覆盖真实成品
        override = os.environ.get("MFS_OUTPUT_DIR")
        if override:
            path = Path(override)
            path.mkdir(parents=True, exist_ok=True)
            return path
    return dirs()[key]


def log_dir() -> Path:
    path = dir_of("logs")
    path.mkdir(parents=True, exist_ok=True)
    return path


def output_root() -> Path:
    return dir_of("output")


def tz() -> ZoneInfo:
    name = settings().get("app", {}).get("timezone", "America/Mexico_City")
    try:
        return ZoneInfo(name)
    except Exception:
        return ZoneInfo("America/Mexico_City")


def now() -> datetime:
    return datetime.now(tz())


def today() -> str:
    return now().strftime("%Y-%m-%d")


def now_iso() -> str:
    return now().replace(microsecond=0).isoformat()


def targets() -> dict:
    return settings().get("targets", DEFAULTS["targets"])
