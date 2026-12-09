"""账号管理：10 个账号档案、授权状态、今日任务、CSV 导入导出。"""

from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import streamlit as st

from .. import config, db, services
from . import common
from . import login as _login

SLOT_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def _validate_slots(text: str) -> tuple[bool, str]:
    if not text.strip():
        return True, ""
    for chunk in text.replace("，", ",").split(","):
        chunk = chunk.strip()
        if chunk and not SLOT_RE.match(chunk):
            return False, f"时段格式错误：{chunk}（应为 HH:MM，例如 06:30）"
    return True, ""


def _overview(rows: list[dict]) -> None:
    st.dataframe(
        pd.DataFrame(
            [
                {
                    "编号": r["code"],
                    "账号名称": r["name"],
                    "中文名": r["name_zh"] or "",
                    "主题组": r["group_code"],
                    "授权状态": r["auth_status"],
                    "今日任务": f"{r['tasks_done']}/{r['tasks_today'] or r['posts_per_day']}",
                    "生成状态": r["current_stage"],
                    "粉丝数": r["followers"],
                    "状态": services.STATUS_OPTIONS.get(r["status"], r["status"]),
                }
                for r in rows
            ]
        ),
        hide_index=True,
        use_container_width=True,
        height=min(35 * len(rows) + 45, 1180),
    )


def _profile_tab(account: dict) -> None:
    group_codes = list(services.GROUP_OPTIONS.keys())
    g_index = group_codes.index(account["group_code"]) if account["group_code"] in group_codes else 0
    status_keys = list(services.STATUS_OPTIONS.keys())
    s_index = status_keys.index(account["status"]) if account["status"] in status_keys else 0
    auth_index = services.AUTH_OPTIONS.index(account["auth_status"]) if account["auth_status"] in services.AUTH_OPTIONS else 0

    with st.form(f"profile_{account['id']}"):
        c1, c2, c3 = st.columns(3)
        name = c1.text_input("账号名称（西语）", account["name"] or "")
        name_zh = c2.text_input("中文名", account["name_zh"] or "")
        tiktok_username = c3.text_input("TikTok 用户名", account["tiktok_username"] or "")
        group_code = c1.selectbox("主题组", group_codes, index=g_index, format_func=lambda x: services.GROUP_OPTIONS[x])
        niche = c2.text_input("子定位", account["niche"] or "")
        auth_status = c3.selectbox("授权状态", services.AUTH_OPTIONS, index=auth_index)

        direction = st.text_area("内容方向（第三阶段会作为选题的硬约束）", account["content_direction"] or "", height=100)
        audience = st.text_input("目标受众", account["audience"] or "")
        slots = st.text_input("发布时段（墨西哥城时间，逗号分隔）", account["posting_slots"] or "")
        hashtags = st.text_input("默认标签", account["default_hashtags"] or "")

        d1, d2, d3 = st.columns(3)
        posts = d1.number_input("每日条数", min_value=1, max_value=10, value=int(account["posts_per_day"] or 3))
        followers = d2.number_input("粉丝数（真实数据，未获取填 0）", min_value=0, value=int(account["followers"] or 0))
        status = d3.selectbox("账号状态", status_keys, index=s_index, format_func=lambda s: services.STATUS_OPTIONS.get(s, s))

        video_dir = st.text_input("视频目录", account["video_dir"] or "")
        notes = st.text_area("备注", account["notes"] or "", height=70)
        saved = st.form_submit_button("保存修改", type="primary")

    if saved:
        ok_slots, msg = _validate_slots(slots)
        if not ok_slots:
            st.error(msg)
            return
        payload = {
            "code": account["code"],
            "name": name.strip() or account["name"],
            "name_zh": name_zh.strip(),
            "group_code": group_code,
            "group_name": services.GROUP_OPTIONS.get(group_code, ""),
            "niche": niche.strip(),
            "content_direction": direction.strip(),
            "audience": audience.strip(),
            "posting_slots": ",".join(x.strip() for x in slots.replace("，", ",").split(",") if x.strip()),
            "default_hashtags": hashtags.strip(),
            "tiktok_username": tiktok_username.strip(),
            "auth_status": auth_status,
            "followers": int(followers),
            "posts_per_day": int(posts),
            "status": status,
            "video_dir": video_dir.strip() or str(config.output_root() / account["code"]),
            "notes": notes.strip(),
        }
        ok, msg = services.save_account(payload, account_id=int(account["id"]))
        if ok:
            st.success(msg)
            st.rerun()
        else:
            st.error(msg)

    st.divider()
    a1, a2 = st.columns([1, 2])
    if a1.button("打开该账号视频目录", key=f"open_{account['id']}"):
        target = Path(account["video_dir"] or config.output_root() / account["code"])
        target.mkdir(parents=True, exist_ok=True)
        ok, msg = services.open_folder(target)
        st.toast(msg) if ok else st.error(msg)
    with a2:
        common.note("删除账号会连同它的今日任务一起删除，磁盘上的视频文件不动。")

    with st.expander("删除这个账号"):
        typed = st.text_input(f"输入编号 {account['code']} 确认", key=f"del_{account['id']}")
        if st.button("确认删除", key=f"delbtn_{account['id']}", disabled=typed.strip() != account["code"]):
            ok, msg = services.remove_account(int(account["id"]))
            if ok:
                st.success(msg)
                st.rerun()
            else:
                st.error(msg)


