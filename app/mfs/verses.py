"""经文库：读取 data/verses.json（Reina-Valera 1909 + 和合本简体，均公有领域）。

只使用离线缓存，不联网；文件由 tools/fetch_bible.py 一次生成。
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import config

VERSES_FILE = config.DATA_DIR / "verses.json"


@lru_cache(maxsize=1)
def _all() -> dict[str, dict]:
    if not VERSES_FILE.exists():
        return {}
    try:
        payload = json.loads(VERSES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload.get("verses", {}) or {}


def reload() -> None:
    _all.cache_clear()


def available() -> int:
    return len(_all())


def by_group(group: str) -> list[dict[str, Any]]:
    items = [dict(v, key=k) for k, v in _all().items() if v.get("group") == group]
    items.sort(key=lambda v: (v["book"], v["chapter"], v["start"]))
    return items


def get(key: str) -> dict[str, Any] | None:
    item = _all().get(key)
    return dict(item, key=key) if item else None


def pick(group: str, recent_keys: list[str] | None = None, seed: int = 0) -> dict[str, Any] | None:
    """按主题组挑一条最近没用过的经文（seed 用于在同组内错开，避免各账号撞同一条）。"""
    pool = by_group(group)
    if not pool:
        return None
    recent = set(recent_keys or [])
    fresh = [v for v in pool if v["key"] not in recent] or pool
    return fresh[seed % len(fresh)]


def source_note() -> str:
    return (
        f"经文来源：Reina-Valera 1909（西语，公有领域）+ 和合本简体（中文，公有领域），"
        f"经 getbible.net 开放接口抓取并离线缓存，共 {available()} 条。"
    )
