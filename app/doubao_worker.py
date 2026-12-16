"""Real Doubao execution worker backed by Volcengine Ark Chat API."""

from __future__ import annotations

import json
import base64
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from .config import StoragePaths, get_storage_paths
from .db import now_iso, session
from .secrets import PROVIDER_DEFAULTS, load_secrets
from .services import (
    add_event,
    create_chat_message,
    get_role,
    get_task,
    list_active_rules,
    register_delivery,
)


DOUBAO_TIMEOUT_SECONDS = 75
DOUBAO_MAX_TOKENS = 1200
DOUBAO_VIDEO_POLL_SECONDS = 5
DOUBAO_VIDEO_POLL_TIMEOUT_SECONDS = 600

MODE_MODEL_FIELDS = {
    "chat": "chat_model",
    "image": "image_model",
    "video": "video_model",
}

MODE_MODEL_LABELS = {
    "chat": "文本/内容模型或接入点 ID",
    "image": "图像生成模型或接入点 ID",
    "video": "视频生成模型或接入点 ID",
}

VIDEO_HINTS = (
    "生成视频",
    "出视频",
    "制作视频",
    "做个视频",
    "做一个视频",
    "做一段视频",
    "图生视频",
    "文生视频",
    "视频生成",
    "视频片段",
    "seedance",
)

IMAGE_HINTS = (
    "生成图片",
    "生成图像",
    "图像生成",
    "出图",
    "做图",
    "做一张",
    "画一张",
    "生成头像",
    "头像重绘",
    "图标",
    "插画",
    "海报",
    "封面",
    "配图",
    "seedream",
)

ERROR_LABELS = {
    "free_quota_exhausted": "方舟免费额度可能已用完，free_only 已停止，不会自动改用付费额度",
    "quota_exhausted": "方舟额度不足或已用完，不会自动改用付费额度",
    "rate_limited": "方舟接口限流，请稍后重试",
    "auth_error": "方舟/豆包 API Key 无效或没有权限，请到设置页检查",
    "model_error": "方舟模型或接入点 ID 无效/未开通，请到设置页检查",
    "timeout": "调用方舟接口超时，任务已停止，可稍后重试",
    "network_error": "无法连接方舟接口，请检查网络或 Base URL",
    "provider_error": "方舟服务端返回错误，请稍后重试",
    "empty_response": "方舟模型返回了空内容",
    "internal_error": "媒体执行器内部错误",
    "api_error": "方舟 API 调用失败",
}


