"""
Subtitle Pipeline UI

Adds local subtitle transcription and burn-in for existing videos.
"""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any

import streamlit as st
from loguru import logger

from pixelle_video.services.subtitle_service import SubtitleService
from web.i18n import get_language
from web.pipelines.base import PipelineUI, register_pipeline_ui


def _t(zh: str, en: str) -> str:
    return zh if get_language() == "zh_CN" else en


class SubtitlePipelineUI(PipelineUI):
    name = "subtitle_burnin"
    icon = "📝"

    @property
    def display_name(self):
        return _t("自动字幕", "Auto Subtitles")

    @property
    def description(self):
        return _t(
            "上传你已有的视频，本地识别语音并自动烧录字幕。",
            "Upload an existing video, transcribe it locally, and burn subtitles into the video.",
        )

    def render(self, pixelle_video: Any):
        del pixelle_video

        left_col, right_col = st.columns([1, 1])

        with left_col:
            params = self._render_inputs()

        with right_col:
            self._render_output(params)

    def _render_inputs(self) -> dict:
        with st.container(border=True):
            st.markdown(f"**{_t('上传视频', 'Upload Video')}**")
            uploaded_file = st.file_uploader(
                _t("选择一个本地视频文件", "Choose a local video file"),
                type=["mp4", "mov", "avi", "mkv", "webm"],
                key="subtitle_video_file",
                help=_t("支持常见视频格式，建议先用较短视频测试。", "Common video formats are supported; start with a short video for testing."),
            )

            if uploaded_file:
                st.video(uploaded_file)

        with st.container(border=True):
            st.markdown(f"**{_t('字幕设置', 'Subtitle Settings')}**")

            model_size = st.selectbox(
                _t("识别模型", "Recognition Model"),
                options=["tiny", "base", "small", "medium", "large-v3"],
                index=2,
                help=_t("模型越大通常越准，但越慢。先用 small 比较稳。", "Larger models are usually more accurate but slower. Start with small."),
                key="subtitle_model_size",
            )

            language = st.selectbox(
                _t("视频语言", "Video Language"),
                options=[
                    ("auto", _t("自动检测", "Auto Detect")),
                    ("zh", _t("中文", "Chinese")),
                    ("en", _t("英文", "English")),
                    ("ja", _t("日语", "Japanese")),
                    ("ko", _t("韩语", "Korean")),
                ],
                format_func=lambda x: x[1],
                key="subtitle_language",
            )[0]

            font_size = st.slider(
                _t("字幕字号", "Font Size"),
                min_value=14,
                max_value=36,
                value=20,
                step=1,
                key="subtitle_font_size",
            )

            bottom_margin = st.slider(
                _t("字幕底边距", "Bottom Margin"),
                min_value=10,
                max_value=80,
                value=28,
                step=2,
                key="subtitle_bottom_margin",
            )

            max_chars = st.slider(
                _t("单行最大字数", "Max Characters Per Line"),
                min_value=8,
                max_value=30,
                value=18,
                step=1,
                key="subtitle_max_chars",
                help=_t("中文按字数换行，英文按单词长度近似换行。", "Chinese wraps by character count; English wraps approximately by word length."),
            )

        return {
            "uploaded_file": uploaded_file,
            "model_size": model_size,
            "language": None if language == "auto" else language,
            "font_size": font_size,
            "bottom_margin": bottom_margin,
            "max_chars": max_chars,
        }

    def _render_output(self, params: dict):
        with st.container(border=True):
            st.markdown(f"**{_t('处理结果', 'Processing Result')}**")

            if st.button(
                _t("开始自动加字幕", "Start Auto Subtitling"),
                type="primary",
                use_container_width=True,
                key="subtitle_generate_btn",
            ):
                uploaded_file = params["uploaded_file"]
                if not uploaded_file:
                    st.error(_t("请先上传一个视频文件。", "Please upload a video file first."))
                    st.stop()

                temp_dir = Path("temp") / "subtitle_uploads"
                temp_dir.mkdir(parents=True, exist_ok=True)
                temp_input_path = temp_dir / f"{uuid.uuid4().hex}_{uploaded_file.name}"

                with open(temp_input_path, "wb") as f:
                    f.write(uploaded_file.getbuffer())

                subtitle_service = SubtitleService()
                progress = st.progress(0)
                status = st.empty()

                try:
                    start_time = time.time()

                    def update(message: str):
                        current_value = st.session_state.get("subtitle_progress_value", 0)
                        next_value = min(current_value + 20, 95)
                        st.session_state["subtitle_progress_value"] = next_value
                        status.text(message)
                        progress.progress(next_value)

                    st.session_state["subtitle_progress_value"] = 5
                    progress.progress(5)
                    status.text(_t("准备开始...", "Preparing..."))

                    result = subtitle_service.generate_subtitled_video(
                        input_video_path=str(temp_input_path),
                        model_size=params["model_size"],
                        language=params["language"],
                        font_size=params["font_size"],
                        bottom_margin=params["bottom_margin"],
                        max_words_per_line=params["max_chars"],
                        progress_callback=update,
                    )

                    elapsed = time.time() - start_time
                    progress.progress(100)
                    status.text(_t("处理完成", "Done"))
                    st.success(
                        _t(
                            f"字幕已生成完成，用时 {elapsed:.1f} 秒，识别到 {result.segment_count} 段。",
                            f"Subtitles completed in {elapsed:.1f}s with {result.segment_count} segments detected.",
                        )
                    )
                    st.caption(
                        _t(
                            f"识别语言：{result.language} | 输出目录：{result.task_dir}",
                            f"Detected language: {result.language} | Output dir: {result.task_dir}",
                        )
                    )

                    st.video(result.output_video_path)

                    with open(result.output_video_path, "rb") as video_file:
                        st.download_button(
                            label=_t("下载带字幕视频", "Download Subtitled Video"),
                            data=video_file.read(),
                            file_name=Path(result.output_video_path).name,
                            mime="video/mp4",
                            use_container_width=True,
                            key="subtitle_download_video",
                        )

                    with open(result.subtitle_path, "rb") as subtitle_file:
                        st.download_button(
                            label=_t("下载 SRT 字幕", "Download SRT"),
                            data=subtitle_file.read(),
                            file_name=Path(result.subtitle_path).name,
                            mime="application/x-subrip",
                            use_container_width=True,
                            key="subtitle_download_srt",
                        )

                except Exception as e:
                    status.text("")
                    progress.empty()
                    logger.exception(e)
                    st.error(_t(f"自动字幕失败：{e}", f"Auto subtitle failed: {e}"))


register_pipeline_ui(SubtitlePipelineUI)
