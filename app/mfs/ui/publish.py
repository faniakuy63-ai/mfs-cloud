"""发布管理（第六阶段）：官方接口授权、Direct Post、发布记录、人工发布清单。"""

from __future__ import annotations

import csv
from pathlib import Path

import pandas as pd
import streamlit as st

from .. import config, content, db, services, tiktok
from . import common
from . import login as _login


def _flash() -> None:
    item = st.session_state.pop("pub_flash", None)
    if item:
        st.success(item[1]) if item[0] == "ok" else st.error(item[1])


def _set_flash(kind: str, msg: str) -> None:
    st.session_state["pub_flash"] = (kind, msg)


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    common.page_header(
        "发布管理",
        "优先用 TikTok 官方 Content Posting API（免费）；应用未过审或未授权时，走「人工发布模式」，导出清单+成品自己发。不模拟点击、不绕过验证码。",
    )
    common.back_button("back_publish")
    _flash()

    apps = tiktok.app_config()
    accounts = [dict(r) for r in db.query("SELECT * FROM accounts ORDER BY code")]
    authed = [a for a in accounts if a["auth_status"] == "已授权" and db.get_token(int(a["id"]))]
    jobs = db.query("SELECT * FROM publish_jobs ORDER BY id DESC LIMIT 100")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("TikTok 应用", "已配置" if apps["configured"] else "未配置")
    c2.metric("已授权账号", f"{len(authed)} / {len(accounts)}")
    c3.metric("发布任务", len(jobs))
    c4.metric("已发布", sum(1 for j in jobs if j["status"] == "已发布"))

    tab_auth, tab_app, tab_jobs, tab_manual = st.tabs(["账号授权", "官方应用配置", "发布记录", "人工发布清单"])

    with tab_auth:
        _auth_tab(accounts, apps)
    with tab_app:
        _app_tab(apps)
    with tab_jobs:
        _jobs_tab(jobs)
    with tab_manual:
        _manual_tab(accounts)


def _app_tab(apps: dict) -> None:
    st.markdown("#### TikTok 开发者应用")
    st.markdown(
        """
1. 打开 <https://developers.tiktok.com/> 创建应用，申请 **Content Posting API** 权限（`video.publish` / `video.upload`）。
2. 应用审核通过后，把 `client_key`、`client_secret` 填到下面，重定向地址填 `http://127.0.0.1:8787/callback`。
3. 审核未通过的应用只能「上传到草稿箱」，不能公开直发——这是平台规则，软件不绕过。
        """
    )
    with st.form("tiktok_app"):
        client_key = st.text_input("client_key", apps["client_key"])
        client_secret = st.text_input("client_secret（已保存则留空不改）", type="password")
        redirect_uri = st.text_input("重定向地址", apps["redirect_uri"])
        saved = st.form_submit_button("保存应用凭据", type="primary")
    if saved:
        ok, msg = tiktok.save_app(client_key, client_secret, redirect_uri)
        _set_flash("ok" if ok else "err", msg)
        st.rerun()

    st.divider()
    st.markdown("#### 本机回调服务（授权时必须开着）")
    st.code(r".venv\Scripts\python.exe tools\tiktok_oauth.py", language="bat")
    common.note("它只在本机 127.0.0.1:8787 起一个小服务，接收 TikTok 回调的 code，然后自动换取 token 并加密存库。")

    with st.expander("官方接口用到的权限与调用顺序", expanded=False):
        st.markdown(
            """
- `POST /v2/oauth/token/`：用 code 换 access_token / refresh_token；
- `POST /v2/post/publish/video/init/`：申请上传地址（Direct Post 或 草稿）；
- `PUT upload_url`：把 mp4 传上去；
- `POST /v2/post/publish/status/fetch/`：查发布状态；
- `POST /v2/video/list/`：拉真实播放/点赞/评论/分享。
- 全部为官方免费接口，不需要任何第三方代发服务。
            """
        )


