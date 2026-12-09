"""墨西哥静态网络中心（第二阶段）：配置、真实检测、后台监控、异常暂停 / 恢复、历史记录。"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from .. import netmon
from . import common
from . import login as _login

PROXY_TYPES = ["socks5", "http", "https"]


def _flash() -> None:
    item = st.session_state.pop("net_flash", None)
    if not item:
        return
    kind, msg = item
    {"ok": st.success, "warn": st.warning}.get(kind, st.error)(msg)


def _set_flash(kind: str, msg: str) -> None:
    st.session_state["net_flash"] = (kind, msg)


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    common.page_header(
        "墨西哥网络",
        "固定架构：10 个账号共用一条墨西哥静态 IP。软件只做真实检测、异常暂停与恢复，不轮换 IP、不切换国家、不伪造位置。",
    )
    common.back_button("back_network")
    _flash()

    info = netmon.status()
    netmon.ensure_due_check()
    info = netmon.status()

    state_text = "未配置" if not info["configured"] else ("已启用" if info["enabled"] else "已保存未启用")
    if info["last_ok"] == "0":
        state_text += " · 上次检测失败"
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("配置状态", state_text)
    c2.metric("出口 IP", info["last_ip"] or "—")
    c3.metric("国家", info["last_country"] or "—")
    c4.metric("延迟", f"{info['last_latency_ms']} ms" if info["last_latency_ms"] else "—")
    c5.metric("后台监控", "运行中" if info["monitor_running"] else "未运行")

    if info["last_check"]:
        extra = []
        if info["last_mode"]:
            extra.append(f"方式 {info['last_mode']}")
        extra.append(f"连续成功 {info['ok_streak']} 次")
        if info["offline_since"]:
            extra.append(f"异常自 {info['offline_since']}")
        if info["paused_by_network"]:
            extra.append("任务已因网络暂停")
        common.note(f"上次检测：{info['last_check']} · " + " · ".join(extra))

    tab_cfg, tab_check, tab_mon, tab_hist = st.tabs(["网络配置", "立即检测", "自动监控", "检测历史"])

    # ---------------------------------------------------------------- 配置
    with tab_cfg:
        st.markdown("#### 导入你自己的网络配置")
        common.note("只支持一条共享静态 IP；密码用 Windows DPAPI 加密，只在本机本用户可解。")
        st.write("")
        with st.form("network_form"):
            c1, c2, c3 = st.columns(3)
            proxy_type = c1.selectbox(
                "代理类型", PROXY_TYPES,
                index=PROXY_TYPES.index(info["proxy_type"]) if info["proxy_type"] in PROXY_TYPES else 0,
            )
            host = c2.text_input("主机地址", info["host"])
            port = c3.number_input("端口", min_value=0, max_value=65535, value=int(info["port"] or 0))
            c4, c5 = st.columns(2)
            username = c4.text_input("用户名（可选）", info["username"])
            password = c5.text_input(
                "密码（可选）" + ("，已保存，留空不修改" if info["has_password"] else ""),
                type="password",
            )
            expected = st.text_input("期望国家代码", info["expected_country"] or "MX")
            enabled = st.checkbox("启用这条网络（启用后所有任务都走它）", value=info["enabled"])
            notes = st.text_area("备注（例如：墨西哥城机房 / 静态住宅代理）", "", height=70)
            saved = st.form_submit_button("保存配置", type="primary")

        if saved:
            ok, msg = netmon.save_config(
                {
                    "proxy_type": proxy_type,
                    "host": host.strip(),
                    "port": int(port),
                    "username": username.strip(),
                    "enabled": enabled,
                    "expected_country": expected.strip().upper() or "MX",
                    "notes": notes.strip(),
                },
                password=password,
            )
            _set_flash("ok" if ok else "err", msg + ("（密码已加密保存）" if ok and password else ""))
            st.rerun()

    # ---------------------------------------------------------------- 检测
    with tab_check:
        st.markdown("#### 真实检测（不伪造结果）")
        common.note("用免费接口 ip-api.com 查真实出口 IP、国家、ISP 与延迟。代理没填好就会直接报错，不会假装成功。")
        st.write("")
        b1, b2 = st.columns(2)
        if b1.button("检测本机直连出口", use_container_width=True):
            result = netmon.run_check(use_proxy=False)
            if result.get("ok"):
                _set_flash("ok", f"直连出口：{result['ip']} · {result['country']}（{result['country_code']}）· {result['latency_ms']} ms")
            else:
                _set_flash("err", f"直连检测失败：{result.get('error')}")
            st.rerun()
        if b2.button("通过已配置代理检测", use_container_width=True, disabled=not info["configured"]):
            result = netmon.run_check(use_proxy=True)
            if result.get("ok"):
                flag = "" if result.get("country_ok") else f"（与期望 {info['expected_country']} 不一致）"
                _set_flash("ok", f"代理出口：{result['ip']} · {result['country']} · {result['latency_ms']} ms{flag}")
            else:
                _set_flash("err", f"代理检测失败：{result.get('error')}（已按规则暂停今日任务）")
            st.rerun()

        if info["paused_by_network"]:
            st.warning("当前有任务处于「网络异常暂停」。网络连续 2 次检测通过后会自动放回队列。")

    # ---------------------------------------------------------------- 监控
    with tab_mon:
        st.markdown("#### 自动监控")
        common.note(
            f"后台进程每 {info['interval'] // 60} 分钟检测一次：成功就记一条历史；"
            "失败就暂停今日排队任务；恢复要连续 2 次成功才解封。"
        )
        st.write("")
        auto_on = netmon.auto_enabled()
        c1, c2 = st.columns(2)
        if c1.button("启动后台监控", use_container_width=True, type="primary", disabled=info["monitor_running"]):
            ok, msg = netmon.start_monitor()
            _set_flash("ok" if ok else "err", msg)
            st.rerun()
        if c2.button("停止后台监控", use_container_width=True, disabled=not info["monitor_running"]):
            ok, msg = netmon.stop_monitor()
            _set_flash("ok" if ok else "err", msg)
            st.rerun()

        new_auto = st.toggle("打开页面时也顺手做一次到期检测（不需要后台进程）", value=auto_on)
        if new_auto != auto_on:
            netmon.toggle_auto(new_auto)
            st.rerun()

        st.divider()
        if st.button("只检测一次（现在）", use_container_width=False):
            result = netmon.run_check()
            _set_flash("ok" if result.get("ok") else "err",
                       f"检测完成：{result.get('ip') or '—'} · {result.get('country') or '—'}")
            st.rerun()

        with st.expander("边界与规则", expanded=False):
            st.markdown(
                """
