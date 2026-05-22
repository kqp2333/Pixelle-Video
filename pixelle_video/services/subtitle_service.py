"""
Local subtitle generation and burn-in service.

Uses faster-whisper for speech-to-text and ffmpeg for subtitle burn-in.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from loguru import logger

from pixelle_video.utils.os_util import create_task_output_dir

ProgressCallback = Optional[Callable[[str], None]]

_MODEL_CACHE: dict[tuple[str, str, str], object] = {}


@dataclass
class SubtitleResult:
    task_id: str
    task_dir: str
    input_video_path: str
    subtitle_path: str
    output_video_path: str
    language: str
    segment_count: int


class SubtitleService:
    """Generate subtitles from an existing video and burn them into the video."""

    def __init__(self):
        self.ffmpeg_path = self._find_binary("ffmpeg")

    def generate_subtitled_video(
        self,
        input_video_path: str,
        model_size: str = "small",
        language: Optional[str] = None,
        font_size: int = 18,
        bottom_margin: int = 28,
        max_words_per_line: int = 18,
        progress_callback: ProgressCallback = None,
    ) -> SubtitleResult:
        """Transcribe a local video, write an SRT file, and burn subtitles into a new MP4."""
        input_path = Path(input_video_path).resolve()
        if not input_path.exists():
            raise FileNotFoundError(f"Input video not found: {input_path}")

        task_dir, task_id = create_task_output_dir()
        task_path = Path(task_dir)
        source_copy = task_path / f"source{input_path.suffix.lower() or '.mp4'}"
        subtitle_path = task_path / "subtitles.srt"
        output_video_path = task_path / "subtitled.mp4"

        if progress_callback:
            progress_callback("正在准备文件...")
        shutil.copy2(input_path, source_copy)

        if progress_callback:
            progress_callback("正在加载语音识别模型...")
        model = self._get_model(model_size=model_size)

        if progress_callback:
            progress_callback("正在识别视频语音，这一步可能要几分钟...")
        segments, detected_language = self._transcribe(
            model=model,
            audio_path=str(source_copy),
            language=language,
        )
        if not segments:
            raise RuntimeError("没有识别到任何语音内容，请确认视频里有清晰人声。")

        if progress_callback:
            progress_callback("正在生成字幕文件...")
        subtitle_path.write_text(
            self._segments_to_srt(segments, max_words_per_line=max_words_per_line),
            encoding="utf-8",
        )

        if progress_callback:
            progress_callback("正在烧录字幕到视频...")
        self._burn_subtitles(
            input_video_path=str(source_copy),
            subtitle_path=str(subtitle_path),
            output_video_path=str(output_video_path),
            font_size=font_size,
            bottom_margin=bottom_margin,
        )

        if progress_callback:
            progress_callback("字幕视频生成完成。")

        return SubtitleResult(
            task_id=task_id,
            task_dir=str(task_path),
            input_video_path=str(source_copy),
            subtitle_path=str(subtitle_path),
            output_video_path=str(output_video_path),
            language=detected_language or (language or "unknown"),
            segment_count=len(segments),
        )

    def _get_model(self, model_size: str):
        from faster_whisper import WhisperModel

        cache_key = (model_size, "cpu", "int8")
        if cache_key not in _MODEL_CACHE:
            logger.info(f"Loading faster-whisper model: {model_size}")
            _MODEL_CACHE[cache_key] = WhisperModel(model_size, device="cpu", compute_type="int8")
        return _MODEL_CACHE[cache_key]

    def _transcribe(self, model, audio_path: str, language: Optional[str]):
        segments, info = model.transcribe(
            audio_path,
            language=language or None,
            vad_filter=True,
            beam_size=5,
            word_timestamps=False,
        )
        segment_list = list(segments)
        logger.info(
            f"Transcription complete: {len(segment_list)} segments, language={getattr(info, 'language', 'unknown')}"
        )
        return segment_list, getattr(info, "language", "")

    def _burn_subtitles(
        self,
        input_video_path: str,
        subtitle_path: str,
        output_video_path: str,
        font_size: int,
        bottom_margin: int,
    ):
        escaped_subtitle_path = self._escape_subtitle_path(subtitle_path)
        style = (
            "FontName=Microsoft YaHei,"
            f"FontSize={font_size},"
            "PrimaryColour=&H00FFFFFF,"
            "OutlineColour=&H00000000,"
            "BorderStyle=1,"
            "Outline=2,"
            "Shadow=0,"
            "Alignment=2,"
            f"MarginV={bottom_margin}"
        )
        subtitle_filter = f"subtitles='{escaped_subtitle_path}':force_style='{style}'"
        cmd = [
            self.ffmpeg_path,
            "-y",
            "-i",
            input_video_path,
            "-vf",
            subtitle_filter,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "18",
            "-c:a",
            "copy",
            output_video_path,
        ]
        logger.info(f"Burning subtitles into video: {output_video_path}")
        self._run_command(cmd, "字幕烧录失败")

    def _find_binary(self, binary_name: str) -> str:
        binary_path = shutil.which(binary_name)
        if binary_path:
            return binary_path

        if binary_name == "ffmpeg":
            fallback = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe"
            if fallback.exists():
                return str(fallback)

        raise FileNotFoundError(f"Required binary not found: {binary_name}")

    def _run_command(self, cmd: list[str], error_prefix: str):
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or "").strip()
            raise RuntimeError(f"{error_prefix}: {stderr or e}") from e

    def _escape_subtitle_path(self, subtitle_path: str) -> str:
        normalized = Path(subtitle_path).resolve().as_posix()
        normalized = normalized.replace("\\", "/")
        normalized = normalized.replace(":", r"\:")
        normalized = normalized.replace("'", r"\'")
        normalized = normalized.replace("[", r"\[")
        normalized = normalized.replace("]", r"\]")
        normalized = normalized.replace(",", r"\,")
        return normalized

    def _segments_to_srt(self, segments, max_words_per_line: int) -> str:
        blocks = []
        for index, segment in enumerate(segments, start=1):
            text = self._wrap_text(segment.text.strip(), max_words_per_line=max_words_per_line)
            if not text:
                continue
            start = self._format_timestamp(segment.start)
            end = self._format_timestamp(segment.end)
            blocks.append(f"{index}\n{start} --> {end}\n{text}\n")
        return "\n".join(blocks)

    def _wrap_text(self, text: str, max_words_per_line: int) -> str:
        if not text:
            return ""

        if " " not in text:
            chunk_size = max(8, min(max_words_per_line, 18))
            return "\n".join(
                text[i:i + chunk_size] for i in range(0, len(text), chunk_size)
            )

        words = text.split()
        lines = []
        current_line: list[str] = []
        current_len = 0

        for word in words:
            next_len = current_len + len(word) + (1 if current_line else 0)
            if current_line and next_len > max_words_per_line:
                lines.append(" ".join(current_line))
                current_line = [word]
                current_len = len(word)
            else:
                current_line.append(word)
                current_len = next_len

        if current_line:
            lines.append(" ".join(current_line))
        return "\n".join(lines)

    def _format_timestamp(self, seconds: float) -> str:
        total_ms = int(seconds * 1000)
        hours = total_ms // 3_600_000
        minutes = (total_ms % 3_600_000) // 60_000
        secs = (total_ms % 60_000) // 1000
        millis = total_ms % 1000
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"
