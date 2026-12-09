"""登录闸门：首次设置密码 / 管理员登录 / 强制修改密码。

main.py 在渲染任何业务页面前先调用 render_gate()，
未通过服务端会话校验的访问者只能看到这里的表单，看不到账号、生产、发布等任何功能。
"""

from __future__ import annotations

import streamlit as st

from .. import auth, config, db

try:  # 云端同步层（本地运行时也导入，但 ENABLED 为假）
    from .. import cloudsync
except Exception:  # pragma: no cover
    cloudsync = None  # type: ignore[assignment]


# ---------------------------------------------------------------- 请求来源
def headers() -> dict[str, str]:
    try:
        raw = dict(st.context.headers)  # type: ignore[attr-defined]
    except Exception:
        return {}
    return {str(k).lower(): str(v) for k, v in raw.items()}


def client_ip() -> str:
    h = headers()
    for key in ("cf-connecting-ip", "x-real-ip", "x-forwarded-for"):
        if h.get(key):
            return h[key].split(",")[0].strip()
    return "127.0.0.1"


def is_public_request() -> bool:
    """经 Cloudflare 隧道等公网入口进来的请求，一定带这些头。"""
    h = headers()
    return any(k in h for k in ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip"))


# ---------------------------------------------------------------- 会话
def current_token() -> str:
    return str(st.session_state.get("_auth_token") or "")


def current_user() -> str:
    return str(st.session_state.get("_auth_user") or "")


def require_login():
    """页面/操作级校验：会话无效立刻拦下（服务端回库核对）。"""
    row = auth.verify_session(current_token())
    if row is None:
        st.session_state.clear()
        st.error("会话已失效或已过期，请重新登录。")
        st.stop()
    st.session_state["_auth_user"] = row["username"]
    return row


# ---------------------------------------------------------------- 页面
def _style() -> None:
    st.markdown(
        """
        <style>
        .auth-wrap {max-width: 460px; margin: 6vh auto 0 auto;}
        .auth-title {font-size: 26px; font-weight: 700; color: #B8860B; text-align:center;}
        .auth-sub {text-align:center; color:#6b6b6b; font-size:13px; margin-bottom:18px;}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _login_form() -> None:
    st.markdown('<div class="auth-wrap">', unsafe_allow_html=True)
    st.markdown('<div class="auth-title">墨西哥信仰内容工作室</div>', unsafe_allow_html=True)
    st.markdown('<div class="auth-sub">管理员登录 · 未登录无法访问任何数据与功能</div>', unsafe_allow_html=True)
    with st.form("login_form", clear_on_submit=False):
        username = st.text_input("管理员账号", value="admin", autocomplete="username")
        password = st.text_input("密码", type="password", autocomplete="current-password")
        submitted = st.form_submit_button("登录", type="primary", use_container_width=True)
    if submitted:
        ok, msg = auth.check_credentials(username, password, ip=client_ip())
        if ok:
            token = auth.start_session(username.strip(), ip=client_ip(), ua=headers().get("user-agent", ""))
            st.session_state["_auth_token"] = token
            st.session_state["_auth_user"] = username.strip()
            st.session_state["page"] = "主界面"
            st.rerun()
        else:
            st.error(msg)
    st.caption("连续 5 次输错会锁定 15 分钟；会话空闲 30 分钟后自动退出。")
    st.markdown("</div>", unsafe_allow_html=True)


def _setup_form() -> None:
    st.markdown('<div class="auth-wrap">', unsafe_allow_html=True)
    st.markdown('<div class="auth-title">首次运行 · 设置管理员密码</div>', unsafe_allow_html=True)
    st.markdown('<div class="auth-sub">密码只以 bcrypt 哈希保存，请自行牢记，系统无法找回</div>', unsafe_allow_html=True)
    with st.form("setup_form"):
        username = st.text_input("管理员账号", value="admin")
        p1 = st.text_input("新密码", type="password", help=f"至少 {auth.MIN_PASSWORD_LEN} 位，需含字母和数字")
        p2 = st.text_input("确认新密码", type="password")
        submitted = st.form_submit_button("创建管理员并登录", type="primary", use_container_width=True)
    if submitted:
        problem = auth.password_problem(p1)
        if problem:
            st.error(problem)
        elif p1 != p2:
            st.error("两次输入的密码不一致")
        else:
            try:
                auth.create_admin(username, p1, must_change=False, source="web-first-run")
            except ValueError as exc:
                st.error(str(exc))
                return
            ok, msg = auth.check_credentials(username, p1, ip=client_ip())
            if ok:
                st.session_state["_auth_token"] = auth.start_session(username.strip(), ip=client_ip())
                st.session_state["_auth_user"] = username.strip()
                st.session_state["page"] = "主界面"
                st.rerun()
            else:
                st.error(msg)
    st.markdown("</div>", unsafe_allow_html=True)


def _force_change_form(user: str) -> None:
    st.markdown('<div class="auth-wrap">', unsafe_allow_html=True)
    st.markdown('<div class="auth-title">请先修改临时密码</div>', unsafe_allow_html=True)
    st.markdown(
        '<div class="auth-sub">当前账号使用的是临时密码，改完才能进入系统</div>',
        unsafe_allow_html=True,
    )
    with st.form("force_change_form"):
        old = st.text_input("当前（临时）密码", type="password")
        p1 = st.text_input("新密码", type="password", help=f"至少 {auth.MIN_PASSWORD_LEN} 位，需含字母和数字")
        p2 = st.text_input("确认新密码", type="password")
        submitted = st.form_submit_button("保存并进入系统", type="primary", use_container_width=True)
    if submitted:
        if p1 != p2:
            st.error("两次输入的新密码不一致")
        else:
            ok, msg = auth.change_password(user, old, p1)
            if ok:
                st.success(msg)
                st.session_state.pop("_auth_token", None)
                st.session_state.clear()
                st.rerun()
            else:
                st.error(msg)
    st.markdown("</div>", unsafe_allow_html=True)


def render_gate() -> None:
    """所有页面之前调用；未认证直接停在这里。"""
    _style()
    token = current_token()
    row = auth.verify_session(token)
    if row is not None:
        if int(row["must_change"] or 0) == 1:
            _force_change_form(row["username"])
            st.stop()
        st.session_state["_auth_user"] = row["username"]
        return

    if token:
        st.session_state.pop("_auth_token", None)
        st.session_state.pop("_auth_user", None)

    if auth.setup_required():
        if is_public_request():
            st.error("系统尚未初始化管理员密码。为安全起见，首次设置只允许在运行本程序的电脑上（http://127.0.0.1:8501）完成。")
            _cloud_diag()
        else:
            _setup_form()
        st.stop()

    _login_form()
    st.stop()


def _cloud_diag() -> None:
    """云端只读诊断：不显示密钥本身，只显示连通性与返回码。"""
    if cloudsync is None or not getattr(cloudsync, "ENABLED", False):
        return
    with st.expander("云端数据自检（诊断信息）"):
        st.write(f"Worker 地址：{cloudsync.WORKER}")
        st.write(f"密钥长度：{len(cloudsync.KEY)}")
        st.write(f"最近一条同步日志：{getattr(cloudsync, 'LAST_ERROR', '') or '无'}")
        try:
            status, _headers, body = cloudsync._request("GET", "/health", timeout=20)
            st.write(f"探测 /health → {status} {body[:200]!r}")
        except Exception as exc:  # noqa: BLE001
            st.write(f"探测 /health 失败：{exc}")
