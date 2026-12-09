"""界面公共组件：主题、页头、返回按钮、状态标签。"""

from __future__ import annotations

import streamlit as st

CSS = """
<style>
  .block-container {padding-top: 1.8rem; padding-bottom: 3rem; max-width: 1180px;}
  div[data-testid="stMetric"] {
      background: #FFFFFF08; border: 1px solid #C9A22740; border-radius: 12px; padding: 12px 14px;
  }
  div[data-testid="stMetricLabel"] p {font-size: .82rem; opacity: .8;}
  div[data-testid="stMetricValue"] {font-size: 1.5rem;}
  .mfs-title {font-size: 1.9rem; font-weight: 700; margin-bottom: .1rem;
              font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC", sans-serif;
              -webkit-font-smoothing: antialiased;}
  .mfs-sub {opacity: .72; font-size: .9rem; margin-bottom: 1.1rem;}
  .mfs-note {opacity: .72; font-size: .84rem;}
  .mfs-tag {display:inline-block; padding:2px 10px; border-radius:999px; font-size:.78rem;
            border:1px solid #C9A22755; color:#E8C766; background:#C9A22714;}
  .mfs-tag-grey {border-color:#8A8F98; color:#B9BEC7; background:#8A8F9814;}
  div.stButton > button {border-radius: 10px;}
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


def go(page: str) -> None:
    st.session_state["page"] = page
    st.rerun()


def page_header(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="mfs-title">{title}</div>', unsafe_allow_html=True)
    if subtitle:
        st.markdown(f'<div class="mfs-sub">{subtitle}</div>', unsafe_allow_html=True)


def back_button(key: str = "back") -> None:
    if st.button("← 返回主界面", key=key):
        go("主界面")


def note(text: str) -> None:
    st.markdown(f'<div class="mfs-note">{text}</div>', unsafe_allow_html=True)


def tag(text: str, grey: bool = False) -> str:
    cls = "mfs-tag mfs-tag-grey" if grey else "mfs-tag"
    return f'<span class="{cls}">{text}</span>'


# ---------------------------------------------------------------- 登录态顶栏
def auth_bar() -> None:
    """已登录后显示：当前管理员、修改密码、退出登录。"""
    from .. import auth as _auth

    token = str(st.session_state.get("_auth_token") or "")
    user = str(st.session_state.get("_auth_user") or "")
    row = _auth.verify_session(token)
    if row is None:
        st.session_state.clear()
        st.rerun()

    left, mid, right = st.columns([6, 1.1, 1.1])
    with left:
        st.markdown(
            f'<div class="mfs-note">🔒 已登录：<b>{user}</b> · 空闲 {_auth.IDLE_MINUTES} 分钟自动退出</div>',
            unsafe_allow_html=True,
        )
    if mid.button("修改密码", key="_auth_open_chpwd", use_container_width=True):
        st.session_state["_auth_show_chpwd"] = not st.session_state.get("_auth_show_chpwd", False)
    if right.button("退出登录", key="_auth_logout", use_container_width=True):
        _auth.revoke(token, reason="user_logout")
        st.session_state.clear()
        st.rerun()

    if st.session_state.get("_auth_show_chpwd"):
        with st.form("auth_chpwd_form"):
            st.caption("修改管理员密码：保存后其他已登录设备会被强制退出。")
            old = st.text_input("当前密码", type="password", key="_chpwd_old")
            p1 = st.text_input("新密码", type="password", key="_chpwd_new",
                               help=f"至少 {_auth.MIN_PASSWORD_LEN} 位，需含字母和数字")
            p2 = st.text_input("确认新密码", type="password", key="_chpwd_new2")
            ok_clicked = st.form_submit_button("保存新密码")
        if ok_clicked:
            if p1 != p2:
                st.error("两次输入的新密码不一致")
            else:
                ok, msg = _auth.change_password(user, old, p1)
                if ok:
                    st.session_state["_auth_show_chpwd"] = False
                    st.success(msg + "，请重新登录。")
                    st.session_state.clear()
                    st.rerun()
                else:
                    st.error(msg)
    st.divider()
