"""主界面：8 个按钮 + 今日状态概览。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import config, db, logsetup, services
from . import common
from . import login as _login


def _run_badge(state: str) -> str:
    colors = {"运行中": ("#1F7A4D", "#D6F5E3"), "已暂停": ("#8A6D1A", "#FBF0CE"), "停止": ("#5A6068", "#E7E9EC")}
    bg, fg = colors.get(state, colors["停止"])
    return f'<span style="background:{bg};color:{fg};padding:3px 12px;border-radius:999px;font-size:.8rem;">{state}</span>'


def _show_flash() -> None:
    item = st.session_state.pop("flash", None)
    if not item:
        return
    if item.get("kind") == "ok":
        st.success(item["msg"])
    elif item.get("kind") == "warn":
        st.warning(item["msg"])
    else:
        st.error(item["msg"])


def _run_action(action) -> None:
    ok, msg = action()
    st.session_state["flash"] = {"kind": "ok" if ok else "err", "msg": msg}
    st.rerun()


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    cfg = config.settings()
    snap = services.console_snapshot()
    common.page_header(
        cfg["app"]["name_zh"],
        f"{cfg['app']['stage']} · 全部免费开源 · 今日 {snap['day']}（墨西哥城时间）",
    )
    _show_flash()

    state = snap["run_state"]
    st.markdown(
        f"系统状态：{_run_badge(state)} &nbsp;&nbsp; 今日任务 {snap['tasks']}/{snap['plan']} 条 &nbsp;&nbsp; "
        f"已完成 {snap['done']} · 失败 {snap['failed']} · 排队 {snap['queued']}",
        unsafe_allow_html=True,
    )
    st.write("")

    row1 = st.columns(4)
    row2 = st.columns(4)

    if row1[0].button("▶  启动系统", use_container_width=True, type="primary"):
        _run_action(services.start_system)
    if row1[1].button("⏸  暂停任务", use_container_width=True):
        _run_action(services.pause_tasks)
    if row1[2].button("⏵  继续任务", use_container_width=True):
        _run_action(services.resume_tasks)
    if row1[3].button("👤  账号管理", use_container_width=True):
        common.go("账号管理")

    if row2[0].button("🌐  墨西哥网络", use_container_width=True):
        common.go("墨西哥网络")
    if row2[1].button("🎬  AI视频制作", use_container_width=True):
        common.go("AI视频制作")
    if row2[2].button("📤  发布管理", use_container_width=True):
        common.go("发布管理")
    if row2[3].button("📊  数据统计", use_container_width=True):
        common.go("数据统计")

    st.write("")
    st.progress(snap["progress"], text=f"今日完成进度 {snap['done']} / {snap['plan']}")

    m1, m2, m3, m4, m5 = st.columns(5)
    m1.metric("账号", f"{snap['active']}/{snap['accounts']}")
    m2.metric("今日任务", snap["tasks"])
    m3.metric("已完成", snap["done"])
    m4.metric("失败", snap["failed"])
    m5.metric("已发布", snap["published"])

    st.write("")
    st.markdown("#### 今日任务队列")
    rows = db.query(
        """
        SELECT a.code, a.name_zh, t.seq, t.slot_time, t.stage, t.status, t.error
        FROM tasks t JOIN accounts a ON a.id = t.account_id
        WHERE t.task_date = ? ORDER BY a.code, t.seq
        """,
        (snap["day"],),
    )
    if rows:
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "账号": r["code"],
                        "方向": r["name_zh"] or "",
                        "序号": r["seq"],
                        "计划时间": r["slot_time"] or "",
                        "当前环节": r["stage"],
                        "状态": r["status"],
                        "错误": (r["error"] or "")[:40],
                    }
                    for r in rows
                ]
            ),
            hide_index=True,
            use_container_width=True,
            height=min(35 * len(rows) + 45, 1180),
        )
    else:
        st.info("今天还没有任务。点击上方「启动系统」会按 10 个账号 × 每日条数生成队列。")

    st.write("")
    with st.expander("免费模式说明 / 资源占用", expanded=False):
        st.markdown(
            """
- 本软件**不调用任何收费接口**：脚本由免费本地方案生成，图片/视频用免费开源模型，配音用 Piper，字幕用 Whisper，剪辑用 FFmpeg。
- 8GB 内存的机器不加载大模型；能跑什么、跑不动什么，会在「AI视频制作」页按你的真实硬件给出结论，不会假装能跑。
- 阶段一（当前）只做界面、数据库、账号管理和任务队列；后面的环节点开会明确写“第几阶段开发”，不会有按了没反应的按钮。
            """
        )
        health = services.system_health()
        st.caption(
            f"内存 {health['ram_gb']} GB · CPU {health['cpu_cores']} 核 · 磁盘剩余 {health['disk_free_gb']} GB · "
            f"数据库 {health['db_size_mb']} MB（{health['db_check']}）"
        )
        lines = logsetup.tail(12)
        if lines:
            st.code("\n".join(lines), language="text")
