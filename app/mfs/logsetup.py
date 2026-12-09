"""日志：写 07_系统日志\\app_YYYYMMDD.log，5MB 轮转。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from . import config

_configured: set[str] = set()
FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"


def get_logger(name: str = "mfs") -> logging.Logger:
    logger = logging.getLogger(name)
    if name in _configured or logger.handlers:
        _configured.add(name)
        return logger

    cfg = config.settings().get("logging", {})
    logger.setLevel(getattr(logging, str(cfg.get("level", "INFO")).upper(), logging.INFO))
    logger.propagate = False

    handler = RotatingFileHandler(
        config.log_dir() / f"app_{config.now():%Y%m%d}.log",
        maxBytes=int(cfg.get("max_bytes", 5 * 1024 * 1024)),
        backupCount=int(cfg.get("backup_count", 10)),
        encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(FORMAT))
    logger.addHandler(handler)

    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter(FORMAT))
    logger.addHandler(console)

    _configured.add(name)
    return logger


def tail(lines: int = 40) -> list[str]:
    directory = config.log_dir()
    files = sorted(directory.glob("app_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return []
    try:
        with files[0].open("r", encoding="utf-8", errors="replace") as fh:
            return [line.rstrip("\n") for line in fh.readlines()[-lines:]]
    except OSError:
        return []
