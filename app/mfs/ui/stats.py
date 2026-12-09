"""数据统计 + 自动任务管理（第七阶段）。真实数据才显示，拿不到就写「暂不可用」。"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from .. import config, db, pipeline, services
from . import common
from . import login as _login


def _flash() -> None:
    item = st.session_state.pop("stats_flash", None)
    if item:
        st.success(item[1]) if item[0] == "ok" else st.error(item[1])


def _set_flash(kind: str, msg: str) -> None:
    st.session_state["stats_flash"] = (kind, msg)


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    common.page_header(
        "数据统计",
        "所有数字都来自本机数据库与 TikTok 官方接口的真实返回；拿不到的就写「暂不可用」，不做估算、不改写。",
    )
    common.back_button("back_stats")
    _flash()

    snap = services.console_snapshot()
    task_rows = pipeline.task_overview()
    done = sum(1 for r in task_rows if r["status"] == "完成")
    failed = sum(1 for r in task_rows if r["status"] == "失败")
    # 成品视频按「任务」去重计数：同一条任务重跑多次只算 1 条
    videos = db.scalar(
        "SELECT COUNT(*) FROM (SELECT MAX(v.id) FROM videos v JOIN tasks t ON t.id = v.task_id "
        "WHERE t.task_date = ? GROUP BY v.task_id)",
        (snap["day"],),
    )
    jobs = db.query("SELECT * FROM publish_jobs WHERE created_at LIKE ?", (f"{snap['day']}%",))
    published = sum(1 for j in jobs if j["status"] == "已发布")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("今日任务", f"{done}/{len(task_rows)}")
    c2.metric("成品视频", videos)
    c3.metric("已发布", published)
    c4.metric("失败", failed)
    c5.metric("系统状态", snap["run_state"])

    tab_data, tab_account, tab_tasks = st.tabs(["平台数据", "分账号", "任务与报告"])

    with tab_data:
        _data_tab()
    with tab_account:
        _account_tab()
    with tab_tasks:
        _tasks_tab(task_rows)


def _data_tab() -> None:
    stats = services.stats_snapshot()
    totals = stats["totals"]
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("播放量", f"{totals['views']:,}")
    c2.metric("点赞", f"{totals['likes']:,}")
    c3.metric("评论", f"{totals['comments']:,}")
    c4.metric("分享", f"{totals['shares']:,}")
    c5.metric("粉丝变化", f"{totals['follows']:,}")

    if totals["records"] == 0:
        st.info(
            "还没有平台数据。播放/点赞/评论/分享需要 TikTok 官方接口授权后同步，"
            "或你人工发布后在「发布记录」标记；软件不会用假数字填充。"
        )
    else:
        st.caption(f"数据记录 {totals['records']} 条，来自官方接口真实返回。")

    st.markdown("#### 暂不可用的指标（官方接口没有返回就不显示数值）")
    st.dataframe(
        pd.DataFrame([
            {"指标": "平均观看时长", "状态": "暂不可用", "说明": "TikTok 开放接口不提供；需平台后台截图或等接口更新"},
            {"指标": "完播率", "状态": "暂不可用", "说明": "同上，官方未开放，不用估算值填充"},
            {"指标": "粉丝增长曲线", "状态": "需授权", "说明": "需要 user.info.stats 权限并通过应用审核"},
        ]),
        hide_index=True, use_container_width=True,
    )

    b1, b2 = st.columns(2)
    if b1.button("同步官方数据（仅已授权账号）", use_container_width=True):
        from .. import tiktok

        ok, msg = tiktok.sync_metrics()
        _set_flash("ok" if ok else "err", msg)
        st.rerun()
    if b2.button("刷新页面数据", use_container_width=True):
        st.rerun()


def _account_tab() -> None:
    rows = db.query(
        """
        SELECT a.code, a.name_zh, a.followers,
               COALESCE(SUM(m.views),0) AS views, COALESCE(SUM(m.likes),0) AS likes,
               COALESCE(SUM(m.comments),0) AS comments, COALESCE(SUM(m.shares),0) AS shares,
               (SELECT COUNT(*) FROM (SELECT MAX(v.id) FROM videos v JOIN tasks t2 ON t2.id = v.task_id
                                     WHERE v.account_id = a.id GROUP BY v.task_id)) AS videos,
               (SELECT COUNT(*) FROM tasks t WHERE t.account_id = a.id AND t.task_date = ? AND t.status='完成') AS done_today
        FROM accounts a LEFT JOIN metrics m ON m.account_id = a.id
        GROUP BY a.id ORDER BY a.code
        """,
        (config.today(),),
    )
    df = pd.DataFrame(
        [
            {
                "编号": r["code"], "中文名": r["name_zh"] or "", "粉丝": r["followers"],
                "今日完成": r["done_today"], "累计成品": r["videos"],
                "播放": r["views"], "点赞": r["likes"], "评论": r["comments"], "分享": r["shares"],
            }
            for r in rows
        ]
    )
    st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 520))


def _tasks_tab(rows: list[dict]) -> None:
    st.markdown("#### 生产调度")
    pending = [r for r in rows if r["status"] in ("排队", "失败")]
    stopped = pipeline.stop_requested()
    st.markdown(
        f"待生产 **{len(pending)}** 条 · 已完成 **{sum(1 for r in rows if r['status'] == '完成')}** 条 · "
        f"紧急停止：**{'已按下' if stopped else '未按下'}** · 系统状态：**{db.get_state('run_state')}**"
    )

    c1, c2, c3 = st.columns(3)
    limit = c1.number_input("本次批量生产条数", min_value=1, max_value=10, value=2)
    if c2.button("开始批量生产", type="primary", use_container_width=True):
        with st.status(f"批量生产 {limit} 条…", expanded=True) as status:
            box = st.empty()
            ok, msg = pipeline.run_batch(limit=int(limit), progress=lambda m: box.write(f"· {m}"))
            status.update(label=msg, state="complete" if ok else "error")
        st.rerun()
    if c3.button("紧急停止（下一条之前生效）", use_container_width=True):
        pipeline.request_stop()
        _set_flash("ok", "已发出紧急停止：当前这条做完就停，不会再开新的一条")
        st.rerun()

    if stopped:
        if st.button("解除紧急停止", use_container_width=False):
            pipeline.clear_stop()
            st.rerun()

    st.divider()
    st.markdown("#### 失败重试")
    failed = [r for r in rows if r["status"] == "失败"]
    if not failed:
        st.caption("当前没有失败任务。")
    else:
        labels = {f"{r['code']} · 第{r['seq']}条 · {r['stage']} · {(r['error'] or '')[:40]}": r for r in failed}
        picked = st.selectbox("选择要重试的任务", list(labels))
        if st.button("重新生产这一条", use_container_width=False):
            task = labels[picked]
            with st.status("重试中…", expanded=True) as status:
                ok, msg, info = pipeline.retry_task(int(task["id"]))
                status.update(label=msg, state="complete" if ok else "error")
            st.rerun()

    st.divider()
    st.markdown("#### 每日任务报告")
    b1, b2 = st.columns(2)
    if b1.button("生成今天的报告（Markdown）", use_container_width=True):
        path = pipeline.daily_report()
        _set_flash("ok", f"已生成：{path}")
        st.rerun()
    report = db.query_one("SELECT * FROM reports ORDER BY report_date DESC LIMIT 1")
    if report:
        path = Path(report["path"])
        common.note(f"最近一份：{path.name} · {report['summary']}")
        if path.exists():
            b2.download_button("下载报告", path.read_bytes(), file_name=path.name, use_container_width=True)
            with st.expander("直接看报告内容", expanded=False):
                st.markdown(path.read_text(encoding="utf-8"))

    st.divider()
    with st.expander("调度规则（写死，不猜）", expanded=False):
        st.markdown(
            """
- **分批处理**：一次点「开始批量生产」默认做 2 条，8GB 机器不会把内存打满；要更多就改条数再点。
- **暂停 / 继续**：主界面两个按钮直接改任务状态，排队中的任务会停下/放回。
- **失败重试**：失败原因写进任务与日志；重试会重新生成脚本再走一遍，最多自动重试 3 次，之后必须你手动点。
- **断点恢复**：所有环节状态都在 SQLite 里，关掉软件再打开，从没完成的那一步继续。
- **紧急停止**：不会硬杀 FFmpeg 进程（避免留下半个文件），而是在下一条开始前生效。
- **网络异常**：会先把任务暂停；网络连续 2 次检测通过后自动放回队列。
            """
        )
