"""Mexico Faith Studio Free · 软件入口。

启动：双击 start.bat，或
    .venv\\Scripts\\python.exe -m streamlit run app\\main.py
"""

from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import mfs.cloudsync as _cloudsync  # noqa: E402,F401  云端适配：本地运行时自动跳过

import traceback  # noqa: E402

import streamlit as st  # noqa: E402

from mfs import config, db, logsetup  # noqa: E402
from mfs.ui import accounts, common, home, login, network, publish, stats, video  # noqa: E402

log = logsetup.get_logger("mfs.app")

st.set_page_config(
    page_title="Mexico Faith Studio Free",
    page_icon="✝",
    layout="wide",
    initial_sidebar_state="collapsed",
)

PAGES = {
    "主界面": home.render,
    "账号管理": accounts.render,
    "墨西哥网络": network.render,
    "AI视频制作": video.render,
    "发布管理": publish.render,
    "数据统计": stats.render,
}


def main() -> None:
    try:
        db.init_db()
        config.settings()
    except Exception as exc:
        log.exception("初始化失败")
        st.error(f"初始化失败：{exc}")
        st.stop()

    common.inject_css()

    # 登录闸门：未通过服务端会话校验者只能停在登录页
    login.render_gate()
    common.auth_bar()

    page = st.session_state.get("page", "主界面")
    if page not in PAGES:
        page = "主界面"
        st.session_state["page"] = page
    if st.session_state.get("_last_page") != page:
        st.session_state["_last_page"] = page
        log.info("打开页面：%s", page)
    try:
        PAGES[page]()
    except Exception as exc:  # 页面级兜底：写日志 + 界面上直接说明，不留白屏
        log.error("页面「%s」渲染失败：%s\n%s", page, exc, traceback.format_exc())
        st.error(f"页面「{page}」出错了：{exc}")
        st.caption("完整堆栈已写入 07_系统日志\\app_YYYYMMDD.log，可把这段日志发给助手定位。")
        if st.button("返回主界面", key="err_back"):
            st.session_state["page"] = "主界面"
            st.rerun()


main()