def _import_tab() -> None:
    st.markdown("**下载模板 / 导出当前账号**")
    c1, c2, c3 = st.columns(3)
    template_path = services.write_template_csv()
    c1.download_button(
        "下载导入模板（CSV）",
        data=template_path.read_bytes(),
        file_name="账号导入模板.csv",
        mime="text/csv",
        use_container_width=True,
    )
    if c2.button("导出当前 10 个账号", use_container_width=True):
        export_path = services.export_accounts_csv()
        st.success(f"已导出：{export_path}")
        st.download_button(
            "保存到本机",
            data=export_path.read_bytes(),
            file_name="账号导出.csv",
            mime="text/csv",
            key="dl_export",
        )
    if c3.button("打开账号目录", use_container_width=True):
        ok, msg = services.open_folder(config.dir_of("accounts"))
        st.toast(msg) if ok else st.error(msg)

    st.divider()
    st.markdown("**导入账号（按“编号”新增或覆盖）**")
    uploaded = st.file_uploader("选择 CSV 文件（UTF-8 编码，推荐用上面的模板）", type=["csv"])
    overwrite = st.checkbox("编号已存在时覆盖资料", value=True)
    if uploaded is not None:
        target = config.dir_of("accounts") / "账号导入.csv"
        target.write_bytes(uploaded.getvalue())
        st.caption(f"已接收文件：{target}")
        if st.button("开始导入", type="primary"):
            ok, msg = services.import_accounts_csv(target, overwrite=overwrite)
            (st.success if ok else st.error)(msg)
            if ok:
                st.rerun()

    fixed = config.dir_of("accounts") / "账号导入.csv"
    if fixed.exists():
        common.note(f"也可以直接把 CSV 放到 {fixed} 后点下面的按钮导入。")
        if st.button("从固定文件导入"):
            ok, msg = services.import_accounts_csv(fixed, overwrite=overwrite)
            (st.success if ok else st.error)(msg)
            if ok:
                st.rerun()


def _create_tab() -> None:
    with st.form("create_account"):
        c1, c2, c3 = st.columns(3)
        code = c1.text_input("编号", services.next_account_code())
        name = c2.text_input("账号名称（西语）", "")
        name_zh = c3.text_input("中文名", "")
        group_code = c1.selectbox("主题组", list(services.GROUP_OPTIONS), format_func=lambda x: services.GROUP_OPTIONS[x])
        niche = c2.text_input("子定位", "")
        posts = c3.number_input("每日条数", min_value=1, max_value=10, value=3)
        direction = st.text_area("内容方向", "", height=80)
        slots = st.text_input("发布时段", "08:00,13:00,20:00")
        hashtags = st.text_input("默认标签", "")
        created = st.form_submit_button("创建账号", type="primary")

    if created:
        if not name.strip():
            st.error("账号名称不能为空")
            return
        if db.get_account_by_code(code.strip()):
            st.error(f"编号 {code} 已存在")
            return
        ok_slots, msg = _validate_slots(slots)
        if not ok_slots:
            st.error(msg)
            return
        payload = {
            "code": code.strip(),
            "name": name.strip(),
            "name_zh": name_zh.strip(),
            "group_code": group_code,
            "group_name": services.GROUP_OPTIONS.get(group_code, ""),
            "niche": niche.strip(),
            "content_direction": direction.strip(),
            "posting_slots": slots,
            "default_hashtags": hashtags.strip(),
            "posts_per_day": int(posts),
            "status": "active",
        }
        ok, msg = services.save_account(payload)
        (st.success if ok else st.error)(msg)
        if ok:
            st.rerun()


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    rows = services.account_rows()
    common.page_header("账号管理", "10 个账号独立定位、独立目录；授权状态与粉丝数只记真实值。")
    common.back_button("back_accounts")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("账号总数", len(rows))
    c2.metric("启用中", sum(1 for r in rows if r["status"] == "active"))
    c3.metric("已授权", sum(1 for r in rows if r["auth_status"] == "已授权"))
    c4.metric("今日任务", sum(r["tasks_today"] for r in rows))

    _overview(rows)

    if not rows:
        st.warning("账号表为空。可以到「新建账号」创建，或删除 data\\faith_studio.db 后重启重新初始化。")
        _create_tab()
        return

    labels = {f"{r['code']} · {r['name']}（{r['name_zh'] or '未命名'}）": r for r in rows}
    selected = st.selectbox("选择账号", list(labels), key="account_pick")
    account = db.get_account(int(labels[selected]["id"]))
    if account is None:
        st.error("账号已不存在，请刷新")
        return

    tabs = st.tabs(["账号档案", "导入 / 导出", "新建账号"])
    with tabs[0]:
        _profile_tab(dict(account))
    with tabs[1]:
        _import_tab()
    with tabs[2]:
        _create_tab()
