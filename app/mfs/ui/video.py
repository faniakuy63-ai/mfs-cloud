"""AI 视频制作（第三～五阶段）：选题脚本、免费本地图片/配音/剪辑、质量审核。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from .. import config, content, db, media, pipeline, services
from .. import cloudsync
from . import common
from . import login as _login


@st.cache_data(show_spinner=False, ttl=900, max_entries=4)
def _cloud_video_bytes(path_str: str) -> bytes | None:
    """由服务端从 Cloudflare 取成片字节，浏览器只跟 streamlit.app 通信。"""
    try:
        return cloudsync.fetch_asset(path_str)
    except Exception:  # noqa: BLE001
        return None


def _play_cloud_video(path: Path) -> None:
    with st.spinner("正在从云端取成片…"):
        data = _cloud_video_bytes(str(path))
    if data:
        st.video(data)
        st.caption(f"云端成片 · {len(data) / 1024 / 1024:.1f}MB · 播放器右下角可下载")
    else:
        st.video(cloudsync.display_url(path))
        st.caption("已回退到直连地址；若播放器一直空白，说明当前网络访问不了 Cloudflare 域名。")


def _flash() -> None:
    item = st.session_state.pop("video_flash", None)
    if item:
        st.success(item) if item[0] == "ok" else st.error(item[1])


def _set_flash(kind: str, msg: str) -> None:
    st.session_state["video_flash"] = (kind, msg)


def _hardware_note(ram: float) -> str:
    if ram >= 15:
        return "内存充足：可以跑 Piper 配音 + Whisper 字幕 + FFmpeg 剪辑；本地图片模型（SD1.5/SDXL）可尝试低步数出图。"
    if ram >= 7.5:
        return "8GB 内存：推荐「Piper 配音 + Pillow 图文卡 + FFmpeg 剪辑」这条全部可跑的路线；不建议在本机加载视频生成大模型。"
    return "内存偏小：只用 Pillow 图文卡 + FFmpeg 剪辑，配音请用系统外设备或减少并发。"


def render() -> None:
    _login.require_login()  # 服务端会话校验：未登录不得进入本页
    common.page_header(
        "AI 视频制作",
        "全部用免费本地方案：脚本本地生成 → 图文卡（Pillow）→ 西语配音（Piper）→ 剪辑（FFmpeg）→ 质检。没有 GPU 也能出片。",
    )
    common.back_button("back_video")
    _flash()

    tools = media.tools_status()
    health = services.system_health()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("FFmpeg", "就绪" if tools["ffmpeg"]["ok"] else "缺失")
    c2.metric("Piper 西语配音", "就绪" if tools["piper"]["ok"] else "缺音色")
    c3.metric("Whisper 字幕", "已装" if tools["whisper"]["ok"] else "未装（不影响出片）")
    c4.metric("本地图片模型", "已装" if tools["sd"]["ok"] else "未装")

    common.note(_hardware_note(health["ram_gb"]))
    if not tools["piper"]["ok"]:
        st.warning(f"配音不可用：{tools['piper']['note']}。运行 `python tools\\download_voice.py` 可下载免费 es_MX 音色（约 63MB）。")

    tab_prod, tab_plan, tab_env = st.tabs(["生产车间", "今日 30 条内容", "环境与工具"])

    with tab_prod:
        _production()
    with tab_plan:
        _plan_table()
    with tab_env:
        _environment(health, tools)


def _production() -> None:
    rows = pipeline.task_overview()
    if not rows:
        st.info("今天还没有任务。回主界面点「启动系统」，会生成 10 个账号 × 3 条 = 30 条。")
        return

    labels = {
        f"{r['code']} · 第{r['seq']}条 · {r['slot_time'] or '--:--'} · {r['status']}": r
        for r in rows
    }
    picked_label = st.selectbox("选择要生产的任务", list(labels), index=0)
    task = labels[picked_label]

    c1, c2, c3 = st.columns(3)
    c1.metric("当前环节", task["stage"])
    c2.metric("状态", task["status"])
    c3.metric("重试次数", task["retries"] or 0)
    if task["error"]:
        st.error(f"上次失败原因：{task['error']}")

    script = content.load_script(int(task["id"]))
    b1, b2 = st.columns(2)
    if b1.button("① 只生成脚本（选题 + 西语旁白 + 中文翻译）", use_container_width=True):
        ok, msg, _ = content.ensure_task_content(int(task["id"]), force=True)
        _set_flash("ok" if ok else "err", msg)
        st.rerun()
    if b2.button("② 一键生产这条（脚本→图→配音→剪辑→质检）", type="primary", use_container_width=True):
        _run_one(int(task["id"]))
        st.rerun()

    if not script:
        st.info("这条还没有脚本，先点上面的「只生成脚本」。")
        return

    verse = script.get("verse") or {}
    st.divider()
    st.markdown(f"#### {script.get('title_es', '')}")
    st.caption(script.get("title_zh", ""))
    if verse:
        st.markdown(f"**经文**：{verse.get('text_es', '')}  \n*{verse.get('ref_es', '')} · {verse.get('text_zh', '')} · {verse.get('ref_zh', '')}*")

    col1, col2 = st.columns(2)
    with col1:
        st.markdown("**西语钩子（前 3 秒）**")
        st.write(script.get("hook_es", ""))
        st.markdown("**西语旁白（完整口播稿）**")
        st.write(script.get("narration_es", ""))
        st.markdown("**结尾互动**")
        st.write(script.get("cta_es", ""))
        st.markdown("**标签**")
        st.write(script.get("hashtags", ""))
    with col2:
        st.markdown("**中文翻译（审核用）**")
        st.write(script.get("translation_zh", ""))
        st.markdown("**分镜**")
        for scene in script.get("scenes", []):
            st.write(f"{scene.get('n')}. {scene.get('seconds')}s · {scene.get('scene')} · {scene.get('shot')}")
        st.markdown("**AI 图片提示词**")
        st.code(script.get("image_prompt", ""), language="text")
        st.markdown("**AI 视频提示词**")
        st.code(script.get("video_prompt", ""), language="text")

    video = db.query_one(
        "SELECT * FROM videos WHERE task_id = ? ORDER BY id DESC LIMIT 1", (int(task["id"]),)
    )
    if video:
        st.divider()
        st.markdown("#### 成品与质检")
        st.write(f"文件：`{video['file_path']}`")
        st.write(f"规格：{video['width']}×{video['height']} · {video['duration']}s · {round((video['size_bytes'] or 0)/1024/1024, 1)}MB")
        if (video["status"] or "") == "待审核":
            st.success(f"质检通过：{video['qc_notes']}")
        else:
            st.error(f"质检未过：{video['qc_notes']}")
        p1, p2 = st.columns(2)
        if p1.button("播放/下载这条成品", use_container_width=True):
            path = Path(video["file_path"])
            if cloudsync.ENABLED:
                _play_cloud_video(path)
            elif path.exists():
                st.video(str(path))
            else:
                st.error("文件不见了（可能被移动过）")
        if p2.button("打开成品所在目录", use_container_width=True):
            ok, msg = services.open_folder(Path(video["file_path"]).parent)
            _set_flash("ok" if ok else "err", msg)
            st.rerun()


def _run_one(task_id: int) -> None:
    with st.status("正在生产这条视频…", expanded=True) as status:
        box = st.empty()

        def progress(msg: str) -> None:
            box.write(f"· {msg}")

        if cloudsync.ENABLED:
            from .. import cloudprep

            ok_i, msg_i = cloudprep.ensure_images()
            box.write(f"· 云端素材：{msg_i}")
            if not ok_i:
                status.update(label=f"素材没准备好：{msg_i}", state="error")
                st.session_state["video_flash"] = ("err", msg_i)
                return
            ok_v, msg_v = cloudprep.ensure_voice()
            box.write(f"· 云端音色：{msg_v}")
            if not ok_v:
                status.update(label=f"配音没准备好：{msg_v}", state="error")
                st.session_state["video_flash"] = ("err", msg_v)
                return

        ok, msg, info = pipeline.produce_task(task_id, progress=progress)
        if ok:
            if cloudsync.ENABLED:
                from .. import cloudprep

                if info.get("video"):
                    ok_u, msg_u = cloudprep.upload_video(info["video"])
                    box.write(f"· 成品回传：{msg_u}")
                    if not ok_u:
                        msg = f"{msg}｜注意：{msg_u}"
            status.update(label=f"完成：{info.get('video')}", state="complete")
            st.session_state["video_flash"] = ("ok", f"{msg}｜质检：{info.get('qc')}")
        else:
            status.update(label="失败了（原因写进任务和日志）", state="error")
            st.session_state["video_flash"] = ("err", msg)


def _plan_table() -> None:
    rows = pipeline.task_overview()
    if not rows:
        st.info("今天还没有任务。")
        return
    has_script = sum(1 for r in rows if r["video_id"])  # 有成品
    st.markdown(f"#### 今日 {len(rows)} 条：已出片 {has_script} 条")
    df = pd.DataFrame(
        [
            {
                "账号": r["code"],
                "名称": r["name_zh"] or "",
                "序号": r["seq"],
                "计划时间": r["slot_time"] or "",
                "环节": r["stage"],
                "状态": r["status"],
                "成品": "有" if r["video_id"] else "—",
                "质检/错误": (r["qc_notes"] or r["error"] or "")[:60],
            }
            for r in rows
        ]
    )
    st.dataframe(df, hide_index=True, use_container_width=True, height=min(35 * len(df) + 45, 900))
    b1, b2 = st.columns(2)
    if b1.button("批量补脚本（30 条一起）", use_container_width=True):
        ok, msg = content.ensure_day()
        _set_flash("ok" if ok else "err", msg)
        st.rerun()
    if b2.button("打开今日成品根目录", use_container_width=True):
        ok, msg = services.open_folder(config.output_root())
        _set_flash("ok" if ok else "err", msg)
        st.rerun()


def _environment(health: dict, tools: dict) -> None:
    st.markdown("#### 这台电脑的真实结论")
    st.markdown(
        f"""
