"""生产流水线与任务管理（第四、五、七阶段的执行内核）。

一条任务依次走：选题 → 脚本 → 图片 → 配音 → 剪辑 → 审核 → 发布管理。
每一步的产物都落盘并记库；失败写明确原因、可重试；批量执行可暂停/继续/紧急停止。
"""

from __future__ import annotations

import json
import shutil
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from . import config, content, db, media, services

STAGE_ORDER = ["选题", "脚本", "图片", "配音", "剪辑", "审核", "发布"]


def _task_dir(task: dict) -> Path:
    base = config.output_root() / task["account_code"]
    folder = base / f"{task['task_date']}_第{task['seq']}条"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _work_dir(task: dict) -> Path:
    path = _task_dir(task) / "work"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _set_stage(task_id: int, stage: str, status: str = "进行中", error: str | None = None) -> None:
    db.set_task(task_id, stage=stage, status=status, error=error)


def _fail(task: dict, stage: str, exc: Exception | str) -> tuple[bool, str]:
    message = str(exc)[:400] if not isinstance(exc, str) else exc[:400]
    db.set_task(task["id"], stage=stage, status="失败", error=message,
                retries=int(task["retries"] or 0) + 1, finished_at=config.now_iso())
    db.log_event("ERROR", "pipeline", f"{task['account_code']} 第{task['seq']}条 在「{stage}」失败：{message}")
    return False, f"「{stage}」失败：{message}"


