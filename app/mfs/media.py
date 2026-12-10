"""免费本地媒体生产线：图片卡、Piper 配音、字幕、FFmpeg 合成、质量检测。

没有任何收费接口，全部在本机完成：
- 图片：Pillow 图形合成（渐变 + 光斑 + 经文排版），也可以直接用你放进 08_图片素材 的实拍照片；
- 配音：Piper（es_MX 本地神经网络 TTS，onnxruntime CPU 推理）；
- 字幕：默认用脚本分段做精准时间轴（文字不会错）；装了 Whisper 时可以做交叉校验；
- 剪辑：FFmpeg（本项目用 pip 的 imageio-ffmpeg 静态版，避免让用户手动装）；
- 质量检测：PyAV 探测分辨率/时长/音轨/码率。
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import wave
from pathlib import Path
from functools import lru_cache
from typing import Any, Iterable

from . import config

FONT_CANDIDATES = [
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "georgia.ttf",
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "georgiab.ttf",
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arial.ttf",
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "segoeui.ttf",
    # 云端（Linux）要用的字体：packages.txt 里装了 fonts-noto-cjk / fonts-dejavu
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
]
THIRD_PARTY = config.PROJECT_ROOT / "third_party"
VOICE_DIR = THIRD_PARTY / "piper_voices"
BIN_DIR = THIRD_PARTY / "bin"
VOICE_FILE = VOICE_DIR / "es_MX-ald-medium.onnx"

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


# ------------------------------------------------------------------ 工具定位

def resolve_ffmpeg() -> str:
    for candidate in (BIN_DIR / "ffmpeg.exe", THIRD_PARTY / "ffmpeg" / "bin" / "ffmpeg.exe"):
        if candidate.exists():
            return str(candidate)
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        if path and Path(path).exists():
            return path
    except Exception:
        pass
    return shutil.which("ffmpeg") or ""


def resolve_font() -> Path | None:
    for path in FONT_CANDIDATES:
        if path.exists():
            return path
    return None


def ffmpeg_version() -> str:
    exe = resolve_ffmpeg()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
        first = (out.stdout or "").splitlines()
        return first[0][:100] if first else ""
    except Exception:
        return ""


def piper_ready() -> tuple[bool, str]:
    try:
        import piper  # noqa: F401
    except Exception as exc:
        return False, f"未安装 piper-tts（{exc}）"
    if not VOICE_FILE.exists():
        return False, f"缺少西语音色文件：{VOICE_FILE.name}"
    return True, "Piper + es_MX 音色就绪"


def whisper_ready() -> tuple[bool, str]:
    try:
        import whisper  # noqa: F401

        return True, "openai-whisper 已安装"
    except Exception:
        pass
    exe = shutil.which("whisper") or shutil.which("whisper-cli")
    if exe:
        return True, exe
    return False, "未安装（本软件用脚本时间轴出字幕，Whisper 不是必需）"


def sd_ready() -> tuple[bool, str]:
    try:
        import torch

        has_torch = True
    except Exception:
        has_torch = False
    try:
        import diffusers  # noqa: F401

        has_diff = True
    except Exception:
        has_diff = False
    if not (has_torch and has_diff):
        return False, "未安装 torch + diffusers（免费开源，但体积大，8GB 内存机器不建议装）"
    return True, "torch + diffusers 已安装（需另放本地模型文件才会真正出图）"


def tools_status() -> dict[str, Any]:
    ff = resolve_ffmpeg()
    ok_piper, piper_note = piper_ready()
    ok_whisper, whisper_note = whisper_ready()
    ok_sd, sd_note = sd_ready()
    return {
        "ffmpeg": {"ok": bool(ff), "path": ff, "version": ffmpeg_version()},
        "piper": {"ok": ok_piper, "note": piper_note},
        "whisper": {"ok": ok_whisper, "note": whisper_note},
        "sd": {"ok": ok_sd, "note": sd_note},
        "font": {"ok": resolve_font() is not None, "path": str(resolve_font() or "")},
    }


# ------------------------------------------------------------------ 图片卡（Pillow）

PALETTES: dict[str, list[tuple[tuple[int, int, int], tuple[int, int, int]]]] = {
    "A": [((252, 208, 122), (120, 66, 18)), ((255, 226, 170), (92, 58, 30))],
    "B": [((120, 140, 180), (28, 34, 52)), ((150, 160, 175), (40, 46, 60))],
    "C": [((214, 178, 120), (70, 48, 28)), ((190, 200, 210), (50, 56, 62))],
    "D": [((245, 196, 110), (52, 34, 14)), ((210, 160, 90), (40, 26, 12))],
    "E": [((246, 200, 160), (96, 54, 36)), ((255, 220, 180), (110, 70, 40))],
}


def _ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def make_card(path: Path, title: str, body: str, ref: str, group: str, variant: int = 0,
              photo: Path | None = None) -> Path:
    """做一张 1080×1920 竖版卡片：渐变光晕 + 经文排版（可用实拍照片垫底）。"""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    width, height = config.settings()["video"]["width"], config.settings()["video"]["height"]
    palette = PALETTES.get(group, PALETTES["A"])[variant % 2]
    top, bottom = palette

    if photo and photo.exists():
        base = Image.open(photo).convert("RGB")
        ratio = max(width / base.width, height / base.height)
        base = base.resize((int(base.width * ratio) + 1, int(base.height * ratio) + 1), Image.LANCZOS)
        left = (base.width - width) // 2
        upper = (base.height - height) // 2
        img = base.crop((left, upper, left + width, upper + height)).filter(ImageFilter.GaussianBlur(1.2))
        # 上压下暗的渐变蒙版：顶部压暗放标题，底部压暗托字幕，中间保留画面细节
        scrim = Image.new("L", (1, height), 0)
        sdraw = ImageDraw.Draw(scrim)
        for y in range(height):
            t = y / height
            if t < 0.34:
                alpha = int(150 - 90 * (t / 0.34))
            elif t < 0.62:
                alpha = int(60 + 30 * ((t - 0.34) / 0.28))
            else:
                alpha = int(90 + 120 * ((t - 0.62) / 0.38))
            sdraw.point((0, y), fill=min(alpha, 215))
        scrim = scrim.resize((width, height))
        img = Image.composite(Image.new("RGB", (width, height), (8, 6, 4)), img, scrim)
    else:
        img = Image.new("RGB", (width, height), top)
        draw = ImageDraw.Draw(img)
        for y in range(height):
            t = _ease(y / height)
            color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            draw.line([(0, y), (width, y)], fill=color)
        glow = Image.new("RGB", (width, height), (0, 0, 0))
        gdraw = ImageDraw.Draw(glow)
        for i, (cx, cy, r, alpha) in enumerate([
            (int(width * 0.72), int(height * 0.22), 380, 90),
            (int(width * 0.24), int(height * 0.68), 460, 70),
            (int(width * 0.5), int(height * 0.45), 520, 45),
        ]):
            for step in range(6):
                rr = int(r * (1 - step * 0.15))
                a = int(alpha * (1 - step * 0.15))
                gdraw.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=(a, a, a))
        glow = glow.filter(ImageFilter.GaussianBlur(120))
        img = Image.blend(img, Image.new("RGB", (width, height), (255, 244, 214)), 0.06)
        img = Image.blend(img, glow, 0.35)

    draw = ImageDraw.Draw(img, "RGBA")
    # 暗角，让文字更清楚
    vignette = Image.new("L", (width, height), 0)
    vdraw = ImageDraw.Draw(vignette)
    for i in range(60):
        pad = int(i * (min(width, height) / 140))
        vdraw.rectangle([pad, pad, width - pad, height - pad], outline=int(2.2 * i))
    vignette = vignette.filter(ImageFilter.GaussianBlur(90))
    img = Image.composite(Image.new("RGB", (width, height), (0, 0, 0)), img, vignette.point(lambda v: int(v * 0.55)))

    font_path = resolve_font()
    title_font = ImageFont.truetype(str(font_path), 62) if font_path else ImageFont.load_default()
    body_font = ImageFont.truetype(str(font_path), 52) if font_path else ImageFont.load_default()
    small_font = ImageFont.truetype(str(font_path), 38) if font_path else ImageFont.load_default()

    draw = ImageDraw.Draw(img, "RGBA")
    margin = 96
    # 有实拍底图时标题放顶部（把中间画面留给耶稣/场景），纯色卡仍居中偏上
    y = 250 if (photo and photo.exists()) else 620
    for line in _wrap(draw, title, title_font, width - margin * 2)[:3]:
        draw.text((margin, y), line, font=title_font, fill=(255, 248, 232, 255))
        y += 78

    y += 40
    draw.line([(margin, y), (margin + 130, y)], fill=(232, 199, 102, 255), width=6)
    y += 56

    if body:
        for line in _wrap(draw, body, body_font, width - margin * 2)[:9]:
            draw.text((margin, y), line, font=body_font, fill=(255, 250, 240, 235))
            y += 76

    if ref:
        draw.text((margin, y + 8), ref, font=small_font, fill=(232, 199, 102, 255))

    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, quality=92)
    return path


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [text]


def user_photos(account_code: str) -> list[Path]:
    """08_图片素材 下按账号编号放的实拍图，优先使用（用户自己的素材更真实）。"""
    base = config.dir_of("images")
    found: list[Path] = []
    for folder in (base / account_code, base):
        if not folder.exists():
            continue
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            found.extend(sorted(folder.glob(ext)))
    return found[:12]


def library_photos(group: str) -> list[Path]:
    r"""内置信仰素材库：08_图片素材\_素材库\<组>\ 与 \_通用\ 里的图。"""
    base = config.dir_of("images") / "_素材库"
    found: list[Path] = []
    for folder in (base / group, base / "_通用", base):
        if not folder.exists():
            continue
        for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
            for path in sorted(folder.glob(ext)):
                if path not in found:
                    found.append(path)
    return found


def _strip_accents(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


@lru_cache(maxsize=4)
def _library_index() -> tuple[tuple[str, str, tuple[str, ...], str], ...]:
    """读 素材清单.json：(绝对路径, 所属组, 标签, 所属圣经故事)。没有清单时退回按目录名推断。"""
    import json

    base = config.dir_of("images") / "_素材库"
    manifest = base / "素材清单.json"
    index: list[tuple[str, str, tuple[str, ...], str]] = []
    if manifest.exists():
        try:
            for item in json.loads(manifest.read_text(encoding="utf-8")):
                path = base / item["file"]
                if not path.exists():
                    continue
                group = item["file"].split("/")[0]
                index.append((str(path), group, tuple(item.get("tags") or ()), item.get("story") or ""))
        except Exception:
            index = []
    if not index:
        for path in library_photos("A"):
            index.append((str(path), path.parent.name, (), ""))
    return tuple(index)


def used_photos() -> set[str]:
    """已经被任何一条成品用过的素材（一次性使用，永不复用）。"""
    from . import db

    try:
        rows = db.query("SELECT file_path FROM media_usage")
    except Exception as exc:  # 表不存在时（旧库）才允许当作空台账，其他错误必须暴露
        if "no such table" in str(exc):
            return set()
        raise
    return {str(r["file_path"]) for r in rows}


def register_photos(paths: list[Path], task_id: int, account_id: int, day: str) -> list[str]:
    """出片成功后登记素材占用；返回被别的任务抢先用掉的图（应为空）。"""
    from . import db

    now = config.now_iso()
    conflicts: list[str] = []
    for path in paths:
        row = db.query_one("SELECT task_id FROM media_usage WHERE file_path = ?", (str(path),))
        if row is not None and row["task_id"] is not None and int(row["task_id"]) != int(task_id):
            conflicts.append(str(path))
    if conflicts:
        return conflicts
    try:
        # 一条视频的素材以它最后一次出片的为准，旧记录先清掉，避免台账留孤儿
        db.execute("DELETE FROM media_usage WHERE task_id = ?", (task_id,))
    except Exception:
        pass
    for path in paths:
        try:
            db.execute(
                "INSERT OR IGNORE INTO media_usage (file_path, task_id, account_id, used_date, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (str(path), task_id, account_id, day, now),
            )
        except Exception:
            pass
    return []


def match_photos(group: str, hint: str, seed: int = 0, count: int = 3,
                 used: set[str] | None = None, story: str = "") -> list[Path]:
    """给这一条挑 count 张**没用过**的底图，并且不许张冠李戴。

    - C 组（圣经故事）：第一张必须是这个故事自己的图，没有就报错让你补图；
      其余镜头只从通用耶稣图、C 组无专属故事的图里挑，绝不借用别的故事。
    - 其他组：本组图优先、通用图次之、其他非故事组兜底；**不会动用 C 组故事图**。

    评分：同组 +5；通用 +2；其他组 +1；每命中一个标签 +3。
    可用素材不足 count 张时直接报错，绝不拿旧素材凑数。
    """
    used = used_photos() if used is None else set(used)
    text = _strip_accents(hint or "")
    entries = _library_index()

    def score_of(entry_group: str, tags: tuple[str, ...]) -> int:
        score = 5 if entry_group == group else (2 if entry_group == "_通用" else 1)
        for tag in tags:
            if _strip_accents(tag) in text:
                score += 3
        return score

    picked: list[Path] = []
    if story:
        first_pool = [(score_of(g, t), p) for p, g, t, s in entries
                      if s == story and str(p) not in used]
        if not first_pool:
            raise RuntimeError(
                f"故事《{story}》没有可用的新底图了：每张故事图只能用一次。"
                f"请到 08_图片素材/_素材库/C/ 补一张这个故事的图，并在 素材清单.json 里写上 "
                f"\"story\": \"{story}\"。"
            )
        first_pool.sort(key=lambda x: (-x[0], x[1]))
        picked = [Path(first_pool[0][1])]
        rest_pool = [(score_of(g, t), p) for p, g, t, s in entries
                     if str(p) not in used and str(p) != str(picked[0])
                     and (g == "_通用" or (g == "C" and not s))]
    else:
        rest_pool = [(score_of(g, t), p) for p, g, t, s in entries
                     if str(p) not in used
                     and (g == group or g == "_通用" or g != "C")]

    rest_pool.sort(key=lambda x: (-x[0], x[1]))
    rest = [p for _s, p in rest_pool if str(p) not in {str(x) for x in picked}]
    if story and not rest:
        raise RuntimeError(f"可用素材不足：这条还需要 {count - 1} 张通用信仰图，素材库已用完。")
    if len(rest) < count - len(picked):
        raise RuntimeError(
            f"可用素材不足：这条需要 {count} 张全新底图，素材库只剩 {len(rest) + len(picked)} 张可用。"
            f"请补充图片到 08_图片素材（见 docs\\使用说明.md 第 3 节），不要重复使用旧素材。"
        )
    start = seed % len(rest) if rest else 0
    for i in range(count - len(picked)):
        picked.append(Path(rest[(start + i) % len(rest)]))

    # 保底：每条视频至少有一张耶稣出镜的画面；没有就明说缺图，绝不硬着头皮出片
    if not any(_has_jesus(p) for p in picked):
        spare = [Path(p) for p, g, _t, s in entries
                 if str(p) not in used and str(p) not in {str(x) for x in picked}
                 and (g == "_通用" or (g == group and not s)) and _has_jesus(Path(p))]
        if not spare:
            raise RuntimeError(
                "缺少“耶稣出镜”的画面：这条视频至少要有一张耶稣图，通用组已经没有可用的新图了。"
                "请补几张耶稣主题图到 08_图片素材/_素材库/_通用/（tags 里带 Jesús），再重试。"
            )
        picked[-1] = spare[seed % len(spare)]
    if len({str(p) for p in picked}) != len(picked):
        raise RuntimeError("挑图结果出现重复，已中止（请检查素材清单是否有重复条目）")
    return picked


def _has_jesus(path: Path) -> bool:
    for p, _g, tags, _s in _library_index():
        if p == str(path):
            return any(_strip_accents(t) in ("jesus", "cristo") for t in tags)
    return False


def pick_photos(group: str, account_code: str, task_id: int, hint: str = "", count: int = 3,
                story: str = "") -> list[Path]:
    """挑 count 张互不重复的底图：用户自己放的实拍图优先，其次按关键词匹配信仰素材库。"""
    own = [p for p in user_photos(account_code) if str(p) not in used_photos()]
    if len(own) >= count and not story:
        return own[:count]
    return match_photos(group, hint, task_id, count, story=story)


def build_cards(script: dict, account: dict, task: dict, out_dir: Path) -> list[Path]:
    group = account.get("group_code", "A")
    scenes = script.get("scenes") or []
    verse = script.get("verse") or {}
    hint = " ".join(
        [script.get("image_prompt", ""), " ".join(script.get("image_tags") or [])]
        + [scene.get("scene", "") for scene in scenes]
    )
    keep = os.environ.get("MFS_KEEP_PHOTOS") == "1"
    previous = [Path(p) for p in json.loads((out_dir / "photos.json").read_text(encoding="utf-8"))] \
        if keep and (out_dir / "photos.json").exists() else []
    previous = [p for p in previous if p.exists()]
    if len(previous) >= len(scenes[:3]):
        # 只改文案、不换画面时（重出同一批视频）沿用已分配的素材，避免多耗新图
        photos = previous
    else:
        photos = pick_photos(group, account["code"], int(task.get("id") or 0), hint,
                             max(3, len(scenes)), story=script.get("story_id") or "")
    cards: list[Path] = []
    for i, scene in enumerate(scenes[:3]):
        photo = photos[i % len(photos)] if photos else None
        body = scene.get("caption_es") or ""
        if i == 1:
            body = verse.get("text_es") or body
        path = out_dir / f"card_{i + 1}.png"
        make_card(
            path,
            title=(script.get("topic_es") or script.get("title_es", "")).split("|")[0].strip(),
            body="",  # 正文交给 FFmpeg 烧成字幕，避免同一句话在画面里出现两遍
            ref=verse.get("ref_es", ""),
            group=group,
            variant=i,
            photo=photo,
        )
        cards.append(path)
    # 记下这一条用到的原始素材，出片成功后再登记占用（失败不占用）
    try:
        (out_dir / "photos.json").write_text(
            json.dumps([str(p) for p in photos], ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass
    return cards


def photos_of(out_dir: Path) -> list[Path]:
    """读取 build_cards 写下的素材清单。"""
    path = out_dir / "photos.json"
    if not path.exists():
        return []
    try:
        return [Path(p) for p in json.loads(path.read_text(encoding="utf-8"))]
    except Exception:
        return []


# ------------------------------------------------------------------ 配音（Piper）

def _load_voice():
    from piper import PiperVoice

    return PiperVoice.load(str(VOICE_FILE), config_path=str(VOICE_FILE) + ".json")


def tts_segments(segments: Iterable[str], out_dir: Path) -> list[tuple[Path, float]]:
    voice = _load_voice()
    out_dir.mkdir(parents=True, exist_ok=True)
    results: list[tuple[Path, float]] = []
    for i, text in enumerate(segments):
        path = out_dir / f"voice_{i + 1}.wav"
        text = _clean_for_tts(text)
        done = False
        if hasattr(voice, "synthesize_wav"):
            with wave.open(str(path), "wb") as wav_file:
                voice.synthesize_wav(text, wav_file)
            done = path.exists()
        if not done and hasattr(voice, "synthesize"):
            with wave.open(str(path), "wb") as wav_file:
                voice.synthesize(text, wav_file)
            done = path.exists()
        if not done:
            raise RuntimeError("Piper 合成失败：音频文件没有生成")
        results.append((path, wav_duration(path)))
    return results


def _clean_for_tts(text: str) -> str:
    text = text.replace("«", "").replace("»", "").replace("―", "").replace("—", ",")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as fh:
        frames = fh.getnframes()
        rate = fh.getframerate() or 22050
    return round(frames / float(rate), 2)


# ------------------------------------------------------------------ 字幕

def write_srt(segments: list[tuple[str, float]], path: Path) -> Path:
    lines: list[str] = []
    start = 0.0
    for i, (text, dur) in enumerate(segments, start=1):
        end = start + dur
        lines.append(str(i))
        lines.append(f"{_ts(start)} --> {_ts(end)}")
        lines.extend(_split_caption(text))
        lines.append("")
        start = end
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _split_caption(text: str, limit: int = 42) -> list[str]:
    words = text.split()
    out, cur = [], ""
    for w in words:
        trial = f"{cur} {w}".strip()
        if len(trial) <= limit:
            cur = trial
        else:
            if cur:
                out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    return out or [text]


# ------------------------------------------------------------------ 合成（FFmpeg）

def compose_video(cards: list[Path], voices: list[tuple[Path, float]], captions: list[str],
                  out_path: Path, work_dir: Path) -> Path:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("找不到 ffmpeg")
    cfg = config.settings()["video"]
    w, h, fps = cfg["width"], cfg["height"], cfg["fps"]
    font = resolve_font()

    clip_paths: list[Path] = []
    for i, (card, (voice_path, duration)) in enumerate(zip(cards, voices)):
        clip = work_dir / f"clip_{i + 1}.mp4"
        frames = max(int(math.ceil(duration * fps)) + 6, 30)
        caption_file = work_dir / f"caption_{i + 1}.txt"
        cap_lines, cap_size = _fit_caption(captions[i] if i < len(captions) else "")
        caption_file.write_text(cap_lines, encoding="utf-8")

        vf = [
            f"scale={w}:{h}:force_original_aspect_ratio=increase",
            f"crop={w}:{h}",
            f"zoompan=z='min(zoom+0.0009,1.14)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={w}x{h}:fps={fps}",
        ]
        if font:
            vf.append(
                "drawtext=textfile='%s':fontfile='%s':fontcolor=white:fontsize=%d:line_spacing=-16:"
                "box=1:boxcolor=black@0.22:boxborderw=26:x=(w-text_w)/2:y=h-600" % (
                    str(caption_file).replace("\\", "/").replace(":", "\\:"),
                    str(font).replace("\\", "/").replace(":", "\\:"),
                    cap_size,
                )
            )
        vf.append("format=yuv420p")

        cmd = [
            ffmpeg, "-y", "-loop", "1", "-i", str(card), "-t", f"{duration + 0.25:.2f}",
            "-vf", ",".join(vf), "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-an", str(clip),
        ]
        _run(cmd, "生成画面片段")
        clip_paths.append(clip)

    concat_list = work_dir / "clips.txt"
    concat_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in clip_paths), encoding="utf-8")
    silent = work_dir / "video_silent.mp4"
    _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(silent)],
         "拼接画面")

    audio_list = work_dir / "audio.txt"
    audio_list.write_text("\n".join(f"file '{p.as_posix()}'" for p, _ in voices), encoding="utf-8")
    voice_full = work_dir / "voice_full.wav"
    _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(audio_list), "-c", "copy", str(voice_full)],
         "拼接配音")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    _run([
        ffmpeg, "-y", "-i", str(silent), "-i", str(voice_full),
        "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
        "-shortest", "-movflags", "+faststart", str(out_path),
    ], "混音出片")
    return out_path


def _wrap_caption(text: str, limit: int = 34) -> str:
    return "\n".join(_split_caption(text, limit))


def _fit_caption(text: str, base: int = 42, max_lines: int = 3) -> tuple[str, int]:
    """字幕最多 3 行：按画面宽度自动缩字号，缩到下限还放不下就截断成省略号。"""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return "", base
    width = int(config.settings()["video"]["width"])
    for size in (38, 36, 34, 32, 30, 28, 26):
        limit = max(22, int(width * 0.78 / (size * 0.62)))
        lines = _split_caption(text, limit)
        if len(lines) <= max_lines:
            return "\n".join(lines), size
    limit = max(22, int(width * 0.78 / (26 * 0.62)))
    lines = _split_caption(text, limit)[:max_lines]
    lines[-1] = lines[-1].rstrip(",.;:") + "…"
    return "\n".join(lines), 26


def _run(cmd: list[str], what: str) -> None:
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800, creationflags=NO_WINDOW)
    if out.returncode != 0:
        tail = (out.stderr or "")[-1200:]
        raise RuntimeError(f"{what}失败：{tail}")


# ------------------------------------------------------------------ 检测与质检

def probe(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"duration": 0.0, "width": 0, "height": 0, "fps": 0.0,
                            "video_codec": "", "audio_codec": "", "size": 0, "bitrate": 0}
    if not path.exists():
        return info
    info["size"] = path.stat().st_size
    try:
        import av

        with av.open(str(path)) as container:
            info["duration"] = round(float(container.duration or 0) / 1_000_000, 2)
            info["bitrate"] = int(container.bit_rate or 0)
            for stream in container.streams:
                if stream.type == "video" and not info["video_codec"]:
                    info["video_codec"] = stream.codec_context.name
                    info["width"] = int(stream.codec_context.width or 0)
                    info["height"] = int(stream.codec_context.height or 0)
                    info["fps"] = float(stream.average_rate or 0)
                elif stream.type == "audio" and not info["audio_codec"]:
                    info["audio_codec"] = stream.codec_context.name
    except Exception as exc:
        info["error"] = str(exc)[:200]
    return info


def quality_check(path: Path) -> tuple[bool, str]:
    cfg = config.settings()["video"]
    data = probe(path)
    problems: list[str] = []
    if not data["size"]:
        return False, "文件不存在或为空"
    if data["width"] != cfg["width"] or data["height"] != cfg["height"]:
        problems.append(f"分辨率 {data['width']}×{data['height']}（要求 {cfg['width']}×{cfg['height']}）")
    if not data["video_codec"].startswith("h264"):
        problems.append(f"视频编码 {data['video_codec'] or '未知'}（要求 H.264）")
    if data["audio_codec"] != "aac":
        problems.append(f"音频编码 {data['audio_codec'] or '无音轨'}（要求 AAC）")
    if data["duration"] < 8:
        problems.append(f"时长 {data['duration']}s 过短")
    if data["duration"] > 60:
        problems.append(f"时长 {data['duration']}s 过长（TikTok 建议 15–45s）")
    if data["size"] < 200_000:
        problems.append("文件过小，可能没有正确编码")
    notes = "；".join(problems)
    return (not problems), (notes or f"通过：{data['width']}×{data['height']} {data['video_codec'].upper()}/"
                                    f"{data['audio_codec'].upper()} {data['duration']}s {data['size'] / 1024 / 1024:.1f}MB")



