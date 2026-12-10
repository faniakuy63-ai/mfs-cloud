"""云端生产的"自备材料"层：音色、素材、成品回传。

Streamlit Community Cloud 的容器里没有：Piper 音色模型、08_图片素材 里的图片、
也没有持久磁盘。这里负责在真正出片之前把缺的东西补齐，出片之后再传回 KV。

本地运行时 cloudsync.ENABLED 为 False，本模块所有函数都是空操作。
"""

from __future__ import annotations

import os
import shutil
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from . import config, cloudsync

# 音箱模型：先官方 HF，再国内镜像（两者都是免费公开资源）
VOICE_URLS = [
    "https://huggingface.co/rhasspy/piper-voices/resolve/main/es/es_MX/ald/medium/es_MX-ald-medium.onnx",
    "https://hf-mirror.com/rhasspy/piper-voices/resolve/main/es/es_MX/ald/medium/es_MX-ald-medium.onnx",
]
VOICE_JSON_URLS = [u + ".json" for u in VOICE_URLS]
VOICE_EXPECTED = 63_221_984
VOICE_DIR = config.PROJECT_ROOT / "third_party" / "piper_voices"


def _log(msg: str) -> None:
    print(f"[cloudprep] {msg}", file=getattr(sys, "__stderr__", sys.stderr), flush=True)


def _http_get(url: str, timeout: int = 300) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "mfs-cloud/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _download_any(urls: list[str], target: Path, label: str, min_bytes: int = 1024) -> bool:
    if target.exists() and target.stat().st_size >= min_bytes:
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    for url in urls:
        try:
            t = time.time()
            data = _http_get(url)
            if len(data) < min_bytes:
                _log(f"{label} 太小（{len(data)} 字节），换下一个源")
                continue
            target.write_bytes(data)
            _log(f"{label} 下载完成 {len(data)} 字节，用时 {time.time()-t:.0f}s，来源 {url.split('/')[2]}")
            return True
        except Exception as exc:  # noqa: BLE001
            _log(f"{label} 下载失败（{url.split('/')[2]}）：{exc}")
    return False


def ensure_voice(force: bool = False) -> tuple[bool, str]:
    """确保 es_MX 音色存在（onnx + onnx.json）。云端首次使用约 63MB。"""
    if not cloudsync.ENABLED:
        return True, "本地模式：使用本机已有音色"
    onnx = VOICE_DIR / "es_MX-ald-medium.onnx"
    cfg = Path(str(onnx) + ".json")
    if not force and onnx.exists() and cfg.exists():
        return True, f"音色就绪（{onnx.stat().st_size/1024/1024:.1f}MB）"
    _log("开始准备西语音色…")
    ok1 = _download_any(VOICE_URLS, onnx, "音色 onnx", min_bytes=VOICE_EXPECTED - 1024)
    ok2 = _download_any(VOICE_JSON_URLS, cfg, "音色配置", min_bytes=200)
    if ok1 and ok2:
        return True, f"音色已就绪（{onnx.stat().st_size/1024/1024:.1f}MB）"
    return False, "音色下载失败（云端出网受限），配音环节无法进行"


def _images_root() -> Path:
    return config.dir_of("images")


def ensure_images(limit_mb: int = 120) -> tuple[bool, str]:
    """把 KV 里的图片素材拉到容器本地（只拉 images/，不拉视频）。"""
    if not cloudsync.ENABLED:
        return True, "本地模式：素材在本机"
    root = _images_root()
    root.mkdir(parents=True, exist_ok=True)
    existing = [p for p in root.rglob("*") if p.is_file()]
    if existing:
        return True, f"素材已在本地（{len(existing)} 个文件）"
    keys = cloudsync.list_assets("images/")
    if not keys:
        return False, "KV 里没有图片素材清单，无法配图"
    total = 0
    saved = 0
    for item in keys:
        key = item.get("name") if isinstance(item, dict) else str(item)
        if not key:
            continue
        rel = key[len("images/"):] if key.startswith("images/") else key
        target = root / rel
        if target.exists():
            continue
        data = cloudsync.fetch_asset("08_图片素材/" + rel.replace("/", os.sep))
        if not data:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        saved += 1
        total += len(data)
        if total > limit_mb * 1024 * 1024:
            _log(f"已拉到 {total/1024/1024:.0f}MB，先停下（还有 {len(keys)-saved} 个未拉）")
            break
    if saved == 0:
        return False, "图片素材一个都没拉到"
    return True, f"已拉取 {saved} 个图片素材（{total/1024/1024:.1f}MB）"


def upload_video(path) -> tuple[bool, str]:
    """成品出完立刻回传 KV，否则容器一重启就没了。"""
    if not cloudsync.ENABLED:
        return True, "本地模式：成品在本机"
    p = Path(path)
    if not p.exists():
        return False, f"成品文件不存在：{p}"
    data = p.read_bytes()
    ok = cloudsync.put_asset(p, data)
    return (True, f"已回传云端（{len(data)/1024/1024:.1f}MB）") if ok else (False, "成品回传失败")


def upload_subtitle(path) -> tuple[bool, str]:
    if not cloudsync.ENABLED:
        return True, "本地模式"
    p = Path(path)
    if not p.exists():
        return False, "字幕文件不存在"
    return (True, "字幕已回传") if cloudsync.put_asset(p, p.read_bytes()) else (False, "字幕回传失败")


def status() -> dict:
    """给页面显示用：云端到底缺什么。"""
    onnx = VOICE_DIR / "es_MX-ald-medium.onnx"
    root = _images_root()
    imgs = len([p for p in root.rglob("*") if p.is_file()]) if root.exists() else 0
    ff = shutil.which("ffmpeg") or ""
    return {
        "cloud": cloudsync.ENABLED,
        "voice": onnx.exists(),
        "voice_mb": round(onnx.stat().st_size / 1024 / 1024, 1) if onnx.exists() else 0,
        "images": imgs,
        "ffmpeg": bool(ff),
        "ffmpeg_path": ff,
    }