def _auth_tab(accounts: list[dict], apps: dict) -> None:
    if not apps["configured"]:
        st.warning("先在「官方应用配置」里填 client_key / client_secret，才能开始授权。")
    labels = {f"{a['code']} · {a['name_zh'] or a['name']}": a for a in accounts}
    picked = st.selectbox("选择要授权的账号", list(labels))
    account = labels[picked]

    token = db.get_token(int(account["id"]))
    c1, c2, c3 = st.columns(3)
    c1.metric("授权状态", account["auth_status"])
    c2.metric("Token", "已保存" if token else "无")
    c3.metric("过期时间", (token or {}).get("expires_at", "—")[:19] if token else "—")

    b1, b2 = st.columns(2)
    if b1.button("生成授权链接（复制到浏览器打开）", use_container_width=True, disabled=not apps["configured"]):
        ok, url = tiktok.authorize_url(account["code"])
        if ok:
            st.session_state["tt_url"] = url
        else:
            _set_flash("err", url)
        st.rerun()
    if b2.button("刷新 token", use_container_width=True, disabled=not token):
        ok, msg = tiktok.refresh(int(account["id"]))
        _set_flash("ok" if ok else "err", msg)
        st.rerun()

    if st.session_state.get("tt_url"):
        st.code(st.session_state["tt_url"], language="text")
        st.caption("打开链接 → 登录该账号 → 同意授权 → 回调页会显示 code；把它粘到下面。")

    with st.form(f"manual_code_{account['id']}"):
        code = st.text_input("回调拿到的 code（或直接填完整回调 URL）")
        state = st.text_input("state（完整 URL 里带的话会自动解析，可留空）", value="")
        submitted = st.form_submit_button("提交 code 换 token")
    if submitted:
        raw_code, raw_state = code.strip(), state.strip()
        if raw_code.startswith("http"):
            from urllib.parse import parse_qs, urlparse

            q = parse_qs(urlparse(raw_code).query)
            raw_code = (q.get("code") or [""])[0]
            raw_state = (q.get("state") or [""])[0]
        if not raw_code:
            _set_flash("err", "没有拿到 code")
        else:
            ok, msg = tiktok.exchange_code(account["code"], raw_code, raw_state)
            _set_flash("ok" if ok else "err", msg)
            st.rerun()

    st.divider()
    st.markdown("#### 授权矩阵")
    df = pd.DataFrame(
        [
            {
                "编号": a["code"],
                "账号": a["name"],
                "中文名": a["name_zh"] or "",
                "授权状态": a["auth_status"],
                "Token": "有" if db.get_token(int(a["id"])) else "—",
                "粉丝数（真实）": a["followers"],
            }
            for a in accounts
        ]
    )
    st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 520))

    if st.button("同步账号真实粉丝数（官方接口）", disabled=not authed_any(accounts)):
        synced = 0
        for a in accounts:
            if a["auth_status"] != "已授权" or not db.get_token(int(a["id"])):
                continue
            info = tiktok.user_info(int(a["id"]))
            if info.get("ok"):
                user = info["data"]
                db.update_account(int(a["id"]), {"followers": int(user.get("follower_count", 0))})
                synced += 1
        _set_flash("ok" if synced else "err", f"已同步 {synced} 个账号的真实粉丝数" if synced else "没有可同步的账号")
        st.rerun()


def authed_any(accounts: list[dict]) -> bool:
    return any(a["auth_status"] == "已授权" for a in accounts)


def _jobs_tab(jobs) -> None:
    if not jobs:
        st.info("还没有发布任务。到「AI视频制作」生产一条成品，这里会自动出现一条待发布记录。")
        return
    df = pd.DataFrame(
        [
            {
                "ID": j["id"],
                "视频ID": j["video_id"],
                "账号ID": j["account_id"],
                "方式": j["mode"],
                "计划时间": j["scheduled"] or "",
                "状态": j["status"],
                "post_id": (j["post_id"] or "")[:16],
                "错误": (j["error"] or "")[:50],
            }
            for j in jobs
        ]
    )
    st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 700))

    st.divider()
    options = {f"#{j['id']} · 视频{j['video_id']} · {j['status']}": j for j in jobs}
    picked = st.selectbox("选择一条发布任务", list(options))
    job = options[picked]
    privacy = st.selectbox("可见性（审核通过前只能选「仅自己可见」）",
                           ["SELF_ONLY", "MUTUAL_FOLLOW_FRIENDS", "PUBLIC_TO_EVERYONE"], index=0)
    b1, b2, b3 = st.columns(3)
    if b1.button("通过官方接口发布", type="primary", use_container_width=True):
        ok, msg = tiktok.publish_job(int(job["id"]), privacy)
        _set_flash("ok" if ok else "err", msg)
        st.rerun()
    if b2.button("刷新官方状态", use_container_width=True):
        ok, msg = tiktok.refresh_job_status(int(job["id"]))
        _set_flash("ok" if ok else "err", msg)
        st.rerun()
    if b3.button("标记为人工已发布", use_container_width=True):
        db.execute("UPDATE publish_jobs SET status='已发布', mode='人工发布', updated_at=? WHERE id=?",
                   (config.now_iso(), int(job["id"])))
        _set_flash("ok", "已标记为人工发布（仅记录，软件不会假装调用了平台）")
        st.rerun()


def _manual_tab(accounts: list[dict]) -> None:
    st.markdown("#### 人工发布清单（官方接口没通时用）")
    rows = tiktok.manual_rows()
    if not rows:
        st.info("今天还没有成品视频。到「AI视频制作」生产几条，这里会自动列出。")
        return
    df = pd.DataFrame(
        [
            {
                "账号": r["code"],
                "序号": r["seq"],
                "计划时间": r["slot_time"] or "",
                "成品文件": Path(r["file_path"]).name,
                "标题（西语）": (r["title_es"] or "")[:60],
                "标签": (r["hashtags"] or "")[:50],
                "质检": (r["qc_notes"] or "")[:40],
            }
            for r in rows
        ]
    )
    st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 620))

    b1, b2 = st.columns(2)
    if b1.button("导出发布清单 CSV（含完整文案）", use_container_width=True):
        target = tiktok.export_manual_csv()
        _set_flash("ok", f"已导出 {len(rows)} 条：{target}")
        st.rerun()
    if b2.button("打开成品根目录", use_container_width=True):
        ok, msg = services.open_folder(config.output_root())
        _set_flash("ok" if ok else "err", msg)
        st.rerun()

    st.divider()
    st.markdown("#### 人工发布注意")
    st.markdown(
        """
- 10 个账号共用同一条墨西哥静态 IP，发布前先确认「墨西哥网络」页检测通过；
- 发布时间按每个账号设定的时段（墨西哥城时间），别在同一分钟集中发 30 条；
- 文案、标签、封面在清单里都给了，直接复制即可；
- 发布完回到「发布记录」点「标记为人工已发布」，数据统计里才有真实发布数。
        """
    )
