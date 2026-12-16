from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parent.parent
SHOTCUT_DIR = PROJECT_ROOT / "tools" / "shotcut"
FFMPEG_CANDIDATES = (
    PROJECT_ROOT / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe",
    SHOTCUT_DIR / "ffmpeg.exe",
)
FFPROBE_CANDIDATES = (
    PROJECT_ROOT / "tools" / "ffmpeg" / "bin" / "ffprobe.exe",
    SHOTCUT_DIR / "ffprobe.exe",
)
SHOTCUT_CANDIDATES = (SHOTCUT_DIR / "shotcut.exe",)
MELT_CANDIDATES = (SHOTCUT_DIR / "melt.exe",)
BLENDER_CANDIDATES: tuple[Path, ...] = ()
KDENLIVE_CANDIDATES: tuple[Path, ...] = ()
AUDACITY_CANDIDATES: tuple[Path, ...] = ()
UPSCAYL_CANDIDATES: tuple[Path, ...] = ()
VENV_SCRIPTS_DIR = PROJECT_ROOT / ".venv" / "Scripts"
AUTO_EDITOR_CANDIDATES = (
    VENV_SCRIPTS_DIR / "auto-editor.exe",
    VENV_SCRIPTS_DIR / "auto-editor.cmd",
    VENV_SCRIPTS_DIR / "auto-editor",
)
LOSSLESSCUT_CANDIDATES: tuple[Path, ...] = ()


class WorkflowError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _candidate_from_env(env_name: str) -> Path | None:
    value = str(os.environ.get(env_name) or "").strip().strip('"')
    if not value:
        return None
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.exists() else None


def _find_executable(
    env_name: str,
    candidates: tuple[Path, ...],
    which_names: tuple[str, ...],
) -> Path | None:
    from_env = _candidate_from_env(env_name)
    if from_env is not None:
        return from_env.resolve()
    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    for name in which_names:
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    return None


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def discover_tools() -> dict[str, dict[str, Any]]:
    ffmpeg = _find_executable("AI_COLLAB_FFMPEG", FFMPEG_CANDIDATES, ("ffmpeg",))
    ffprobe = _find_executable("AI_COLLAB_FFPROBE", FFPROBE_CANDIDATES, ("ffprobe",))
    shotcut = _find_executable("AI_COLLAB_SHOTCUT", SHOTCUT_CANDIDATES, ("shotcut",))
    melt = _find_executable("AI_COLLAB_MELT", MELT_CANDIDATES, ("melt",))
    kdenlive = _find_executable("AI_COLLAB_KDENLIVE", KDENLIVE_CANDIDATES, ("kdenlive",))
    audacity = _find_executable("AI_COLLAB_AUDACITY", AUDACITY_CANDIDATES, ("Audacity4", "audacity"))
    blender = _find_executable("AI_COLLAB_BLENDER", BLENDER_CANDIDATES, ("blender",))
    upscayl = _find_executable("UPSCAYL_EXE", UPSCAYL_CANDIDATES, ("upscayl-bin", "realesrgan-ncnn-vulkan"))
    auto_editor = _find_executable("AI_COLLAB_AUTO_EDITOR", AUTO_EDITOR_CANDIDATES, ("auto-editor",))
    losslesscut = _find_executable("AI_COLLAB_LOSSLESSCUT", LOSSLESSCUT_CANDIDATES, ("LosslessCut", "losslesscut"))
    rembg_cli = shutil.which("rembg") or (
        str(VENV_SCRIPTS_DIR / "rembg.exe") if (VENV_SCRIPTS_DIR / "rembg.exe").exists() else None
    )
    faster_whisper = _module_available("faster_whisper")
    rembg = _module_available("rembg") or bool(rembg_cli)
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    return {
        "ffmpeg": {"available": bool(ffmpeg), "path": str(ffmpeg) if ffmpeg else ""},
        "ffprobe": {"available": bool(ffprobe), "path": str(ffprobe) if ffprobe else ""},
        "shotcut": {"available": bool(shotcut), "path": str(shotcut) if shotcut else ""},
        "melt": {"available": bool(melt), "path": str(melt) if melt else ""},
        "kdenlive": {"available": bool(kdenlive), "path": str(kdenlive) if kdenlive else ""},
        "audacity": {"available": bool(audacity), "path": str(audacity) if audacity else ""},
        "blender": {"available": bool(blender), "path": str(blender) if blender else ""},
        "faster_whisper": {"available": faster_whisper, "path": "python module" if faster_whisper else ""},
        "rembg": {"available": rembg, "path": str(rembg_cli or ("python module" if rembg else ""))},
        "auto_editor": {"available": bool(auto_editor), "path": str(auto_editor) if auto_editor else ""},
        "losslesscut": {"available": bool(losslesscut), "path": str(losslesscut) if losslesscut else ""},
        "upscayl": {"available": bool(upscayl), "path": str(upscayl) if upscayl else ""},
        "system_speech": {"available": bool(powershell) and os.name == "nt", "path": powershell or ""},
    }


def _require_tool(tools: dict[str, dict[str, Any]], key: str, label: str) -> Path:
    item = tools.get(key) or {}
    if not item.get("available") or not item.get("path"):
        raise WorkflowError("dependency_missing", f"未找到 {label}，请先安装或在环境变量中指定路径")
    return Path(str(item["path"]))


def _resolve_input(input_path: str | Path | None, *, required: bool = True) -> Path | None:
    raw = str(input_path or "").strip().strip('"')
    if not raw:
        if required:
            raise WorkflowError("input_missing", "请填写输入文件路径")
        return None
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    if not path.exists():
        raise WorkflowError("input_not_found", f"输入文件不存在：{path}")
    if not path.is_file():
        raise WorkflowError("input_not_file", f"输入路径不是文件：{path}")
    return path


def _prepare_output_dir(output_dir: str | Path) -> Path:
    path = Path(os.path.expandvars(str(output_dir))).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    path.mkdir(parents=True, exist_ok=True)
    if not path.is_dir():
        raise WorkflowError("output_dir_invalid", f"输出目录不可用：{path}")
    return path


def _safe_name(value: str, default: str = "output") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(value or "")).strip(" ._")
    return cleaned[:100] or default


def _reserve_output(output_dir: Path, filename: str) -> Path:
    name = _safe_name(filename, "output")
    path = output_dir / name
    if not path.exists():
        return path
    stem = path.stem
    suffix = path.suffix
    for index in range(2, 10000):
        candidate = output_dir / f"{stem}_{index}{suffix}"
        if not candidate.exists():
            return candidate
    raise WorkflowError("output_name_exhausted", f"输出目录里同名文件太多：{name}")


def _write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _write_json(path: Path, data: Any) -> Path:
    return _write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _command_text(args: list[str] | list[Path]) -> str:
    return subprocess.list2cmdline([str(item) for item in args])


def _run_command(
    args: list[str | Path],
    *,
    timeout: int = 900,
    cwd: Path | None = None,
) -> dict[str, Any]:
    command = [str(item) for item in args]
    started = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as exc:
        raise WorkflowError("dependency_missing", f"命令不存在：{command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise WorkflowError("command_timeout", f"命令超过 {timeout} 秒未完成") from exc
    return {
        "command": command,
        "command_text": _command_text(command),
        "returncode": proc.returncode,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
        "duration_ms": int((time.monotonic() - started) * 1000),
    }


def _assert_success(result: dict[str, Any], label: str) -> None:
    if int(result.get("returncode", 1)) != 0:
        tail = (str(result.get("stderr") or result.get("stdout") or "")).strip()[-1200:]
        raise WorkflowError("command_failed", f"{label}失败（退出码 {result.get('returncode')}）：{tail}")


def _parse_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return default


def _parse_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on", "y"}:
        return True
    if text in {"0", "false", "no", "off", "n", ""}:
        return False
    return default


def parse_time_seconds(value: Any) -> float:
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value or "").strip()
        if not text:
            raise WorkflowError("invalid_time", "时间不能为空")
        try:
            seconds = float(text)
        except ValueError:
            parts = text.replace(",", ".").split(":")
            if len(parts) not in {2, 3}:
                raise WorkflowError("invalid_time", f"无法识别时间：{text}")
            try:
                numbers = [float(part) for part in parts]
            except ValueError as exc:
                raise WorkflowError("invalid_time", f"无法识别时间：{text}") from exc
            seconds = numbers[0] * 60 + numbers[1] if len(numbers) == 2 else numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    if seconds < 0:
        raise WorkflowError("invalid_time", "时间不能是负数")
    return round(seconds, 3)