- 只支持**一条共享静态 IP**：10 个账号同一条出口，不轮换、不切国家、不伪造 GPS/时区。
- 网络异常时：今日「排队 / 进行中」的任务转为「已暂停」，错误信息写「网络异常：…」，系统状态变「网络异常暂停」。
- 网络恢复时：必须连续 2 次检测通过，才把因网络暂停的任务放回「排队」，避免抖动导致误恢复。
- 检测记录会落库（`network_logs`），可在「检测历史」页看趋势。
- 账号注册／登录仍需人工过验证码，软件不绕过任何平台验证。
                """
            )

    # ---------------------------------------------------------------- 历史
    with tab_hist:
        st.markdown("#### 检测历史")
        rows = netmon.history(50)
        if not rows:
            st.info("还没有检测记录。到「立即检测」点一次，或启动后台监控。")
        else:
            df = pd.DataFrame(
                [
                    {
                        "时间": r["checked_at"],
                        "方式": r["mode"],
                        "结果": "通过" if r["online"] else "失败",
                        "IP": r["ip"] or "—",
                        "国家": f"{r['country'] or '—'}({r['country_code'] or '—'})",
                        "延迟ms": r["latency_ms"] or 0,
                        "说明": (r["note"] or "")[:60],
                    }
                    for r in rows
                ]
            )
            st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 780))
            ok_count = sum(1 for r in rows if r["online"])
            st.caption(f"最近 {len(rows)} 次：通过 {ok_count} 次，失败 {len(rows) - ok_count} 次。")