- 内存 **{health['ram_gb']} GB** · CPU **{health['cpu_cores']} 核** · 磁盘剩余 **{health['disk_free_gb']} GB**
- {_hardware_note(health['ram_gb'])}
- 图片：默认用 **Pillow 图文卡**（渐变光晕 + 经文排版，1080×1920，本机 1~2 秒出图）。你把自己的实拍图放进 `08_图片素材\\账号编号\\`，会自动优先使用并做压暗处理。
- 视频生成模型（AnimateDiff / SVD）：本机没有可用显存，**不假装能跑**；需要的话只能导出提示词到免费云端额度手动生成。
- 配音：Piper `es_MX-ald-medium`（墨西哥西语，22.05kHz），CPU 推理，30 秒稿子约 5~10 秒合成完。
- 字幕：默认按脚本分段生成精准 SRT（文字 100% 与口播一致）；装了 Whisper 也只是额外校验，不依赖它。
        """
    )
    st.divider()
    if cloudsync.ENABLED:
        from .. import cloudprep

        st.divider()
        st.markdown("#### 云端生产准备（容器里缺的东西）")
        info = cloudprep.status()
        c1, c2, c3 = st.columns(3)
        c1.metric("西语音色", f"{info['voice_mb']}MB" if info["voice"] else "未准备")
        c2.metric("图片素材", f"{info['images']} 个" if info["images"] else "未拉取")
        c3.metric("FFmpeg", "就绪" if info["ffmpeg"] else "缺失")
        b1, b2 = st.columns(2)
        if b1.button("① 准备西语音色（约 63MB）", use_container_width=True):
            with st.spinner("正在下载音色，约 63MB…"):
                ok, msg = cloudprep.ensure_voice()
            _set_flash("ok" if ok else "err", msg)
            st.rerun()
        if b2.button("② 拉取图片素材", use_container_width=True):
            with st.spinner("正在从云端拉素材…"):
                ok, msg = cloudprep.ensure_images()
            _set_flash("ok" if ok else "err", msg)
            st.rerun()
        st.caption("容器重启后这两项要重新准备；不点也可以，「一键生产」会自动补齐。")

    st.markdown("#### 工具检测明细")
    rows = [
        {"工具": "FFmpeg（剪辑/合成）", "状态": "就绪" if tools["ffmpeg"]["ok"] else "缺失",
         "路径/版本": tools["ffmpeg"]["path"] or "—"},
        {"工具": "Piper（本地配音）", "状态": "就绪" if tools["piper"]["ok"] else "缺音色",
         "路径/版本": tools["piper"]["note"]},
        {"工具": "Whisper（本地字幕）", "状态": "已装" if tools["whisper"]["ok"] else "未装",
         "路径/版本": tools["whisper"]["note"]},
        {"工具": "本地图片模型", "状态": "已装" if tools["sd"]["ok"] else "未装",
         "路径/版本": tools["sd"]["note"]},
        {"工具": "字体（字幕/卡片）", "状态": "就绪" if tools["font"]["ok"] else "缺失",
         "路径/版本": tools["font"]["path"] or "—"},
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    st.divider()
    b1, b2 = st.columns(2)
    if b1.button("重新检测工具（清缓存）", use_container_width=True):
        services.system_health(refresh=True)
        media.tools_status()
        st.rerun()
    if b2.button("打开配音音频目录", use_container_width=True):
        ok, msg = services.open_folder(config.dir_of("voice"))
        _set_flash("ok" if ok else "err", msg)
        st.rerun()

    with st.expander("免费方案的许可与来源", expanded=False):
        st.markdown(
            """
- **FFmpeg**：LGPL/GPL 开源，本项目用 `imageio-ffmpeg` 提供的静态构建，无需另装。
- **Piper**：MIT 许可，音色 `es_MX-ald-medium` 来自 rhasspy/piper-voices（免费开放）。
- **Pillow**：HPND 许可，负责图文卡合成。
- **Whisper**：MIT 许可（可选安装，不装也能出字幕）。
- **Stable Diffusion / AnimateDiff**：CreativeML / 各自许可，需自己下载模型；本机显存不足时不启用，也不偷偷调用收费接口。
        """
    )