class DoubaoRunError(Exception):
    def __init__(self, error_type: str, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.message = message
        self.http_status = http_status


def get_doubao_runtime_config() -> dict[str, Any]:
    store = load_secrets()
    raw = store.get("doubao", {}) if isinstance(store.get("doubao"), dict) else {}
    defaults = PROVIDER_DEFAULTS["doubao"]
    return {
        "api_key": str(raw.get("api_key", "")).strip(),
        "base_url": str(raw.get("base_url") or defaults["base_url"]).strip().rstrip("/"),
        "chat_model": str(raw.get("chat_model", "")).strip(),
        "image_model": str(raw.get("image_model", "")).strip(),
        "video_model": str(raw.get("video_model", "")).strip(),
        "quota_mode": str(raw.get("quota_mode") or "free_only").strip() or "free_only",
    }


def validate_doubao_config(config: dict[str, Any] | None = None, mode: str = "chat") -> dict[str, Any]:
    config = config or get_doubao_runtime_config()
    if mode not in MODE_MODEL_FIELDS:
        mode = "chat"
    model_field = MODE_MODEL_FIELDS[mode]
    missing: list[str] = []
    if not config.get("api_key"):
        missing.append("API Key")
    if not config.get(model_field):
        missing.append(MODE_MODEL_LABELS[mode])
    if missing:
        raise ValueError("豆包执行器尚未配置完整：请到设置页填写 " + "、".join(missing))
    if not str(config.get("base_url", "")).startswith(("http://", "https://")):
        raise ValueError("豆包 Base URL 格式不正确，请到设置页检查")
    return config


def determine_doubao_mode(conn, task: dict[str, Any]) -> str:
    owner_key = str(task.get("owner_key") or "")
    if owner_key == "doubao":
        # 豆包岗位负责文案、创意、分镜和提示词，不直接调用图像/视频媒体模型。
        return "chat"
    if owner_key != "codex":
        return "chat"
    template_key = str(task.get("template_key") or "")
    if template_key == "image_generation":
        return "image"
    if template_key == "video_generation":
        return "video"
    texts = [str(task.get("title") or ""), str(task.get("description") or "")]
    for ref_id in _find_task_refs(str(task.get("description") or "")):
        if ref_id == task["id"]:
            continue
        referenced = get_task(conn, ref_id)
        if referenced and not referenced.get("deleted_at"):
            texts.extend([str(referenced.get("title") or ""), str(referenced.get("description") or "")])
    combined = "\n".join(texts).lower()
    if any(hint in combined for hint in VIDEO_HINTS):
        return "video"
    if any(hint in combined for hint in IMAGE_HINTS):
        return "image"
    return "chat"


def classify_doubao_error(status_code: int, body_text: str) -> str:
    low = (body_text or "").lower()
    if status_code in (401, 403) or any(
        token in low for token in ("invalid api key", "unauthorized", "authentication", "access denied")
    ):
        return "auth_error"
    if any(token in low for token in ("free quota", "免费额度", "免费配额", "free tier", "trial quota", "试用额度")):
        return "free_quota_exhausted"
    if any(
        token in low
        for token in (
            "insufficient_quota",
            "quota exceeded",
            "quota_exhausted",
            "余额不足",
            "欠费",
            "billing",
            "额度不足",
            "额度已用完",
            "配额不足",
            "配额已用完",
            "quota limit",
            "exceeded your quota",
        )
    ):
        return "quota_exhausted"
    if status_code == 429 or any(token in low for token in ("rate limit", "too many requests", "限流")):
        return "rate_limited"
    if status_code in (400, 404) and any(token in low for token in ("model", "endpoint", "接入点", "模型")):
        return "model_error"
    if status_code >= 500:
        return "provider_error"
    return "api_error"


def _sanitize(text: str, api_key: str = "") -> str:
    text = str(text or "")
    if api_key:
        text = text.replace(api_key, "***")
    text = re.sub(r"Bearer\s+[A-Za-z0-9._\-]+", "Bearer ***", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


def _extract_error_detail(raw: str) -> str:
    try:
        data = json.loads(raw)
        error = data.get("error") if isinstance(data, dict) else None
        if isinstance(error, dict):
            code = str(error.get("code") or error.get("type") or "").strip()
            message = str(error.get("message") or "").strip()
            detail = f"{code}: {message}" if code and message else (message or code)
            if detail:
                return detail[:800]
    except Exception:
        pass
    return str(raw or "无错误内容")[:800]


def _find_task_refs(text: str) -> list[int]:
    refs: list[int] = []
    for match in re.finditer(r"(?:任务\s*|#)(\d+)", text or ""):
        task_id = int(match.group(1))
        if task_id not in refs:
            refs.append(task_id)
    return refs[:3]


def build_doubao_messages(conn, task: dict[str, Any]) -> list[dict[str, str]]:
    role = get_role(conn, int(task["owner_role_id"])) if task.get("owner_role_id") else None
    role_name = role["name"] if role else (task.get("owner_name") or "豆包")
    role_title = role["role_title"] if role else "内容运营 / 图像与视频创作岗"
    role_summary = role["summary"] if role else "负责平台里的内容、图像和视频初稿。"
    system_prompt = "\n".join(
        [
            f"你是本地 AI 协作平台的{role_name}岗位（{role_title}）。你不是闲聊助手，只处理任务卡里的工作。",
            f"岗位职责：{role_summary}",
            "工作规则：",
            "1. 只输出对老板有用的工作结果：先给结论，再给具体方案/步骤/检查清单；不要寒暄。",
            "2. 有不确定的事实标“待核实”，不要编造；有风险或做不了的步骤明确说出来。",
            "3. 花钱、安装、删除、对外发送、合并发布、读取敏感文件等动作，只能提出建议并写“需老板批准”，不能假装已经执行。",
            "4. 如果任务是出图或视频，先给出可直接执行的提示词、分镜或方案，并说明必须由图像/视频模型实际生成；不要声称已经生成文件。",
            "5. 用简体中文、大白话，尽量具体，能直接照着做。",
        ]
    )
    combined_text = " ".join(
        str(task.get(key) or "")
        for key in ("title", "description", "output_format", "acceptance_criteria")
    ).lower()
    role_key = str(role["key"]) if role else ""
    if role_key in {"doubao", "codex"} and any(hint in combined_text for hint in IMAGE_HINTS):
        active_rules = list_active_rules(conn, scope="image")
        if active_rules:
            system_prompt += "\n\n【当前生效 SOP】\n" + "\n\n".join(
                str(item.get("content") or "").strip() for item in active_rules
            )
    parts = [
        f"【任务卡 #{task['id']}】{task['title']}",
        f"任务需求：\n{str(task.get('description') or '').strip()}",
        f"交付格式：{task.get('output_format') or '结论 + 具体成果/步骤 + 验收方式 + 未完成项'}",
        f"验收标准：{task.get('acceptance_criteria') or '可执行、可核对、未完成项明确标注'}",
    ]
    refs: list[str] = []
    for ref_id in _find_task_refs(str(task.get("description") or "")):
        if ref_id == task["id"]:
            continue
        referenced = get_task(conn, ref_id)
        if referenced and not referenced.get("deleted_at"):
            refs.append(
                f"- 任务 #{ref_id}《{referenced['title']}》：\n"
                f"{str(referenced.get('description') or '').strip()}\n"
                f"交付格式：{referenced.get('output_format') or '未填写'}\n"
                f"验收标准：{referenced.get('acceptance_criteria') or '未填写'}"
            )
    if refs:
        parts.append("【被引用的任务（请一起完成或给出可执行下一步）】\n" + "\n\n".join(refs))
    parts.append("请直接交付本次任务结果；不要输出与任务无关的闲聊。")
    return [{"role": "system", "content": system_prompt}, {"role": "user", "content": "\n\n".join(parts)}]


def build_media_prompt(conn, task: dict[str, Any]) -> str:
    description = str(task.get("description") or "").strip()
    explicit = re.search(r"提示词[：:]\s*(.+)", description, re.S)
    if explicit:
        prompt = explicit.group(1).strip()
    else:
        parts = [f"{task.get('title') or '创作任务'}：{description}"]
        for ref_id in _find_task_refs(description):
            if ref_id == task["id"]:
                continue
            referenced = get_task(conn, ref_id)
            if referenced and not referenced.get("deleted_at"):
                parts.append(f"参考任务《{referenced['title']}》：{str(referenced.get('description') or '').strip()}")
        if task.get("acceptance_criteria"):
            parts.append(f"交付要求：{task['acceptance_criteria']}")
        prompt = "\n".join(parts)
    return re.sub(r"\s+", " ", prompt).strip()[:800]


def _request_json(
    method: str,
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
    timeout: int = DOUBAO_TIMEOUT_SECONDS,
) -> tuple[int, str]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace") if exc.fp else str(exc)
        return int(exc.code), body
    except (socket.timeout, TimeoutError) as exc:
        raise DoubaoRunError("timeout", f"请求超过 {timeout} 秒") from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise DoubaoRunError("timeout", f"请求超过 {timeout} 秒") from exc
        raise DoubaoRunError("network_error", str(exc.reason)) from exc
    except Exception as exc:
        raise DoubaoRunError("network_error", str(exc)) from exc


def _post_chat(config: dict[str, Any], messages: list[dict[str, str]]) -> tuple[int, str]:
    payload = {
        "model": config["chat_model"],
        "messages": messages,
        "max_tokens": DOUBAO_MAX_TOKENS,
    }
    return _request_json("POST", config["base_url"] + "/chat/completions", config["api_key"], payload)


def _download_binary(url: str, max_bytes: int) -> bytes:
    try:
        with urllib.request.urlopen(url, timeout=90) as response:
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise DoubaoRunError("api_error", "生成文件过大，已停止下载")
                chunks.append(chunk)
            return b"".join(chunks)
    except DoubaoRunError:
        raise
    except Exception as exc:
        raise DoubaoRunError("network_error", f"下载生成文件失败：{exc}") from exc


def _parse_total_tokens(data: dict[str, Any]) -> int | None:
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return None
    total = usage.get("total_tokens")
    if total is None:
        total = (usage.get("completion_tokens") or 0) + (usage.get("prompt_tokens") or 0) or None
    try:
        return int(total) if total is not None else None
    except (TypeError, ValueError):
        return None


def _raise_for_status(status_code: int, raw: str) -> None:
    if status_code < 200 or status_code >= 300:
        raise DoubaoRunError(classify_doubao_error(status_code, raw), _extract_error_detail(raw), status_code)


def _generate_image(config: dict[str, Any], prompt: str, log_path: Path) -> tuple[bytes, str, int | None]:
    url = config["base_url"] + "/images/generations"
    payload = {
        "model": config["image_model"],
        "prompt": prompt,
        "size": "2K",
        "response_format": "url",
        "watermark": False,
    }
    status_code, raw = _request_json("POST", url, config["api_key"], payload, timeout=180)
    _append_log(log_path, [f"[{now_iso()}] IMAGE HTTP {status_code} response={_sanitize(raw, config['api_key'])[:2000]}"])
    _raise_for_status(status_code, raw)
    data = json.loads(raw)
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise DoubaoRunError("empty_response", "图片接口没有返回图片", status_code)
    first = items[0] if isinstance(items[0], dict) else {}
    image_url = str(first.get("url") or "").strip()
    if image_url:
        extension = ".png" if ".png" in image_url.lower().split("?")[0] else ".jpg"
        return _download_binary(image_url, 60 * 1024 * 1024), extension, _parse_total_tokens(data)
    b64 = str(first.get("b64_json") or "").strip()
    if b64:
        try:
            return base64.b64decode(b64), ".png", _parse_total_tokens(data)
        except Exception as exc:
            raise DoubaoRunError("api_error", f"图片 Base64 解码失败：{exc}", status_code) from exc
    raise DoubaoRunError("empty_response", "图片接口没有返回 url 或 b64_json", status_code)


def _generate_video(
    config: dict[str, Any], prompt: str, log_path: Path
) -> tuple[bytes, int | None, str]:
    create_url = config["base_url"] + "/contents/generations/tasks"
    payload = {
        "model": config["video_model"],
        "content": [{"type": "text", "text": prompt}],
        "resolution": "480p",
        "ratio": "16:9",
        "duration": 5,
        "watermark": False,
    }
    status_code, raw = _request_json("POST", create_url, config["api_key"], payload, timeout=120)
    _append_log(log_path, [f"[{now_iso()}] VIDEO CREATE HTTP {status_code} response={_sanitize(raw, config['api_key'])[:1200]}"])
    _raise_for_status(status_code, raw)
    created = json.loads(raw)
    provider_task_id = str(created.get("id") or "").strip()
    if not provider_task_id:
        raise DoubaoRunError("api_error", "视频接口没有返回任务 ID", status_code)
    poll_url = f"{create_url}/{provider_task_id}"
    deadline = time.monotonic() + DOUBAO_VIDEO_POLL_TIMEOUT_SECONDS
    last_status = "queued"
    while time.monotonic() < deadline:
        poll_status, poll_raw = _request_json("GET", poll_url, config["api_key"], timeout=60)
        _append_log(
            log_path,
            [f"[{now_iso()}] VIDEO POLL id={provider_task_id} HTTP {poll_status} response={_sanitize(poll_raw, config['api_key'])[:1200]}"],
        )
        _raise_for_status(poll_status, poll_raw)
        state = json.loads(poll_raw)
        last_status = str(state.get("status") or "unknown")
        if last_status == "succeeded":
            video_url = str((state.get("content") or {}).get("video_url") or "").strip()
            if not video_url:
                raise DoubaoRunError("empty_response", "视频任务成功但没有返回 video_url", poll_status)
            return _download_binary(video_url, 500 * 1024 * 1024), _parse_total_tokens(state), provider_task_id
        if last_status in {"failed", "cancelled", "canceled"}:
            error_text = json.dumps(state.get("error") or state, ensure_ascii=False)
            error_type = classify_doubao_error(400, error_text)
            raise DoubaoRunError(error_type, _extract_error_detail(error_text), poll_status)
        time.sleep(DOUBAO_VIDEO_POLL_SECONDS)
    raise DoubaoRunError("timeout", f"视频任务 {provider_task_id} 在 {DOUBAO_VIDEO_POLL_TIMEOUT_SECONDS} 秒内未完成（最后状态：{last_status}）")


def parse_doubao_response(raw: str) -> tuple[str, int | None]:
    data = json.loads(raw)
    choices = data.get("choices") or []
    content: Any = ""
    if choices:
        message = choices[0].get("message") or {}
        content = message.get("content") or ""
    if isinstance(content, list):
        pieces = []
        for part in content:
            if isinstance(part, dict):
                pieces.append(str(part.get("text") or part.get("content") or ""))
            else:
                pieces.append(str(part))
        content = "".join(pieces)
    usage = data.get("usage") or {}
    total_tokens = usage.get("total_tokens")
    if total_tokens is None:
        total_tokens = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0) or None
    return str(content).strip(), int(total_tokens) if total_tokens is not None else None


def _append_log(log_path: Path, lines: list[str]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line + "\n")


def _fail_run(
    paths: StoragePaths,
    task_id: int,
    run_id: int,
    error_type: str,
    message: str,
    http_status: int | None,
    duration_ms: int,
    api_key: str,
) -> None:
    friendly = ERROR_LABELS.get(error_type, "豆包执行失败")
    safe_message = _sanitize(message, api_key)[:800]
    with session(paths) as conn:
        conn.execute(
            "UPDATE runs SET status='failed', exit_code=?, error_type=?, error_message=?, duration_ms=?, finished_at=? WHERE id=?",
            (http_status, error_type, safe_message, duration_ms, now_iso(), run_id),
        )
        task = get_task(conn, task_id)
        if task is not None and not task.get("deleted_at"):
            actor = "Codex" if task.get("owner_key") == "codex" else "豆包"
            if task["status"] == "in_progress":
                conn.execute(
                    "UPDATE tasks SET status='failed', updated_at=? WHERE id=?",
                    (now_iso(), task_id),
                )
            add_event(conn, task_id, "平台调度", "doubao_failed", f"{friendly}：{safe_message}")
            create_chat_message(
                conn,
                content=f"{actor}执行任务卡 #{task_id} 失败：{friendly}。详情：{safe_message}",
                mentions=[],
                sender="平台调度",
                kind="task_failed",
                related_task_id=task_id,
                auto_detect_mentions=False,
            )
    log_path = paths.runs_dir / f"task_{task_id}_run_{run_id}.log"
    _append_log(log_path, [f"[{now_iso()}] FAILED type={error_type} http={http_status} duration_ms={duration_ms}", f"message: {safe_message}"])


def _run_doubao_task(
    paths: StoragePaths,
    task_id: int,
    run_id: int,
    config: dict[str, Any],
    mode: str = "chat",
) -> None:
    started = time.monotonic()
    log_path = paths.runs_dir / f"task_{task_id}_run_{run_id}.log"
    api_key = config["api_key"]
    model_key = MODE_MODEL_FIELDS.get(mode, "chat_model")
    model = str(config.get(model_key) or "")
    mode_labels = {"chat": "文字", "image": "图像", "video": "视频"}
    try:
        with session(paths) as conn:
            task = get_task(conn, task_id)
            if task is None or task.get("deleted_at"):
                raise DoubaoRunError("internal_error", "任务不存在或已进入回收站")
            owner_key = str(task.get("owner_key") or "doubao")
            actor = "Codex" if owner_key == "codex" else "豆包"
            artifact_prefix = "codex" if owner_key == "codex" else "doubao"
            messages = build_doubao_messages(conn, task) if mode == "chat" else None
            media_prompt = build_media_prompt(conn, task) if mode in {"image", "video"} else None
        _append_log(
            log_path,
            [
                f"[{now_iso()}] START task={task_id} run={run_id} mode={mode} model={model} base_url={config['base_url']} quota_mode={config['quota_mode']}",
            ],
        )
        paths.artifacts_dir.mkdir(parents=True, exist_ok=True)
        total_tokens: int | None = None
        if mode == "chat":
            status_code, raw = _post_chat(config, messages or [])
            _append_log(log_path, [f"[{now_iso()}] HTTP {status_code}", f"response: {_sanitize(raw, api_key)[:4000]}"])
            _raise_for_status(status_code, raw)
            try:
                content, total_tokens = parse_doubao_response(raw)
            except Exception as exc:
                raise DoubaoRunError("api_error", f"无法解析豆包返回：{exc}", status_code) from exc
            if not content:
                raise DoubaoRunError("empty_response", "豆包没有返回可用文本", status_code)
            duration_ms = int((time.monotonic() - started) * 1000)
            artifact_path = paths.artifacts_dir / f"task_{task_id}_{artifact_prefix}_run_{run_id}.md"
            artifact_text = (
                f"# {actor}执行结果\n\n"
                f"- 任务：#{task_id} {task['title']}\n"
                f"- 模型：{model}\n"
                f"- 完成时间：{now_iso()}\n"
                f"- 用时：{duration_ms / 1000:.2f} 秒\n"
                f"- tokens：{total_tokens if total_tokens is not None else '未知'}\n\n---\n\n{content}\n"
            )
            artifact_path.write_text(artifact_text, encoding="utf-8")
            chat_excerpt = content if len(content) <= 2000 else content[:2000].rstrip() + f"\n……（完整结果见任务卡 #{task_id}）"
            chat_text = f"任务卡 #{task_id} 已完成。\n\n{chat_excerpt}\n\n产物：{artifact_path}"
            artifact_kind = "doubao_output"
        elif mode == "image":
            image_bytes, extension, total_tokens = _generate_image(config, media_prompt or "", log_path)
            duration_ms = int((time.monotonic() - started) * 1000)
            artifact_path = paths.artifacts_dir / f"task_{task_id}_{artifact_prefix}_image_{run_id}{extension}"
            artifact_path.write_bytes(image_bytes)
            chat_text = (
                f"任务卡 #{task_id} 已完成，图片已生成。\n\n"
                f"- 模型：{model}\n- 文件：{artifact_path}\n- tokens：{total_tokens if total_tokens is not None else '未知'}"
            )
            artifact_kind = "doubao_image"
        elif mode == "video":
            video_bytes, total_tokens, provider_task_id = _generate_video(config, media_prompt or "", log_path)
            duration_ms = int((time.monotonic() - started) * 1000)
            artifact_path = paths.artifacts_dir / f"task_{task_id}_{artifact_prefix}_video_{run_id}.mp4"
            artifact_path.write_bytes(video_bytes)
            chat_text = (
                f"任务卡 #{task_id} 已完成，视频已生成。\n\n"
                f"- 模型：{model}\n- 文件：{artifact_path}\n- 规格：480p / 16:9 / 5s\n"
                f"- 方舟任务：{provider_task_id}\n- tokens：{total_tokens if total_tokens is not None else '未知'}"
            )
            artifact_kind = "doubao_video"
        else:
            raise DoubaoRunError("internal_error", f"不支持的豆包执行模式：{mode}")

        summary = f"{actor}已完成{mode_labels.get(mode, '')}任务（模型 {model}，用时 {duration_ms / 1000:.1f}s，tokens {total_tokens if total_tokens is not None else '未知'}）"
        with session(paths) as conn:
            conn.execute(
                "UPDATE runs SET status='succeeded', exit_code=0, total_tokens=?, duration_ms=?, error_type='', error_message='', finished_at=? WHERE id=?",
                (total_tokens, duration_ms, now_iso(), run_id),
            )
            register_delivery(
                conn,
                task_id,
                actor=actor,
                summary=summary,
                artifact_path=str(artifact_path),
                kind=artifact_kind,
            )
            create_chat_message(
                conn,
                content=chat_text,
                mentions=[],
                sender=actor,
                kind="task_delivery",
                related_task_id=task_id,
                auto_detect_mentions=False,
            )
        _append_log(log_path, [f"[{now_iso()}] SUCCEEDED milestones={mode} tokens={total_tokens} artifact={artifact_path}"])
    except DoubaoRunError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _fail_run(paths, task_id, run_id, exc.error_type, exc.message, exc.http_status, duration_ms, api_key)
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _fail_run(paths, task_id, run_id, "internal_error", str(exc), None, duration_ms, api_key)


def start_doubao_worker(paths: StoragePaths | None = None, task_id: int = 0) -> dict[str, Any]:
    paths = (paths or get_storage_paths()).ensure()
    with session(paths) as conn:
        task = get_task(conn, task_id)
        if task is None or task.get("deleted_at"):
            raise ValueError("任务不存在或已在回收站")
        owner_key = str(task.get("owner_key") or "")
        if owner_key not in {"doubao", "codex"}:
            raise ValueError("当前任务的主负责人不是豆包或 Codex")
        if task.get("status") != "in_progress":
            raise ValueError("只有“执行中”的任务才能启动执行器；请先确认派发并开始执行")
        active = conn.execute(
            "SELECT id FROM runs WHERE task_id = ? AND status IN ('queued', 'running') LIMIT 1",
            (task_id,),
        ).fetchone()
        if active is not None:
            raise ValueError("任务已经在运行中")
        mode = determine_doubao_mode(conn, task)
        if mode == "video":
            raise ValueError("视频生成已按要求停用，当前只支持文字和免费 Seedream 图像")
        if owner_key == "codex" and mode != "image":
            raise ValueError("Codex 的媒体任务请写明“生成图片/封面/头像”等图像需求；普通 Codex 任务不走方舟媒体执行器")
        if owner_key == "doubao" and mode != "chat":
            raise ValueError("豆包岗位只用免费文本模型出文案、图像创意和提示词")
        config = validate_doubao_config(mode=mode)
        model_key = MODE_MODEL_FIELDS[mode]
        model = str(config[model_key])
        adapter = f"doubao_{mode}"
        endpoint = {
            "chat": "/chat/completions",
            "image": "/images/generations",
            "video": "/contents/generations/tasks",
        }[mode]
        started_at = now_iso()
        cur = conn.execute(
            "INSERT INTO runs(task_id, adapter, command, model, status, started_at) VALUES(?, ?, ?, ?, 'running', ?)",
            (task_id, adapter, f"POST {config['base_url']}{endpoint}", model, started_at),
        )
        run_id = int(cur.lastrowid)
        log_path = paths.runs_dir / f"task_{task_id}_run_{run_id}.log"
        conn.execute("UPDATE runs SET log_path = ? WHERE id = ?", (str(log_path), run_id))
        mode_name = {"chat": "文字", "image": "图像", "video": "视频"}[mode]
        actor = "Codex" if owner_key == "codex" else "豆包"
        add_event(conn, task_id, "平台调度", "doubao_run_started", f"开始调用方舟{mode_name}模型 {model}（主负责人：{actor}）")
        create_chat_message(
            conn,
            content=f"开始执行任务卡 #{task_id}：{actor} 正在调用方舟{mode_name}模型 {model}…",
            mentions=[],
            sender="平台调度",
            kind="task_started",
            related_task_id=task_id,
            auto_detect_mentions=False,
        )
    thread = threading.Thread(
        target=_run_doubao_task,
        args=(paths, task_id, run_id, config, mode),
        daemon=True,
        name=f"doubao-task-{task_id}-run-{run_id}",
    )
    thread.start()
    return {"run_id": run_id, "task_id": task_id, "status": "running", "model": model, "mode": mode}