def _format_clock(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    rest = seconds % 60
    return f"{hours:02d}:{minutes:02d}:{rest:06.3f}"


def _format_srt_time(seconds: float) -> str:
    total_ms = max(0, int(round(float(seconds) * 1000)))
    hours, remaining = divmod(total_ms, 3_600_000)
    minutes, remaining = divmod(remaining, 60_000)
    secs, millis = divmod(remaining, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _parse_srt_time(value: str) -> float:
    text = value.strip().replace(",", ".")
    match = re.fullmatch(r"(\d{1,2}):(\d{2}):(\d{2}(?:\.\d{1,3})?)", text)
    if not match:
        raise WorkflowError("invalid_srt_time", f"SRT 时间格式错误：{value}")
    hours, minutes, seconds = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return round(hours * 3600 + minutes * 60 + seconds, 3)


def parse_srt(text: str) -> list[dict[str, Any]]:
    normalized = text.replace("\ufeff", "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return []
    cues: list[dict[str, Any]] = []
    for index, block in enumerate(re.split(r"\n\s*\n", normalized), start=1):
        lines = [line.rstrip() for line in block.split("\n") if line.strip()]
        if not lines:
            continue
        time_index = next((i for i, line in enumerate(lines) if "-->" in line), -1)
        if time_index < 0:
            continue
        left, right = [part.strip() for part in lines[time_index].split("-->", 1)]
        right = right.split(" ", 1)[0].strip()
        try:
            start = _parse_srt_time(left)
            end = _parse_srt_time(right)
        except WorkflowError:
            continue
        cue_text = "\n".join(lines[time_index + 1 :]).strip()
        if not cue_text:
            continue
        cue_number = int(lines[0].strip()) if time_index > 0 and lines[0].strip().isdigit() else index
        cues.append({"index": cue_number, "start": start, "end": end, "text": cue_text})
    return cues


def format_srt(cues: list[dict[str, Any]]) -> str:
    blocks = []
    for index, cue in enumerate(cues, start=1):
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        blocks.append(
            f"{index}\n{_format_srt_time(float(cue['start']))} --> {_format_srt_time(float(cue['end']))}\n{text}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def probe_media(input_path: Path, tools: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    tools = tools or discover_tools()
    ffprobe = _require_tool(tools, "ffprobe", "ffprobe")
    result = _run_command(
        [ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", input_path],
        timeout=120,
    )
    _assert_success(result, "媒体探测")
    try:
        payload = json.loads(result["stdout"] or "{}")
    except json.JSONDecodeError as exc:
        raise WorkflowError("probe_parse_failed", f"ffprobe 输出无法解析：{exc}") from exc
    streams = payload.get("streams") or []
    fmt = payload.get("format") or {}
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    duration = _parse_float(fmt.get("duration"), 0.0)
    if duration <= 0 and video:
        duration = _parse_float(video.get("duration"), 0.0)
    if duration <= 0 and audio:
        duration = _parse_float(audio.get("duration"), 0.0)
    return {
        "input": str(input_path),
        "name": input_path.name,
        "size_bytes": input_path.stat().st_size,
        "duration_seconds": round(duration, 3),
        "duration": _format_clock(duration),
        "format_name": fmt.get("format_name") or "",
        "bit_rate": _parse_int(fmt.get("bit_rate"), 0),
        "has_video": bool(video),
        "has_audio": bool(audio),
        "video": {
            "codec": video.get("codec_name") or "",
            "width": video.get("width"),
            "height": video.get("height"),
            "fps": video.get("r_frame_rate") or "",
        } if video else None,
        "audio": {
            "codec": audio.get("codec_name") or "",
            "sample_rate": audio.get("sample_rate") or "",
            "channels": audio.get("channels"),
        } if audio else None,
        "raw": payload,
    }


def _media_core_info(info: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in info.items() if key != "raw"}


def _parse_clip_ranges(value: Any) -> list[tuple[float, float]]:
    raw_items = value if isinstance(value, list) else [item.strip() for item in re.split(r"[,;\n]+", str(value or "")) if item.strip()]
    clips: list[tuple[float, float]] = []
    for item in raw_items:
        if isinstance(item, (list, tuple)) and len(item) == 2:
            start, end = parse_time_seconds(item[0]), parse_time_seconds(item[1])
        else:
            text = str(item).strip()
            match = re.fullmatch(r"(.+?)\s*(?:-|~|到)\s*(.+)", text)
            if not match:
                raise WorkflowError("invalid_clips", f"片段格式应为 开始-结束：{text}")
            start, end = parse_time_seconds(match.group(1)), parse_time_seconds(match.group(2))
        if end <= start:
            raise WorkflowError("invalid_clips", f"片段结束时间必须大于开始时间：{start}-{end}")
        clips.append((round(start, 3), round(end, 3)))
    clips.sort(key=lambda item: item[0])
    return clips


def _detect_silences(
    input_path: Path,
    ffmpeg: Path,
    *,
    noise_db: float = -30.0,
    min_silence: float = 1.0,
    duration: float = 0.0,
) -> tuple[list[dict[str, float]], dict[str, Any]]:
    command = [
        ffmpeg, "-hide_banner", "-nostats", "-i", input_path,
        "-af", f"silencedetect=noise={noise_db:g}dB:d={min_silence:g}",
        "-f", "null", "-",
    ]
    result = _run_command(command, timeout=900)
    _assert_success(result, "静音检测")
    output = (result.get("stderr") or "") + "\n" + (result.get("stdout") or "")
    starts = [float(value) for value in re.findall(r"silence_start:\s*([0-9.]+)", output)]
    ends = [float(value) for value in re.findall(r"silence_end:\s*([0-9.]+)", output)]
    silences: list[dict[str, float]] = []
    for index, start in enumerate(starts):
        end = ends[index] if index < len(ends) else duration
        if duration > 0:
            end = min(end, duration)
        if end > start:
            silences.append({"start": round(start, 3), "end": round(end, 3), "duration": round(end - start, 3)})
    return silences, {"command": command, "returncode": result["returncode"]}


def _silence_to_keep_ranges(
    silences: list[dict[str, float]],
    duration: float,
    *,
    min_silence: float = 1.0,
    min_clip: float = 0.4,
    keep_edges: bool = True,
) -> list[tuple[float, float]]:
    if duration <= 0:
        raise WorkflowError("duration_unknown", "无法读取素材时长，不能自动粗剪")
    if not silences:
        return [(0.0, round(duration, 3))]
    keep: list[tuple[float, float]] = []
    cursor = 0.0
    for item in silences:
        start, end = max(0.0, float(item["start"])), min(duration, float(item["end"]))
        if end - start + 1e-6 < min_silence:
            continue
        if keep_edges and start - cursor >= min_clip:
            keep.append((round(cursor, 3), round(start, 3)))
        cursor = max(cursor, end)
    if cursor < duration and duration - cursor >= min_clip:
        keep.append((round(cursor, 3), round(duration, 3)))
    return keep or [(0.0, round(duration, 3))]


def _detect_scenes(
    input_path: Path,
    ffmpeg: Path,
    *,
    threshold: float = 0.3,
    duration: float = 0.0,
) -> tuple[list[float], dict[str, Any]]:
    command = [
        ffmpeg, "-hide_banner", "-nostats", "-i", input_path,
        "-vf", f"select='gt(scene,{threshold:g})',showinfo",
        "-an", "-vsync", "vfr", "-f", "null", "-",
    ]
    result = _run_command(command, timeout=900)
    _assert_success(result, "场景检测")
    output = (result.get("stderr") or "") + "\n" + (result.get("stdout") or "")
    points = sorted({round(float(value), 3) for value in re.findall(r"pts_time:([0-9.]+)", output)})
    if duration > 0:
        points = [point for point in points if 0 < point < duration]
    return points, {"command": command, "returncode": result["returncode"]}


def _rough_cut_ffmpeg_command(
    ffmpeg: Path,
    input_path: Path,
    output_path: Path,
    ranges: list[tuple[float, float]],
    *,
    has_video: bool,
    has_audio: bool,
) -> list[str]:
    if not has_video and not has_audio:
        raise WorkflowError("no_media_stream", "输入没有可切割的视频或音频流")
    filters: list[str] = []
    concat_inputs: list[str] = []
    for index, (start, end) in enumerate(ranges):
        if has_video:
            filters.append(f"[0:v:0]trim=start={start:.3f}:end={end:.3f},setpts=PTS-STARTPTS[v{index}]")
            concat_inputs.append(f"[v{index}]")
        if has_audio:
            filters.append(f"[0:a:0]atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS[a{index}]")
            concat_inputs.append(f"[a{index}]")
    count = len(ranges)
    if has_video and has_audio:
        filters.append("".join(concat_inputs) + f"concat=n={count}:v=1:a=1[vout][aout]")
        maps = ["-map", "[vout]", "-map", "[aout]"]
        codecs = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"]
    elif has_video:
        filters.append("".join(concat_inputs) + f"concat=n={count}:v=1:a=0[vout]")
        maps = ["-map", "[vout]"]
        codecs = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-an"]
    else:
        filters.append("".join(concat_inputs) + f"concat=n={count}:v=0:a=1[aout]")
        maps = ["-map", "[aout]"]
        codecs = ["-c:a", "aac", "-b:a", "160k"]
    return [
        str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path),
        "-filter_complex", ";".join(filters), *maps, *codecs,
        "-movflags", "+faststart", str(output_path),
    ]


def _parse_fps(value: Any) -> float:
    text = str(value or "").strip()
    if "/" in text:
        left, right = text.split("/", 1)
        denominator = _parse_float(right, 0.0)
        return _parse_float(left, 25.0) / denominator if denominator else 25.0
    fps = _parse_float(text, 25.0)
    return fps if fps > 0 else 25.0


def timecode(seconds: float, fps: float = 25.0) -> str:
    fps_int = max(1, int(round(fps or 25.0)))
    total_frames = max(0, int(round(float(seconds) * fps_int)))
    frames = total_frames % fps_int
    total_seconds = total_frames // fps_int
    hours, remaining = divmod(total_seconds, 3600)
    minutes, secs = divmod(remaining, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}:{frames:02d}"


def _action_probe(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    info = probe_media(input_path)
    plan_path = _write_json(_reserve_output(output_dir, "probe.json"), _media_core_info(info))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"已读取素材：{info['name']}，时长 {info['duration']}，{'有视频' if info['has_video'] else '无视频'}，{'有音频' if info['has_audio'] else '无音频'}。",
        "outputs": [str(plan_path)], "commands": [], "details": _media_core_info(info),
    }


def _action_rough_cut(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    info = probe_media(input_path, tools)
    if not info["has_video"] and not info["has_audio"]:
        raise WorkflowError("no_media_stream", "输入没有可粗剪的视频或音频流")
    mode = str(params.get("mode") or "silence").strip().lower()
    min_clip = max(0.1, _parse_float(params.get("min_clip"), 0.4))
    commands: list[dict[str, Any]] = []
    warnings: list[str] = []
    ranges: list[tuple[float, float]] = []
    silences: list[dict[str, float]] = []
    scenes: list[float] = []
    if mode == "manual":
        ranges = _parse_clip_ranges(params.get("clips") or params.get("ranges"))
        if not ranges:
            raise WorkflowError("clips_missing", "手动粗剪需要 clips，例如 0-3,5-8")
    elif mode == "scenes":
        scenes, command_info = _detect_scenes(
            input_path, ffmpeg,
            threshold=_parse_float(params.get("threshold"), 0.3),
            duration=info["duration_seconds"],
        )
        commands.append({"command_text": _command_text(command_info["command"]), "purpose": "场景检测（只读）"})
        bounds = [0.0, *scenes, info["duration_seconds"]]
        ranges = [(round(bounds[i], 3), round(bounds[i + 1], 3)) for i in range(len(bounds) - 1) if bounds[i + 1] - bounds[i] >= min_clip]
        warnings.append("场景检测只给出候选切点；要真正删减，请改用 silence 或 manual 模式。")
    elif mode == "silence":
        if not info["has_audio"]:
            raise WorkflowError("no_audio_stream", "素材没有音频流，不能做静音检测；可改用 manual 模式")
        noise_db = _parse_float(params.get("noise_db"), -30.0)
        min_silence = max(0.1, _parse_float(params.get("min_silence"), 1.0))
        silences, command_info = _detect_silences(input_path, ffmpeg, noise_db=noise_db, min_silence=min_silence, duration=info["duration_seconds"])
        commands.append({"command_text": _command_text(command_info["command"]), "purpose": "静音检测（只读）"})
        ranges = _silence_to_keep_ranges(
            silences, info["duration_seconds"], min_silence=min_silence, min_clip=min_clip,
            keep_edges=_parse_bool(params.get("keep_edges"), True),
        )
        warnings.append("自动粗剪只做确定性检测，结果必须人工复看；原始素材不会被修改。")
    else:
        raise WorkflowError("unsupported_mode", f"不支持的粗剪模式：{mode}")
    plan = {
        "input": str(input_path), "mode": mode, "duration_seconds": info["duration_seconds"],
        "keep_ranges": [{"start": start, "end": end, "duration": round(end - start, 3)} for start, end in ranges],
        "removed_seconds": round(max(0.0, info["duration_seconds"] - sum(end - start for start, end in ranges)), 3),
        "silences": silences, "scene_points": scenes, "warnings": warnings,
    }
    plan_path = _write_json(_reserve_output(output_dir, "rough_cut_plan.json"), plan)
    outputs = [str(plan_path)]
    executed_media = False
    if execute and mode in {"silence", "manual"} and ranges:
        suffix = ".mp4" if info["has_video"] else ".m4a"
        output_path = _reserve_output(output_dir, f"{input_path.stem}_rough_cut{suffix}")
        command = _rough_cut_ffmpeg_command(ffmpeg, input_path, output_path, ranges, has_video=info["has_video"], has_audio=info["has_audio"])
        commands.append({"command_text": _command_text(command), "purpose": "生成粗剪副本"})
        result = _run_command(command, timeout=1800)
        _assert_success(result, "自动粗剪")
        if not output_path.exists() or output_path.stat().st_size <= 0:
            raise WorkflowError("output_missing", "粗剪命令结束但没有生成有效文件")
        outputs.append(str(output_path))
        executed_media = True
    summary = f"粗剪计划已生成：保留 {len(ranges)} 段，移除 {plan['removed_seconds']} 秒静音/间隙。" if executed_media else f"粗剪预演：保留 {len(ranges)} 段，预计移除 {plan['removed_seconds']} 秒；未写出媒体文件。"
    if mode == "scenes":
        summary = f"场景检测完成：发现 {len(scenes)} 个候选切点，未自动删减。"
    return {"ok": True, "status": "executed" if executed_media else "planned", "summary": summary, "outputs": outputs, "commands": commands, "warnings": warnings, "details": plan}


def _clean_terminal_text(text: str) -> str:
    cleaned = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", str(text or ""))
    cleaned = re.sub(r"[\r\x00]+", "\n", cleaned)
    lines = [line.strip() for line in cleaned.splitlines() if line.strip()]
    return "\n".join(lines)[-3000:]


def _action_auto_cut(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    auto_editor = _require_tool(tools, "auto_editor", "auto-editor")
    info = probe_media(input_path, tools)
    if not info["has_video"] and not info["has_audio"]:
        raise WorkflowError("no_media_stream", "输入没有可自动剪辑的视频或音频流")
    margin = str(params.get("margin") or "0.2s").strip() or "0.2s"
    smooth = str(params.get("smooth") or "0.2s,0.1s").strip() or "0.2s,0.1s"
    edit = str(params.get("edit") or "audio").strip() or "audio"
    export_mode = str(params.get("export") or "").strip().lower()
    if export_mode not in {"", "shotcut", "kdenlive", "edl"}:
        raise WorkflowError("unsupported_export", "auto-editor 导出只支持空、shotcut、kdenlive、edl")
    base_args = [
        str(auto_editor), str(input_path), "--edit", edit, "--margin", margin,
        "--smooth", smooth, "--no-open", "--quiet",
    ]
    plan = {
        "input": str(input_path),
        "engine": str(auto_editor),
        "edit": edit,
        "margin": margin,
        "smooth": smooth,
        "export": export_mode,
        "note": "auto-editor 自动识别静音和节奏；源素材只读，结果另存副本，必须人工复看。",
    }
    plan_path = _write_json(_reserve_output(output_dir, "auto_cut_plan.json"), plan)
    outputs = [str(plan_path)]
    commands: list[dict[str, Any]] = []
    if not execute:
        preview_command = [
            str(auto_editor), str(input_path), "--edit", edit, "--margin", margin,
            "--smooth", smooth, "--preview", "--quiet",
        ]
        preview = _run_command(preview_command, timeout=900)
        commands.append({"command_text": _command_text(preview_command), "purpose": "auto-editor 预演（只读）"})
        if preview["returncode"] != 0:
            _assert_success(preview, "auto-editor 预演")
        stats = _clean_terminal_text((preview.get("stdout") or "") + "\n" + (preview.get("stderr") or ""))
        plan["preview"] = stats
        _write_json(plan_path, plan)
        return {
            "ok": True, "status": "planned",
            "summary": "auto-editor 预演完成；未写出媒体文件。",
            "outputs": outputs, "commands": commands,
            "warnings": ["自动剪辑结果必须人工复看，尤其是口播停顿和镜头切点。"],
            "details": plan,
        }
    suffix = ".mp4" if info["has_video"] else (input_path.suffix or ".m4a")
    media_path = _reserve_output(output_dir, f"{input_path.stem}_auto_cut{suffix}")
    media_command = [*base_args, "--output", str(media_path)]
    media_result = _run_command(media_command, timeout=1800)
    commands.append({"command_text": _command_text(media_command), "purpose": "auto-editor 智能粗剪"})
    _assert_success(media_result, "auto-editor 粗剪")
    if not media_path.exists() or media_path.stat().st_size <= 0:
        raise WorkflowError("output_missing", "auto-editor 结束但没有生成有效媒体文件")
    outputs.append(str(media_path))
    export_path = ""
    if export_mode:
        ext = {"shotcut": ".mlt", "kdenlive": ".kdenlive", "edl": ".edl"}[export_mode]
        export_candidate = _reserve_output(output_dir, f"{input_path.stem}_{export_mode}{ext}")
        export_command = [*base_args, "--export", export_mode, "--output", str(export_candidate)]
        export_result = _run_command(export_command, timeout=900)
        commands.append({"command_text": _command_text(export_command), "purpose": f"导出 {export_mode} 工程"})
        _assert_success(export_result, f"auto-editor 导出 {export_mode}")
        actual_export = export_candidate if export_candidate.exists() else export_candidate.with_suffix(ext)
        if not actual_export.exists() or actual_export.stat().st_size <= 0:
            raise WorkflowError("export_missing", f"auto-editor 没有生成 {export_mode} 工程文件")
        export_path = str(actual_export)
        plan["exported_project"] = export_path
        outputs.append(export_path)
    log_text = _clean_terminal_text((media_result.get("stdout") or "") + "\n" + (media_result.get("stderr") or ""))
    plan["log_excerpt"] = log_text
    _write_json(plan_path, plan)
    summary = "auto-editor 智能粗剪完成；已生成媒体副本"
    if export_path:
        summary += f"，并导出 {Path(export_path).name}"
    return {
        "ok": True, "status": "executed",
        "summary": summary + "。",
        "outputs": outputs, "commands": commands,
        "warnings": ["自动剪辑结果必须人工复看，尤其是口播停顿和镜头切点。"],
        "details": plan,
    }


def _action_lossless_cut(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    info = probe_media(input_path, tools)
    start, end = parse_time_seconds(params.get("start")), parse_time_seconds(params.get("end"))
    duration = info["duration_seconds"]
    if end <= start:
        raise WorkflowError("invalid_range", "结束时间必须大于开始时间")
    if duration > 0:
        end = min(end, duration)
    if end <= start:
        raise WorkflowError("invalid_range", "切段范围超出素材时长")
    length = round(end - start, 3)
    suffix = input_path.suffix or ".mp4"
    output_path = _reserve_output(output_dir, f"{input_path.stem}_copy_{int(round(start * 1000))}_{int(round(end * 1000))}{suffix}")
    command = [
        str(ffmpeg), "-hide_banner", "-nostats", "-n", "-ss", f"{start:.3f}", "-i", str(input_path),
        "-t", f"{length:.3f}", "-map", "0:v:0?", "-map", "0:a:0?", "-map", "0:s:0?",
        "-c", "copy", "-avoid_negative_ts", "make_zero", str(output_path),
    ]
    plan = {
        "input": str(input_path), "start": start, "end": end, "duration": length, "copy_mode": "stream-copy",
        "note": "无损切段依赖关键帧，起止点可能向最近关键帧对齐；需要精确到帧时请用粗剪或精剪重编码。",
    }
    plan_path = _write_json(_reserve_output(output_dir, "lossless_cut_plan.json"), plan)
    outputs = [str(plan_path)]
    if execute:
        result = _run_command(command, timeout=900)
        _assert_success(result, "无损切段")
        if not output_path.exists() or output_path.stat().st_size <= 0:
            raise WorkflowError("output_missing", "无损切段没有生成有效文件")
        outputs.append(str(output_path))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"无损切段{'完成' if execute else '预演'}：{_format_clock(start)} → {_format_clock(end)}（{length:.2f} 秒）。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "无损切段" if execute else "无损切段（未执行）"}],
        "details": plan,
    }


def _action_refine_handoff(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    info = probe_media(input_path)
    rough_cut_path = _resolve_input(params.get("rough_cut_path"), required=False)
    base_path = rough_cut_path or input_path
    clips = _parse_clip_ranges(params.get("clips")) if str(params.get("clips") or "").strip() else []
    tools = discover_tools()
    handoff = {
        "source": str(input_path), "rough_cut": str(rough_cut_path) if rough_cut_path else "",
        "preferred_project_media": str(base_path), "source_info": _media_core_info(info),
        "clips": [{"start": start, "end": end} for start, end in clips],
        "editors": {
            "losslesscut": {"available": tools["losslesscut"]["available"], "path": tools["losslesscut"]["path"], "command": _command_text([tools["losslesscut"]["path"], base_path]) if tools["losslesscut"]["available"] else ""},
            "shotcut": {"available": tools["shotcut"]["available"], "path": tools["shotcut"]["path"], "command": _command_text([tools["shotcut"]["path"], base_path]) if tools["shotcut"]["available"] else ""},
            "kdenlive": {"available": tools["kdenlive"]["available"], "path": tools["kdenlive"]["path"], "command": _command_text([tools["kdenlive"]["path"], base_path]) if tools["kdenlive"]["available"] else ""},
        },
        "checklist": [
            "只打开副本或原素材，不覆盖源文件；另存为新工程名。",
            "检查粗剪接点、画面跳变和声音连续性。",
            "字幕、音乐和片头片尾分层，最终导出为新文件。",
            "导出后在平台登记交付并写清源文件、工程和成片路径。",
        ],
    }
    json_path = _write_json(_reserve_output(output_dir, "refine_handoff.json"), handoff)
    lines = [
        f"# 精剪交接包｜{input_path.name}", "", f"- 源素材：`{input_path}`",
        f"- 粗剪结果：`{rough_cut_path}`" if rough_cut_path else "- 粗剪结果：未指定",
        f"- 优先在精剪软件里打开：`{base_path}`",
        f"- LosslessCut：`{handoff['editors']['losslesscut']['command'] or '未安装'}`",
        f"- Shotcut：`{handoff['editors']['shotcut']['command'] or '未安装'}`",
        f"- Kdenlive：`{handoff['editors']['kdenlive']['command'] or '未安装'}`", "",
        "## 精剪验收", *[f"- {item}" for item in handoff["checklist"]], "",
    ]
    md_path = _write_text(_reserve_output(output_dir, "refine_handoff.md"), "\n".join(lines))
    outputs = [str(json_path), str(md_path)]
    if clips and info["has_video"]:
        fps = _parse_fps(info["video"].get("fps") if info.get("video") else "")
        edl_lines = [f"TITLE: {_safe_name(input_path.stem).upper()}", "FCM: NON-DROP FRAME", ""]
        record_cursor = 0.0
        for index, (start, end) in enumerate(clips, start=1):
            length = end - start
            edl_lines.append(
                f"{index:03d}  AX       V     C        {timecode(start, fps)} {timecode(end, fps)} "
                f"{timecode(record_cursor, fps)} {timecode(record_cursor + length, fps)}"
            )
            edl_lines.append(f"* FROM CLIP NAME: {input_path.name}")
            record_cursor += length
        edl_path = _write_text(_reserve_output(output_dir, "rough_timeline.edl"), "\n".join(edl_lines) + "\n")
        outputs.append(str(edl_path))
        handoff["edl"] = str(edl_path)
        _write_json(json_path, handoff)
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"精剪交接包已生成：推荐在 Shotcut/Kdenlive 打开 {base_path.name}，保留源文件和粗剪。",
        "outputs": outputs, "commands": [], "details": handoff,
    }


def _action_extract_audio(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    info = probe_media(input_path, tools)
    if not info["has_audio"]:
        raise WorkflowError("no_audio_stream", "输入没有音频流")
    output_path = _reserve_output(output_dir, f"{input_path.stem}_audio_16k.wav")
    command = [
        str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path), "-vn",
        "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", str(output_path),
    ]
    outputs: list[str] = []
    if execute:
        result = _run_command(command, timeout=900)
        _assert_success(result, "提取音轨")
        outputs.append(str(output_path))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"音轨{'已提取' if execute else '预演'}：16 kHz 单声道 WAV。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "提取转写字幕用音轨"}],
        "details": {"output": str(output_path)},
    }


def _whisper_model_ref(params: dict[str, Any]) -> tuple[Any, bool]:
    model_dir_raw = str(params.get("model_dir") or "").strip()
    model_size = str(params.get("model_size") or "small").strip() or "small"
    allow_download = _parse_bool(params.get("allow_download"), False)
    if model_dir_raw:
        model_dir = Path(os.path.expandvars(model_dir_raw)).expanduser()
        if not model_dir.is_absolute():
            model_dir = PROJECT_ROOT / model_dir
        model_dir = model_dir.resolve()
        if not model_dir.exists() or not model_dir.is_dir():
            raise WorkflowError("whisper_model_missing", f"本地 Whisper 模型目录不存在：{model_dir}")
        return model_dir, allow_download
    return model_size, allow_download


def _action_transcribe(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    if not tools["faster_whisper"]["available"]:
        raise WorkflowError("dependency_missing", "faster-whisper 尚未安装")
    model_ref, allow_download = _whisper_model_ref(params)
    language = str(params.get("language") or "zh").strip() or None
    device = str(params.get("device") or "cpu").strip() or "cpu"
    compute_type = str(params.get("compute_type") or "int8").strip() or "int8"
    plan = {
        "input": str(input_path), "model": str(model_ref), "language": language,
        "device": device, "compute_type": compute_type, "allow_download": allow_download,
        "note": "默认不下载模型；只有显式 allow_download=true 才会下载 faster-whisper 权重。",
    }
    if not execute:
        plan_path = _write_json(_reserve_output(output_dir, "transcribe_plan.json"), plan)
        return {
            "ok": True, "status": "planned",
            "summary": f"转写预演：将使用 faster-whisper 模型 {model_ref}（{device}/{compute_type}）。",
            "outputs": [str(plan_path)], "commands": [], "details": plan,
        }
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as exc:
        raise WorkflowError("dependency_missing", f"无法导入 faster-whisper：{exc}") from exc
    source_for_asr = input_path
    info = probe_media(input_path, tools)
    if info["has_video"]:
        if not info["has_audio"]:
            raise WorkflowError("no_audio_stream", "视频没有音频流，无法转写")
        audio_path = _reserve_output(output_dir, f"{input_path.stem}_audio_16k.wav")
        ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
        audio_command = [
            str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path), "-vn",
            "-acodec", "pcm_s16le", "-ar", "16000", "-ac", "1", str(audio_path),
        ]
        result = _run_command(audio_command, timeout=900)
        _assert_success(result, "提取音轨")
        source_for_asr = audio_path
    download_root = PROJECT_ROOT / "data" / "models" / "whisper"
    download_root.mkdir(parents=True, exist_ok=True)
    try:
        if isinstance(model_ref, Path):
            model = WhisperModel(str(model_ref), device=device, compute_type=compute_type, local_files_only=True)
        else:
            model = WhisperModel(
                str(model_ref), device=device, compute_type=compute_type,
                download_root=str(download_root), local_files_only=not allow_download,
            )
    except Exception as exc:
        raise WorkflowError(
            "whisper_model_missing",
            f"Whisper 本地模型不可用：{exc}。请填写本地 model_dir，或在命令行显式允许下载模型。",
        ) from exc
    try:
        segments_iter, info_obj = model.transcribe(
            str(source_for_asr), language=language,
            beam_size=_parse_int(params.get("beam_size"), 5),
            vad_filter=_parse_bool(params.get("vad_filter"), False),
        )
        cues: list[dict[str, Any]] = []
        for index, segment in enumerate(segments_iter, start=1):
            text = str(segment.text or "").strip()
            if text:
                cues.append({"index": index, "start": round(float(segment.start), 3), "end": round(float(segment.end), 3), "text": text})
    except Exception as exc:
        raise WorkflowError("transcription_failed", f"Whisper 转写失败：{exc}") from exc
    srt_path = _reserve_output(output_dir, f"{input_path.stem}.srt")
    json_path = _reserve_output(output_dir, f"{input_path.stem}.transcript.json")
    _write_text(srt_path, format_srt(cues))
    transcript = {
        "input": str(input_path), "model": str(model_ref),
        "language": getattr(info_obj, "language", language or ""),
        "language_probability": getattr(info_obj, "language_probability", None),
        "duration": getattr(info_obj, "duration", None), "segments": cues,
    }
    _write_json(json_path, transcript)
    return {
        "ok": True, "status": "executed",
        "summary": f"字幕转写完成：{len(cues)} 条；已生成可编辑 SRT 和 JSON。",
        "outputs": [str(srt_path), str(json_path)], "commands": [],
        "warnings": ["机器字幕必须人工校对断句、错字、术语和时间轴。"],
        "details": {**plan, "segment_count": len(cues)},
    }


def _read_srt_file(path: Path) -> list[dict[str, Any]]:
    cues = parse_srt(path.read_text(encoding="utf-8-sig"))
    if not cues:
        raise WorkflowError("srt_empty", "字幕文件没有可识别的字幕条目")
    return cues


def validate_srt_cues(cues: list[dict[str, Any]], *, max_chars: int = 24) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    previous_end = 0.0
    for index, cue in enumerate(cues, start=1):
        start, end = float(cue["start"]), float(cue["end"])
        text = str(cue["text"]).strip()
        if end <= start:
            errors.append(f"第 {index} 条结束时间必须大于开始时间")
        if start < previous_end - 0.001:
            warnings.append(f"第 {index} 条与上一条时间重叠")
        previous_end = max(previous_end, end)
        longest = max((len(line.strip()) for line in text.splitlines()), default=0)
        if longest > max_chars:
            warnings.append(f"第 {index} 条单行 {longest} 字，超过建议上限 {max_chars}")
        duration = max(0.0, end - start)
        if text and duration > 0 and len(text) / duration > 8:
            warnings.append(f"第 {index} 条语速可能过快（{len(text)} 字 / {duration:.2f} 秒）")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "cue_count": len(cues), "max_chars": max_chars}


def _action_validate_subtitle(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    cues = _read_srt_file(input_path)
    report = validate_srt_cues(cues, max_chars=max(8, _parse_int(params.get("max_chars"), 24)))
    report_path = _write_json(_reserve_output(output_dir, "subtitle_check.json"), report)
    return {
        "ok": report["ok"], "status": "executed",
        "summary": f"字幕检查完成：{report['cue_count']} 条，错误 {len(report['errors'])} 个，提醒 {len(report['warnings'])} 个。",
        "outputs": [str(report_path)], "commands": [], "warnings": report["warnings"], "details": report,
    }


def _action_apply_glossary(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    cues = _read_srt_file(input_path)
    glossary_raw = str(params.get("glossary") or "").strip()
    if not glossary_raw:
        raise WorkflowError("glossary_missing", "请提供术语表路径（JSON 对象或每行“原词=替换词”）")
    glossary_path = _resolve_input(glossary_raw)
    if glossary_path is None:
        raise WorkflowError("glossary_missing", "术语表不存在")
    text = glossary_path.read_text(encoding="utf-8-sig")
    mapping: dict[str, str] = {}
    if glossary_path.suffix.lower() == ".json":
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError as exc:
            raise WorkflowError("glossary_invalid", f"术语表 JSON 无法解析：{exc}") from exc
        if isinstance(loaded, dict):
            mapping = {str(key): str(value) for key, value in loaded.items() if str(key)}
    else:
        for line in text.splitlines():
            if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip():
                mapping[key.strip()] = value.strip()
    if not mapping:
        raise WorkflowError("glossary_empty", "术语表没有有效替换项")
    replacements: list[dict[str, Any]] = []
    for cue in cues:
        original = cue["text"]
        updated = original
        for source, target in mapping.items():
            if source in updated:
                updated = updated.replace(source, target)
        if updated != original:
            replacements.append({"index": cue["index"], "before": original, "after": updated})
            cue["text"] = updated
    srt_path = _reserve_output(output_dir, f"{input_path.stem}_reviewed.srt")
    report_path = _reserve_output(output_dir, f"{input_path.stem}_glossary_report.json")
    _write_text(srt_path, format_srt(cues))
    report = {"glossary": str(glossary_path), "replacements": replacements, "count": len(replacements)}
    _write_json(report_path, report)
    return {
        "ok": True, "status": "executed",
        "summary": f"术语替换完成：修改 {len(replacements)} 条，已另存校对版 SRT。",
        "outputs": [str(srt_path), str(report_path)], "commands": [], "details": report,
    }


def _action_mux_subtitle(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    subtitle_path = _resolve_input(params.get("subtitle_path"), required=True)
    if subtitle_path is None:
        raise WorkflowError("subtitle_missing", "请提供字幕文件路径")
    _read_srt_file(subtitle_path)
    mode = str(params.get("mode") or "soft").strip().lower()
    if mode not in {"soft", "burn"}:
        raise WorkflowError("unsupported_mode", "字幕封装模式只支持 soft 或 burn")
    output_path = _reserve_output(output_dir, f"{input_path.stem}_subtitled.mp4")
    if mode == "soft":
        command = [
            str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path), "-i", str(subtitle_path),
            "-map", "0:v:0?", "-map", "0:a:0?", "-map", "1:0", "-c", "copy", "-c:s", "mov_text",
            "-metadata:s:s:0", "language=chi", str(output_path),
        ]
        outputs: list[str] = []
        if execute:
            result = _run_command(command, timeout=900)
            _assert_success(result, "封装字幕")
            outputs.append(str(output_path))
        return {
            "ok": True, "status": "executed" if execute else "planned",
            "summary": f"软字幕{'封装完成' if execute else '预演完成'}：不重编码视频，可开关字幕。",
            "outputs": outputs,
            "commands": [{"command_text": _command_text(command), "purpose": "软封装 SRT 到 MP4"}],
            "details": {"mode": mode, "output": str(output_path)},
        }
    subs_copy = _reserve_output(output_dir, "subs.srt")
    shutil.copy2(subtitle_path, subs_copy)
    style = str(params.get("style") or "FontName=Microsoft YaHei,FontSize=20,Outline=1").replace("'", "")
    filter_arg = f"subtitles={subs_copy.name}:force_style='{style}'"
    command = [
        str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path), "-vf", filter_arg,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(output_path),
    ]
    outputs = [str(subs_copy)]
    if execute:
        result = _run_command(command, timeout=1800, cwd=output_dir)
        _assert_success(result, "烧录字幕")
        outputs.append(str(output_path))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"烧录字幕{'完成' if execute else '预演完成'}：输出新视频，源文件不变。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "烧录硬字幕"}],
        "details": {"mode": mode, "output": str(output_path)},
    }


def _speech_density(cues: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    rows: list[dict[str, Any]] = []
    for cue in cues:
        text = str(cue["text"]).replace("\n", " ").strip()
        duration = max(0.001, float(cue["end"]) - float(cue["start"]))
        speaking_chars = len(re.findall(r"[\u4e00-\u9fffA-Za-z0-9]", text))
        chars_per_second = round(speaking_chars / duration, 2)
        row = {
            "index": cue["index"], "start": cue["start"], "end": cue["end"],
            "duration": round(duration, 3), "text": text, "chars_per_second": chars_per_second,
        }
        if chars_per_second > 6.5:
            warnings.append(f"第 {cue['index']} 条约 {chars_per_second} 字/秒，配音可能赶不上，建议缩短文字或延长字幕。")
        rows.append(row)
    return rows, warnings


def _action_dub_plan(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    cues = _read_srt_file(input_path)
    rows, warnings = _speech_density(cues)
    script_path = _reserve_output(output_dir, "dub_script.txt")
    manifest_path = _reserve_output(output_dir, "dub_manifest.json")
    _write_text(script_path, "\n\n".join(f"[{_format_clock(row['start'])}] {row['text']}" for row in rows) + "\n")
    manifest = {
        "subtitle": str(input_path), "voice_clone": False,
        "note": "默认只用本机系统语音，不克隆任何人的声音，不调用云端配音。",
        "segments": rows, "warnings": warnings,
    }
    _write_json(manifest_path, manifest)
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"配音稿已整理：{len(rows)} 段，提醒 {len(warnings)} 条；未启用声音克隆。",
        "outputs": [str(script_path), str(manifest_path)], "commands": [],
        "warnings": warnings, "details": manifest,
    }


def _list_sapi_voices(powershell: str) -> list[str]:
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name + '|' + $_.VoiceInfo.Culture.Name }; "
        "$s.Dispose()"
    )
    result = _run_command([powershell, "-NoProfile", "-Command", script], timeout=60)
    if result["returncode"] != 0:
        return []
    return [line.strip() for line in (result.get("stdout") or "").splitlines() if "|" in line]


def _action_tts(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    if not tools["system_speech"]["available"]:
        raise WorkflowError("dependency_missing", "需要 Windows 本机 System.Speech 才能离线配音")
    powershell = str(tools["system_speech"]["path"])
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    cues = _read_srt_file(input_path)
    requested_voice = str(params.get("voice") or "").strip()
    voices = _list_sapi_voices(powershell)
    chosen_voice = requested_voice
    if not chosen_voice:
        chosen_voice = next((voice.split("|", 1)[0] for voice in voices if voice.endswith("|zh-CN") or "|zh-" in voice), "")
    if not voices:
        raise WorkflowError("tts_unavailable", "本机没有可用的 System.Speech 语音")
    if not chosen_voice:
        raise WorkflowError(
            "tts_voice_missing",
            "没有检测到中文系统语音；请安装 Windows 中文语音包，或在 params.voice 指定本机已有语音。不会自动下载或使用云配音。",
        )
    if requested_voice and not any(voice.split("|", 1)[0] == requested_voice for voice in voices):
        raise WorkflowError("tts_voice_missing", f"本机没有指定语音：{requested_voice}")
    segments = []
    for index, cue in enumerate(cues, start=1):
        wav_path = _reserve_output(output_dir, f"dub_{index:03d}.wav")
        segments.append({
            "index": index, "start": float(cue["start"]), "end": float(cue["end"]),
            "text": str(cue["text"]).replace("\n", " ").strip(), "file": str(wav_path),
        })
    manifest_path = _reserve_output(output_dir, "tts_segments.json")
    _write_json(manifest_path, {"voice": chosen_voice, "rate": _parse_int(params.get("rate"), 0), "segments": segments})
    ps_path = _reserve_output(output_dir, "render_tts.ps1")
    ps_script = """
param([string]$ManifestPath)
Add-Type -AssemblyName System.Speech
$data = Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
$synth.SelectVoice([string]$data.voice)
$synth.Rate = [int]$data.rate
foreach ($segment in $data.segments) {
    $synth.SetOutputToWaveFile([string]$segment.file)
    $synth.Speak([string]$segment.text)
}
$synth.SetOutputToNull()
$synth.Dispose()
""".strip()
    _write_text(ps_path, ps_script)
    tts_command = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ps_path), "-ManifestPath", str(manifest_path)]
    plan = {
        "voice": chosen_voice, "installed_voices": voices, "voice_clone": False,
        "segment_count": len(segments), "note": "只使用本机 SAPI 系统语音，不复制或克隆任何人的声音。",
    }
    if not execute:
        return {
            "ok": True, "status": "planned",
            "summary": f"离线配音预演：将用系统语音“{chosen_voice}”生成 {len(segments)} 段；不启用声音克隆。",
            "outputs": [str(manifest_path), str(ps_path)],
            "commands": [{"command_text": _command_text(tts_command), "purpose": "系统语音逐段合成"}],
            "details": plan,
        }
    result = _run_command(tts_command, timeout=900)
    _assert_success(result, "系统语音合成")
    missing = [item["file"] for item in segments if not Path(item["file"]).exists()]
    if missing:
        raise WorkflowError("tts_output_missing", f"语音合成缺少 {len(missing)} 个分段文件")
    timeline_path = _reserve_output(output_dir, "dub_timeline.wav")
    args: list[str] = [str(ffmpeg), "-hide_banner", "-nostats", "-n"]
    for segment in segments:
        args.extend(["-i", str(segment["file"])])
    filters, mix_inputs = [], []
    for index, segment in enumerate(segments):
        delay_ms = int(round(float(segment["start"]) * 1000))
        filters.append(f"[{index}:a]adelay={delay_ms}|{delay_ms}[a{index}]")
        mix_inputs.append(f"[a{index}]")
    if len(segments) == 1:
        filters.append("[a0]anull[aout]")
    else:
        filters.append("".join(mix_inputs) + f"amix=inputs={len(segments)}:duration=longest:normalize=0[aout]")
    total_end = max(float(item["end"]) for item in segments)
    args.extend(["-filter_complex", ";".join(filters), "-map", "[aout]", "-t", f"{total_end:.3f}", "-c:a", "pcm_s16le", str(timeline_path)])
    mix_result = _run_command(args, timeout=900)
    _assert_success(mix_result, "拼接配音时间轴")
    outputs = [str(manifest_path), str(ps_path), str(timeline_path), *[item["file"] for item in segments]]
    video_case = str(params.get("video_path") or params.get("mux_video") or "").strip()
    muxed_path = ""
    if video_case:
        video_path = _resolve_input(video_case)
        if video_path is None:
            raise WorkflowError("video_missing", "用于合成的视频不存在")
        muxed_path_obj = _reserve_output(output_dir, f"{video_path.stem}_dubbed.mp4")
        mux_command = [
            str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(video_path), "-i", str(timeline_path),
            "-map", "0:v:0?", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "160k",
            "-shortest", str(muxed_path_obj),
        ]
        mux_result = _run_command(mux_command, timeout=900)
        _assert_success(mux_result, "合成配音视频")
        muxed_path = str(muxed_path_obj)
        outputs.append(muxed_path)
    return {
        "ok": True, "status": "executed",
        "summary": f"离线配音完成：系统语音“{chosen_voice}”，{len(segments)} 段，未使用声音克隆。",
        "outputs": outputs,
        "commands": [
            {"command_text": _command_text(tts_command), "purpose": "系统语音逐段合成"},
            {"command_text": _command_text(args), "purpose": "按字幕时间轴混合配音"},
        ],
        "details": {**plan, "timeline": str(timeline_path), "muxed_video": muxed_path},
    }


def _action_image_inspect(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    info = probe_media(input_path)
    tools = discover_tools()
    details = {
        **_media_core_info(info),
        "optional_tools": {"rembg": tools["rembg"], "upscayl": tools["upscayl"]},
    }
    plan_path = _write_json(_reserve_output(output_dir, "image_inspect.json"), details)
    width = info["video"]["width"] if info.get("video") else "?"
    height = info["video"]["height"] if info.get("video") else "?"
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"图片读取完成：{width}×{height}；rembg={'可用' if tools['rembg']['available'] else '未安装'}，Upscayl={'可用' if tools['upscayl']['available'] else '未安装'}。",
        "outputs": [str(plan_path)], "commands": [], "details": details,
    }


def _image_convert_filter(width: int | None, height: int | None, fit: str) -> str:
    if width and height:
        if fit == "cover":
            return f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}"
        if fit == "stretch":
            return f"scale={width}:{height}:flags=lanczos"
        return f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=white"
    if width:
        return f"scale={width}:-2:flags=lanczos"
    if height:
        return f"scale=-2:{height}:flags=lanczos"
    return ""


def _action_image_convert(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    ffmpeg = _require_tool(tools, "ffmpeg", "ffmpeg")
    fmt = str(params.get("format") or "png").strip().lower().lstrip(".")
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in {"png", "jpg", "webp"}:
        raise WorkflowError("unsupported_format", "输出格式只支持 png、jpg、webp")
    width = _parse_int(params.get("width"), 0) or None
    height = _parse_int(params.get("height"), 0) or None
    if width is not None and width <= 0:
        raise WorkflowError("invalid_size", "宽度必须是正整数")
    if height is not None and height <= 0:
        raise WorkflowError("invalid_size", "高度必须是正整数")
    fit = str(params.get("fit") or "keep").strip().lower()
    if width and height and fit not in {"contain", "cover", "stretch"}:
        raise WorkflowError("unsupported_fit", "fit 只支持 contain、cover、stretch")
    filter_text = _image_convert_filter(width, height, fit)
    output_path = _reserve_output(output_dir, f"{input_path.stem}_post.{fmt}")
    command = [str(ffmpeg), "-hide_banner", "-nostats", "-n", "-i", str(input_path)]
    if filter_text:
        command.extend(["-vf", filter_text])
    quality = _parse_int(params.get("quality"), 90)
    if fmt == "jpg":
        command.extend(["-q:v", str(max(2, min(31, int(round(31 - quality * 0.29)))))])
    elif fmt == "webp":
        command.extend(["-quality", str(max(1, min(100, quality)))])
    command.extend(["-frames:v", "1", str(output_path)])
    outputs: list[str] = []
    if execute:
        result = _run_command(command, timeout=300)
        _assert_success(result, "图片转换")
        outputs.append(str(output_path))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"图片后期{'完成' if execute else '预演'}：输出 {fmt.upper()} 副本，原图不变。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "图片转尺寸/格式"}],
        "details": {"format": fmt, "width": width, "height": height, "fit": fit, "output": str(output_path)},
    }


def _action_remove_bg(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    if not tools["rembg"]["available"]:
        if execute:
            raise WorkflowError("dependency_missing", "rembg 未安装；未自动安装，请老板同意后再装")
        plan_path = _write_json(
            _reserve_output(output_dir, "remove_bg_plan.json"),
            {"input": str(input_path), "status": "needs_dependency", "dependency": "rembg"},
        )
        return {
            "ok": True, "status": "planned",
            "summary": "去背景预演：rembg 尚未安装，本次不会下载或安装。",
            "outputs": [str(plan_path)], "commands": [],
            "warnings": ["需要老板同意安装 rembg 后才能实际去背景。"],
            "details": {"dependency": "rembg", "available": False},
        }
    model_name = str(params.get("model") or "u2netp").strip() or "u2netp"
    alpha_matting = _parse_bool(params.get("alpha_matting"), False)
    post_process_mask = _parse_bool(params.get("post_process_mask"), False)
    model_home = PROJECT_ROOT / "data" / "models" / "rembg"
    model_home.mkdir(parents=True, exist_ok=True)
    output_path = _reserve_output(output_dir, f"{input_path.stem}_nobg.png")
    plan = {
        "input": str(input_path),
        "model": model_name,
        "model_home": str(model_home),
        "model_cached": (model_home / "models" / model_name / f"{model_name}.onnx").exists(),
        "alpha_matting": alpha_matting,
        "post_process_mask": post_process_mask,
        "note": "首次使用某个模型时会在本地下载 ONNX 权重；之后离线运行。",
    }
    plan_path = _write_json(_reserve_output(output_dir, "remove_bg_plan.json"), plan)
    if not execute:
        return {
            "ok": True, "status": "planned",
            "summary": f"去背景预演：使用本地 rembg 模型 {model_name}，输出透明 PNG 副本。",
            "outputs": [str(plan_path)], "commands": [],
            "warnings": [] if plan["model_cached"] else [f"模型 {model_name} 尚未缓存，首次实际执行时会下载到 {model_home}。"],
            "details": plan,
        }
    outputs: list[str] = []
    try:
        from PIL import Image, ImageOps  # type: ignore
        from rembg import new_session, remove  # type: ignore

        os.environ["REMBG_HOME"] = str(model_home)
        session = new_session(model_name)
        with Image.open(input_path) as source_image:
            image = ImageOps.exif_transpose(source_image).convert("RGBA")
            result_image = remove(
                image,
                session=session,
                alpha_matting=alpha_matting,
                post_process_mask=post_process_mask,
            )
        if isinstance(result_image, bytes):
            output_path.write_bytes(result_image)
        elif isinstance(result_image, Image.Image):
            result_image.save(output_path, format="PNG")
        else:
            Image.fromarray(result_image).save(output_path, format="PNG")
        outputs.append(str(output_path))
    except ValueError as exc:
        raise WorkflowError("rembg_model_error", f"rembg 模型不可用：{exc}") from exc
    except Exception as exc:
        raise WorkflowError("rembg_failed", f"rembg 去背景失败：{exc}") from exc
    return {
        "ok": True, "status": "executed",
        "summary": f"去背景完成：模型 {model_name}，输出透明 PNG 副本。",
        "outputs": outputs,
        "commands": [{"command_text": f"rembg.remove(model={model_name})", "purpose": "rembg 去背景"}],
        "details": {**plan, "output": str(output_path), "model_cached": True},
    }


def _action_upscale(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    if not tools["upscayl"]["available"]:
        if execute:
            raise WorkflowError("dependency_missing", "Upscayl/realesrgan CLI 未安装；未自动下载或安装")
        plan_path = _write_json(
            _reserve_output(output_dir, "upscale_plan.json"),
            {"input": str(input_path), "status": "needs_dependency", "dependency": "upscayl"},
        )
        return {
            "ok": True, "status": "planned",
            "summary": "AI 放大预演：Upscayl/realesrgan CLI 尚未安装；不会自动下载模型。",
            "outputs": [str(plan_path)], "commands": [],
            "warnings": ["可改用 convert 动作做普通 Lanczos 缩放，但那不叫 AI 放大。"],
            "details": {"dependency": "upscayl", "available": False},
        }
    model_dir_raw = str(params.get("model_dir") or "").strip().strip('"')
    model_dir = Path(os.path.expandvars(model_dir_raw)).expanduser() if model_dir_raw else None
    if model_dir is not None and not model_dir.is_absolute():
        model_dir = PROJECT_ROOT / model_dir
    if model_dir is not None:
        model_dir = model_dir.resolve()
    if model_dir is None or not model_dir.is_dir():
        raise WorkflowError("model_missing", "使用 Upscayl/realesrgan 时必须填写本地模型目录 model_dir")
    model_name = str(params.get("model_name") or "").strip()
    if not model_name:
        raise WorkflowError("model_missing", "使用 Upscayl/realesrgan 时必须填写模型名 model_name")
    scale = max(2, min(4, _parse_int(params.get("scale"), 2)))
    output_path = _reserve_output(output_dir, f"{input_path.stem}_upscaled_{scale}x.png")
    command = [
        str(tools["upscayl"]["path"]), "-i", str(input_path), "-o", str(output_path),
        "-s", str(scale), "-m", str(model_dir), "-n", model_name,
    ]
    outputs: list[str] = []
    if execute:
        result = _run_command(command, timeout=1800)
        _assert_success(result, "AI 放大")
        outputs.append(str(output_path))
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"AI 放大{'完成' if execute else '预演'}：{scale}x，原图保持不变。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "本地 Upscayl 放大"}],
        "details": {"output": str(output_path), "model": model_name, "model_dir": str(model_dir), "scale": scale},
    }


def _blender_render_script() -> str:
    return r'''
import bpy
import sys
from pathlib import Path
from mathutils import Vector


def world_bounds(scene):
    points = []
    for obj in scene.objects:
        if obj.type == "MESH" and not obj.hide_render:
            points.extend(obj.matrix_world @ Vector(corner) for corner in obj.bound_box)
    if not points:
        return Vector((0.0, 0.0, 0.0)), 1.5
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    center = (low + high) * 0.5
    radius = max((high - low).length * 0.5, 1.0)
    return center, radius


def main():
    args = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    output_dir = Path(args[0]).resolve() if args else Path.cwd()
    resolution = int(args[1]) if len(args) > 1 else 640
    samples = int(args[2]) if len(args) > 2 else 8
    output_dir.mkdir(parents=True, exist_ok=True)
    scene = bpy.context.scene
    try:
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = max(1, min(samples, 64))
        scene.cycles.use_denoising = False
    except Exception:
        pass
    scene.render.resolution_x = max(160, resolution)
    scene.render.resolution_y = max(120, int(round(resolution * 0.75)))
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.film_transparent = False
    center, radius = world_bounds(scene)
    camera_data = bpy.data.cameras.new("PlatformRenderCamera")
    camera_obj = bpy.data.objects.new("PlatformRenderCamera", camera_data)
    scene.collection.objects.link(camera_obj)
    scene.camera = camera_obj
    camera_data.lens = 50
    camera_data.clip_end = max(1000.0, radius * 20.0)
    distance = radius * 3.4
    directions = {
        "front": Vector((0.0, -1.0, 0.15)),
        "right": Vector((1.0, -0.2, 0.2)),
        "back": Vector((0.0, 1.0, 0.15)),
        "three_quarter": Vector((1.0, -1.0, 0.45)),
        "top": Vector((0.0, -0.05, 1.0)),
    }
    for name, direction in directions.items():
        camera_obj.location = center + direction.normalized() * distance
        camera_obj.rotation_euler = (center - camera_obj.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = str(output_dir / f"view_{name}.png")
        bpy.ops.render.render(write_still=True)
    print("PLATFORM_RENDER_OK")


if __name__ == "__main__":
    main()
'''.strip() + "\n"


def _action_blender_inspect(input_path: Path | None, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    tools = discover_tools()
    blender = _require_tool(tools, "blender", "Blender")
    version_result = _run_command([blender, "--version"], timeout=60)
    _assert_success(version_result, "Blender 版本检查")
    version_output = (version_result.get("stdout") or version_result.get("stderr") or "").splitlines()
    details = {
        "blender_path": str(blender), "version": version_output[0] if version_output else "未知",
        "blend_file": str(input_path) if input_path else "", "size_bytes": input_path.stat().st_size if input_path else None,
    }
    plan_path = _write_json(_reserve_output(output_dir, "blender_inspect.json"), details)
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"Blender 可用：{details['version']}。",
        "outputs": [str(plan_path)],
        "commands": [{"command_text": _command_text([blender, "--version"]), "purpose": "版本检查"}],
        "details": details,
    }


def _action_blender_render_views(input_path: Path, output_dir: Path, params: dict[str, Any], execute: bool) -> dict[str, Any]:
    if input_path.suffix.lower() != ".blend":
        raise WorkflowError("invalid_input", "render-views 需要 .blend 工程文件")
    tools = discover_tools()
    blender = _require_tool(tools, "blender", "Blender")
    resolution = max(256, min(1920, _parse_int(params.get("resolution"), 640)))
    samples = max(1, min(64, _parse_int(params.get("samples"), 8)))
    working_copy = _reserve_output(output_dir, f"{input_path.stem}_workcopy.blend")
    script_path = _reserve_output(output_dir, "render_views.py")
    shutil.copy2(input_path, working_copy)
    _write_text(script_path, _blender_render_script())
    command = [
        str(blender), "-b", str(working_copy), "--python", str(script_path), "--",
        str(output_dir), str(resolution), str(samples),
    ]
    plan = {
        "input": str(input_path), "working_copy": str(working_copy), "script": str(script_path),
        "resolution": resolution, "samples": samples,
        "views": ["front", "right", "back", "three_quarter", "top"],
    }
    plan_path = _write_json(_reserve_output(output_dir, "blender_render_plan.json"), plan)
    outputs = [str(working_copy), str(script_path), str(plan_path)]
    log_tail = ""
    if execute:
        result = _run_command(command, timeout=1800)
        log_path = _reserve_output(output_dir, "blender_render.log")
        _write_text(log_path, (result.get("stdout") or "") + "\n" + (result.get("stderr") or ""))
        outputs.append(str(log_path))
        _assert_success(result, "Blender 多角度渲染")
        rendered = sorted(str(path) for path in output_dir.glob("view_*.png"))
        if not rendered:
            raise WorkflowError("render_output_missing", "Blender 已退出但没有生成渲染图")
        outputs.extend(rendered)
        log_tail = (result.get("stdout") or "")[-400:]
    return {
        "ok": True, "status": "executed" if execute else "planned",
        "summary": f"Blender 多角度渲染{'完成' if execute else '预演'}：{len(plan['views'])} 个视角，{resolution}px，{samples} samples；只操作工程副本。",
        "outputs": outputs,
        "commands": [{"command_text": _command_text(command), "purpose": "后台多角度渲染"}],
        "details": {**plan, "log_excerpt": log_tail},
    }


def _action_dispatch(
    template_key: str,
    action: str,
    input_path: Path | None,
    output_dir: Path,
    params: dict[str, Any],
    execute: bool,
) -> dict[str, Any]:
    video_actions = {
        "probe": _action_probe,
        "rough-cut": _action_rough_cut,
        "auto-cut": _action_auto_cut,
        "lossless-cut": _action_lossless_cut,
        "refine-handoff": _action_refine_handoff,
    }
    subtitle_actions = {
        "extract-audio": _action_extract_audio,
        "transcribe": _action_transcribe,
        "validate": _action_validate_subtitle,
        "apply-glossary": _action_apply_glossary,
        "mux-subtitle": _action_mux_subtitle,
        "dub-plan": _action_dub_plan,
        "tts": _action_tts,
    }
    image_actions = {
        "inspect": _action_image_inspect,
        "convert": _action_image_convert,
        "remove-bg": _action_remove_bg,
        "upscale": _action_upscale,
    }
    blender_actions = {"inspect": _action_blender_inspect, "render-views": _action_blender_render_views}
    mapping = {
        "video_edit": video_actions,
        "subtitle_workflow": subtitle_actions,
        "image_post": image_actions,
        "blender_task": blender_actions,
    }
    handler = (mapping.get(template_key) or {}).get(action)
    if handler is None:
        raise WorkflowError("unsupported_action", f"模板 {template_key} 不支持动作：{action}")
    return handler(input_path, output_dir, params, execute)  # type: ignore[arg-type]


WORKFLOW_CATALOG: dict[str, list[dict[str, Any]]] = {
    "video_edit": [
        {"key": "probe", "label": "探测素材", "requires_input": True, "default_params": {}},
        {"key": "rough-cut", "label": "自动粗剪", "requires_input": True, "default_params": {"mode": "silence", "noise_db": -30, "min_silence": 1.0}},
        {"key": "auto-cut", "label": "auto-editor 智能粗剪", "requires_input": True, "default_params": {"edit": "audio", "margin": "0.2s", "smooth": "0.2s,0.1s", "export": ""}},
        {"key": "lossless-cut", "label": "无损切段", "requires_input": True, "default_params": {"start": "00:00:00", "end": "00:00:05"}},
        {"key": "refine-handoff", "label": "精剪交接", "requires_input": True, "default_params": {"rough_cut_path": "", "clips": ""}},
    ],
    "subtitle_workflow": [
        {"key": "extract-audio", "label": "提取音轨", "requires_input": True, "default_params": {}},
        {"key": "transcribe", "label": "转写字幕", "requires_input": True, "default_params": {"model_dir": "", "model_size": "small", "language": "zh", "allow_download": False}},
        {"key": "validate", "label": "检查字幕", "requires_input": True, "default_params": {"max_chars": 24}},
        {"key": "apply-glossary", "label": "术语校对", "requires_input": True, "default_params": {"glossary": ""}},
        {"key": "mux-subtitle", "label": "封装/烧录字幕", "requires_input": True, "default_params": {"subtitle_path": "", "mode": "soft"}},
        {"key": "dub-plan", "label": "整理配音稿", "requires_input": True, "default_params": {}},
        {"key": "tts", "label": "本机离线配音", "requires_input": True, "default_params": {"voice": "", "video_path": ""}},
    ],
    "image_post": [
        {"key": "inspect", "label": "检查图片", "requires_input": True, "default_params": {}},
        {"key": "convert", "label": "尺寸/格式转换", "requires_input": True, "default_params": {"format": "png", "width": "", "height": "", "fit": "keep", "quality": 90}},
        {"key": "remove-bg", "label": "rembg 去背景", "requires_input": True, "default_params": {"model": "u2netp", "alpha_matting": False, "post_process_mask": False}},
        {"key": "upscale", "label": "AI 放大（可选）", "requires_input": True, "default_params": {"scale": 2, "model_dir": "", "model_name": ""}},
    ],
    "blender_task": [
        {"key": "inspect", "label": "检查 Blender", "requires_input": False, "default_params": {}},
        {"key": "render-views", "label": "多角度渲染", "requires_input": True, "default_params": {"resolution": 640, "samples": 8}},
    ],
}


def local_workflow_specs(template_key: str) -> list[dict[str, Any]]:
    return [dict(item) for item in WORKFLOW_CATALOG.get(template_key, [])]


def execute_media_action(
    template_key: str,
    action: str,
    input_path: str | Path | None,
    output_dir: str | Path,
    *,
    params: dict[str, Any] | None = None,
    execute: bool = False,
) -> dict[str, Any]:
    template_key = str(template_key or "").strip()
    action = str(action or "").strip()
    specs = local_workflow_specs(template_key)
    spec = next((item for item in specs if item["key"] == action), None)
    if spec is None:
        raise WorkflowError("unsupported_action", f"模板 {template_key} 不支持动作：{action}")
    params = params if isinstance(params, dict) else {}
    out = _prepare_output_dir(output_dir)
    source = _resolve_input(input_path, required=bool(spec.get("requires_input")))
    result = _action_dispatch(template_key, action, source, out, params, bool(execute))
    result.setdefault("outputs", [])
    result.setdefault("commands", [])
    result.setdefault("warnings", [])
    result.setdefault("details", {})
    result["template_key"] = template_key
    result["action"] = action
    result["requested_execute"] = bool(execute)
    result["input_path"] = str(source) if source else ""
    result["output_dir"] = str(out)
    manifest = {
        "template_key": template_key,
        "action": action,
        "executed": bool(execute and result.get("status") == "executed"),
        "ok": bool(result.get("ok")),
        "input_path": result["input_path"],
        "output_dir": result["output_dir"],
        "summary": result.get("summary") or "",
        "outputs": result["outputs"],
        "warnings": result["warnings"],
        "details": result["details"],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    manifest_path = _reserve_output(out, f"{_safe_name(action)}_manifest.json")
    _write_json(manifest_path, manifest)
    result["outputs"].insert(0, str(manifest_path))
    return result


def action_catalog_for_api() -> dict[str, Any]:
    return {"templates": WORKFLOW_CATALOG, "tools": discover_tools()}