def produce_task(task_id: int, force_script: bool = False,
                 progress: Callable[[str], None] | None = None) -> tuple[bool, str, dict]:
    """完整生产一条视频。返回 (成功, 提示, 产物信息)。"""
    task = db.task_row(task_id)
    if not task:
        return False, "任务不存在", {}
    if stop_requested():
        return False, "已紧急停止：先解除停止再继续生产", {}
    task = dict(task)
    account = dict(db.get_account(int(task["account_id"])))
    say = progress or (lambda _msg: None)

    try:
        # 1) 选题 + 脚本
        _set_stage(task_id, "脚本")
        say("生成脚本…")
        ok, msg, script = content.ensure_task_content(task_id, force=force_script)
        if not ok:
            raise RuntimeError(msg)
        script = content.load_script(task_id) or script

        # 2) 图片
        _set_stage(task_id, "图片")
        say("生成画面…")
        work = _work_dir(task)
        cards = media.build_cards(script, account, task, work)
        if not cards:
            raise RuntimeError("没有生成任何画面")
        for card in cards:
            db.execute(
                "INSERT INTO assets (task_id, account_id, kind, file_path, meta, created_at) VALUES (?, ?, 'image', ?, ?, ?)",
                (task_id, account["id"], str(card), json.dumps({"role": "card"}, ensure_ascii=False), config.now_iso()),
            )

        # 3) 配音
        _set_stage(task_id, "配音")
        say("合成西语配音…")
        segments = _segments(script)
        voices = media.tts_segments(segments, work)
        for path, duration in voices:
            db.execute(
                "INSERT INTO assets (task_id, account_id, kind, file_path, duration, meta, created_at) "
                "VALUES (?, ?, 'voice', ?, ?, ?, ?)",
                (task_id, account["id"], str(path), duration, json.dumps({"voice": "es_MX-ald-medium"}, ensure_ascii=False), config.now_iso()),
            )

        # 4) 剪辑
        if stop_requested():
            db.set_task(task_id, stage="剪辑", status="排队", error="紧急停止：停在剪辑前，解除后可重试")
            return False, "已紧急停止：这条停在剪辑前，解除停止后可重试", {}
        _set_stage(task_id, "剪辑")
        say("FFmpeg 合成 1080×1920…")
        srt = media.write_srt(list(zip(segments, [d for _, d in voices])), _task_dir(task) / "字幕.srt")
        final = _task_dir(task) / f"{account['code']}_{task['task_date']}_第{task['seq']}条.mp4"
        media.compose_video(cards, voices, segments, final, work)

        # 5) 审核（质检）
        _set_stage(task_id, "审核")
        say("质量检测…")
        ok_qc, qc_notes = media.quality_check(final)
        info = media.probe(final)
        db.execute(
            """
            INSERT INTO videos (task_id, account_id, file_path, duration, width, height, size_bytes, status, qc_notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (task_id, account["id"], str(final), info["duration"], info["width"], info["height"],
             info["size"], "待审核" if ok_qc else "质检未过", qc_notes, config.now_iso()),
        )
        video_id = int(db.scalar("SELECT MAX(id) FROM videos"))
        db.execute(
            """
            INSERT INTO publish_jobs (video_id, account_id, mode, scheduled, status, created_at, updated_at)
            VALUES (?, ?, '人工发布', ?, '待发布', ?, ?)
            """,
            (video_id, account["id"], task["slot_time"] or "", config.now_iso(), config.now_iso()),
        )

        if not ok_qc:
            return _fail(task, "审核", qc_notes)

        # 出片成功才登记素材占用：这张图以后不会再出现在任何一条视频里
        conflicts = media.register_photos(media.photos_of(work), task_id, int(account["id"]), task["task_date"])
        if conflicts:
            names = "、".join(Path(p).name for p in conflicts[:3])
            raise RuntimeError(f"素材撞车：{names} 已被别的视频用掉，重跑这一条会重新挑图")

        db.set_task(task_id, stage="发布", status="完成", error=None, finished_at=config.now_iso())
        db.log_event("INFO", "pipeline", f"{account['code']} 第{task['seq']}条 完成：{final.name}（{qc_notes}）")
        return True, f"完成：{final.name}", {
            "video": str(final), "srt": str(srt), "qc": qc_notes,
            "video_id": video_id, "account": account["code"], "seq": task["seq"],
        }
    except Exception as exc:
        return _fail(task, task["stage"] if task.get("stage") else "剪辑", exc)


def _segments(script: dict) -> list[str]:
    """按镜头切 3 段旁白，用于配音与字幕时间轴。"""
    scenes = script.get("scenes") or []
    caps = [s.get("caption_es", "").strip() for s in scenes]
    caps = [c for c in caps if c]
    if len(caps) >= 2:
        return caps[:3]
    narration = script.get("narration_es", "").strip()
    parts = [p.strip() for p in narration.split(". ") if p.strip()]
    if len(parts) <= 1:
        return [narration]
    third = max(1, len(parts) // 3)
    return [". ".join(parts[:third]) + ".", ". ".join(parts[third:third * 2]) + ".", ". ".join(parts[third * 2:])]


# ------------------------------------------------------------------ 批量调度

def stop_requested() -> bool:
    return db.get_state("pipeline_stop", "0") == "1"


def request_stop() -> None:
    db.set_state("pipeline_stop", "1")
    db.log_event("WARN", "pipeline", "收到紧急停止指令")


def clear_stop() -> None:
    db.set_state("pipeline_stop", "0")


def pending_tasks(day: str | None = None) -> list[dict]:
    day = day or config.today()
    rows = db.query(
        """
        SELECT t.*, a.code AS account_code FROM tasks t JOIN accounts a ON a.id = t.account_id
        WHERE t.task_date = ? AND t.status IN ('排队','失败') ORDER BY a.code, t.seq
        """,
        (day,),
    )
    return [dict(r) for r in rows]


def run_batch(limit: int = 2, skip_failed: bool = True, progress: Callable[[str], None] | None = None) -> tuple[bool, str]:
    """顺序跑一批任务（默认 2 条，8GB 机器不并发压满）。"""
    if db.get_state("run_state") == "已暂停":
        return False, "系统处于暂停状态，请先点「继续任务」。"
    if db.get_state("run_state") == "网络异常暂停":
        return False, "网络异常暂停中，请先在「墨西哥网络」确认已恢复。"

    clear_stop()
    tasks = [t for t in pending_tasks() if not (skip_failed and t["status"] == "失败" and (t["retries"] or 0) >= 3)]
    if not tasks:
        return False, "没有待生产的任务（可能都已完成，或失败次数已达上限）"

    done = failed = 0
    for task in tasks[:limit]:
        if stop_requested():
            db.log_event("WARN", "pipeline", "批量生产被紧急停止")
            return True, f"已紧急停止：本次完成 {done} 条，失败 {failed} 条"
        db.set_task(task["id"], status="进行中", started_at=config.now_iso(), retries=task["retries"])
        ok, msg, _ = produce_task(int(task["id"]), progress=progress)
        if ok:
            done += 1
        else:
            failed += 1
    db.log_event("INFO", "pipeline", f"批量生产结束：成功 {done}，失败 {failed}")
    return failed == 0, f"批量生产结束：成功 {done} 条，失败 {failed} 条"


def retry_task(task_id: int) -> tuple[bool, str, dict]:
    db.set_task(task_id, status="排队", error=None)
    return produce_task(task_id, force_script=True)


def task_overview(day: str | None = None) -> list[dict]:
    day = day or config.today()
    rows = db.query(
        """
        SELECT t.id, t.seq, t.stage, t.status, t.slot_time, t.error, t.retries,
               a.code, a.name_zh,
               (SELECT v.id FROM videos v WHERE v.task_id = t.id ORDER BY v.id DESC LIMIT 1) AS video_id,
               (SELECT v.file_path FROM videos v WHERE v.task_id = t.id ORDER BY v.id DESC LIMIT 1) AS video_path,
               (SELECT v.qc_notes FROM videos v WHERE v.task_id = t.id ORDER BY v.id DESC LIMIT 1) AS qc_notes,
               (SELECT pj.id FROM publish_jobs pj WHERE pj.video_id =
                    (SELECT v.id FROM videos v WHERE v.task_id = t.id ORDER BY v.id DESC LIMIT 1)) AS job_id,
               (SELECT pj.status FROM publish_jobs pj WHERE pj.video_id =
                    (SELECT v.id FROM videos v WHERE v.task_id = t.id ORDER BY v.id DESC LIMIT 1)) AS publish_status
        FROM tasks t JOIN accounts a ON a.id = t.account_id
        WHERE t.task_date = ? ORDER BY a.code, t.seq
        """,
        (day,),
    )
    return [dict(r) for r in rows]


# ------------------------------------------------------------------ 每日报告

def daily_report(day: str | None = None) -> Path:
    day = day or config.today()
    snap = services.console_snapshot(day)
    rows = task_overview(day)
    success = [r for r in rows if r["status"] == "完成"]
    failed = [r for r in rows if r["status"] == "失败"]
    queued = [r for r in rows if r["status"] in ("排队", "已暂停", "进行中")]
    videos = db.query("SELECT * FROM videos WHERE created_at LIKE ?", (f"{day}%",))
    jobs = db.query("SELECT * FROM publish_jobs WHERE created_at LIKE ?", (f"{day}%",))
    published = [j for j in jobs if j["status"] == "已发布"]

    lines = [
        f"# 每日任务报告 · {day}（墨西哥城时间）",
        "",
        f"- 生成时间：{config.now_iso()}",
        f"- 账号：{snap['accounts']} 个（启用 {snap['active']}）· 每日计划 {snap['plan']} 条",
        f"- 今日任务：{snap['tasks']} 条（完成 {len(success)}，失败 {len(failed)}，待处理 {len(queued)}）",
        f"- 成品视频：{len(videos)} 个 · 已发布：{len(published)} 条",
        f"- 系统状态：{db.get_state('run_state')}",
        "",
        "## 完成明细",
        "",
        "| 账号 | 序号 | 计划时间 | 环节 | 成品 | 质检 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in rows:
        if r["status"] != "完成":
            continue
        name = Path(r["video_path"]).name if r["video_path"] else ""
        lines.append(f"| {r['code']} | {r['seq']} | {r['slot_time'] or ''} | {r['stage']} | {name} | {r['qc_notes'] or ''} |")

    lines += ["", "## 失败与待处理", "", "| 账号 | 序号 | 状态 | 失败环节 | 原因 | 重试次数 |", "| --- | --- | --- | --- | --- | --- |"]
    for r in failed + queued:
        lines.append(
            f"| {r['code']} | {r['seq']} | {r['status']} | {r['stage']} | {(r['error'] or '')[:80]} | {r['retries']} |"
        )

    lines += [
        "",
        "## 说明",
        "",
        "- 所有数字来自本机数据库的真实记录，没有数据的地方保持 0，不做估算。",
        "- 播放量等平台数据需要 TikTok 官方接口授权后才会有；未授权时数据页显示「暂不可用」。",
    ]

    path = config.dir_of("stats") / f"每日报告_{day}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")

    db.execute(
        """
        INSERT INTO reports (report_date, path, summary, created_at) VALUES (?, ?, ?, ?)
        ON CONFLICT(report_date) DO UPDATE SET path=excluded.path, summary=excluded.summary, created_at=excluded.created_at
        """,
        (day, str(path), f"完成 {len(success)} / 失败 {len(failed)} / 待处理 {len(queued)}", config.now_iso()),
    )
    db.log_event("INFO", "report", f"生成每日报告 {path.name}")
    return path
