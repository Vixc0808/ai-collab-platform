"""Direct team-channel conversations with each agent in its own identity."""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import get_storage_paths
from .db import session
from .doubao_worker import classify_doubao_error, get_doubao_runtime_config, validate_doubao_config
from .secrets import PROVIDER_DEFAULTS, load_secrets
from .services import (
    complete_chat_job,
    create_chat_job,
    dashboard_stats,
    fail_chat_job,
    get_chat_job,
    get_role_by_key,
    list_chat_messages,
    list_roles,
    list_tasks,
    mark_chat_job_running,
)


CHAT_MAX_TOKENS = 900
HTTP_TIMEOUT_SECONDS = 75
CLI_TIMEOUT_SECONDS = 90
CLAUDE_MAX_BUDGET_USD = "0.03"
OPENCODE_FREE_MODEL = "opencode/deepseek-v4.1-flash-free"
MAX_PROMPT_CHARS = 10000
MAX_REPLY_CHARS = 4000

ROLE_TONES = {
    "deepseek": "你说话冷静、清楚，擅长抓重点和换位思考；闲聊时也别端着。",
    "doubao": "你说话亲切、有画面感，适合鼓励、接梗和给创意；别油腻。",
    "opencode": "你像技术负责人，务实、直接、有条理，不摆架子。",
    "claude_code": "你像靠谱的研发同事，细致、温和、就事论事。",
    "codex": "你偏工程和动手，回复简洁实际，能聊天也能给可执行建议。",
    "platform_dispatcher": "你是本地任务板程序，不是大模型；诚实说明自己负责看板和调度，不冒充其他同事。",
}


@dataclass
class AgentReply:
    content: str
    model: str = ""
    total_tokens: int | None = None
    cost_usd: float | None = None


class AgentReplyError(Exception):
    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.message = message


def _decode_output(data: bytes | None) -> str:
    if not data:
        return ""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gb18030", "replace")


def _stored_secret_values() -> list[str]:
    store = load_secrets()
    values: list[str] = []
    for provider in ("deepseek", "doubao"):
        raw = store.get(provider)
        if isinstance(raw, dict):
            value = str(raw.get("api_key") or "").strip()
            if value:
                values.append(value)
    return values


def _sanitize_text(value: Any, extra_secrets: list[str] | None = None) -> str:
    text = str(value or "")
    secrets = list(extra_secrets or [])
    secrets.extend(_stored_secret_values())
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    text = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer ***", text, flags=re.I)
    text = re.sub(r"\b(?:sk|ark)-[A-Za-z0-9_-]{6,}\b", "***", text)
    return re.sub(r"\s+", " ", text).strip()


def _safe_detail(value: Any, limit: int = 180) -> str:
    return _sanitize_text(value)[:limit]


def _toml_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def _ensure_sandbox(role_key: str) -> Path:
    path = get_storage_paths().data_dir / "chat_sandboxes" / role_key
    path.mkdir(parents=True, exist_ok=True)
    return path


def _locate_cli(role_key: str) -> Path:
    appdata = Path(os.environ.get("APPDATA", ""))
    localappdata = Path(os.environ.get("LOCALAPPDATA", ""))
    if role_key == "claude_code":
        candidates = [
            appdata / "npm" / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe",
        ]
        command_names = ("claude.exe",)
    elif role_key == "opencode":
        candidates = [
            appdata / "npm" / "node_modules" / "opencode-ai" / "bin" / "opencode.exe",
        ]
        command_names = ("opencode.exe",)
    elif role_key == "codex":
        pattern = str(localappdata / "OpenAI" / "Codex" / "bin" / "*" / "codex.exe")
        discovered = [Path(item) for item in glob.glob(pattern)]
        discovered.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        candidates = discovered
        command_names = ("codex.exe",)
    else:
        return Path("")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    for name in command_names:
        found = shutil.which(name)
        if found:
            return Path(found)
    raise AgentReplyError("cli_missing", _describe_error("cli_missing"))


def _run_cli(
    args: list[str],
    *,
    cwd: Path,
    timeout: int = CLI_TIMEOUT_SECONDS,
    input_bytes: bytes | None = None,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    kwargs: dict[str, Any] = {
        "cwd": str(cwd),
        "env": env,
        "capture_output": True,
        "timeout": timeout,
        "check": False,
    }
    if input_bytes is not None:
        kwargs["input"] = input_bytes
    else:
        kwargs["stdin"] = subprocess.DEVNULL
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(args, **kwargs)
    except FileNotFoundError as exc:
        raise AgentReplyError("cli_missing", _describe_error("cli_missing")) from exc
    except subprocess.TimeoutExpired as exc:
        raise AgentReplyError("timeout", _describe_error("timeout")) from exc
    except OSError as exc:
        raise AgentReplyError("cli_error", _describe_error("cli_error", str(exc))) from exc


def _describe_error(error_type: str, detail: str = "", provider: str = "") -> str:
    base = {
        "not_configured": f"还没配置好 {provider or '模型'}，请到设置页检查",
        "auth_error": "登录或 API Key 无效，请检查配置",
        "free_quota_exhausted": "免费额度已用完，free_only 已停止，不会改用付费额度",
        "quota_exhausted": "额度或余额不足",
        "rate_limited": "请求太频繁，被限流了，稍后再试",
        "model_error": "模型或接入点不可用，请检查配置",
        "timeout": "等太久超时了",
        "network_error": "连不上模型服务，请检查网络",
        "empty_response": "模型返回了空内容",
        "cli_missing": "本机没找到对应的命令行程序",
        "cli_error": "命令行执行失败",
        "provider_error": "模型服务端出错",
        "api_error": "接口调用失败",
        "internal_error": "内部处理出错",
    }.get(error_type, "调用失败")
    clean = _safe_detail(detail)
    if clean and error_type not in {"timeout", "network_error"}:
        return f"{base}：{clean}"
    return base


def _classify_http_error(status_code: int, raw: str) -> str:
    low = (raw or "").lower()
    if status_code in (401, 403) or any(
        token in low for token in ("invalid api key", "unauthorized", "authentication", "access denied")
    ):
        return "auth_error"
    if any(token in low for token in ("free quota", "免费额度", "free tier", "trial quota", "试用额度")):
        return "free_quota_exhausted"
    if status_code == 402 or any(
        token in low
        for token in (
            "insufficient_quota",
            "insufficient balance",
            "quota exceeded",
            "quota_exhausted",
            "余额不足",
            "欠费",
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


def _extract_error_detail(raw: str) -> str:
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            error = data.get("error")
            if isinstance(error, dict):
                code = str(error.get("code") or error.get("type") or "").strip()
                message = str(error.get("message") or "").strip()
                text = f"{code}: {message}" if code and message else (message or code)
                if text:
                    return text
            if data.get("message"):
                return str(data["message"])
    except Exception:
        pass
    return str(raw or "")


def _request_json(
    method: str,
    url: str,
    api_key: str,
    payload: dict[str, Any] | None = None,
    timeout: int = HTTP_TIMEOUT_SECONDS,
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
        raise AgentReplyError("timeout", _describe_error("timeout")) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, (socket.timeout, TimeoutError)):
            raise AgentReplyError("timeout", _describe_error("timeout")) from exc
        raise AgentReplyError("network_error", _describe_error("network_error", str(exc.reason))) from exc
    except Exception as exc:
        raise AgentReplyError("network_error", _describe_error("network_error", str(exc))) from exc


def _parse_chat_completion(raw: str, fallback_model: str) -> AgentReply:
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise AgentReplyError("api_error", _describe_error("api_error", f"返回内容不是 JSON：{exc}")) from exc
    choices = data.get("choices") if isinstance(data, dict) else None
    content: Any = ""
    if isinstance(choices, list) and choices:
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message") if isinstance(first.get("message"), dict) else {}
        content = message.get("content") or ""
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                parts.append(str(item.get("text") or item.get("content") or ""))
            else:
                parts.append(str(item))
        content = "".join(parts)
    text = str(content).strip()
    if not text:
        raise AgentReplyError("empty_response", _describe_error("empty_response"))
    usage = data.get("usage") if isinstance(data, dict) else {}
    tokens: int | None = None
    if isinstance(usage, dict):
        raw_total = usage.get("total_tokens")
        if raw_total is None:
            raw_total = (usage.get("prompt_tokens") or 0) + (usage.get("completion_tokens") or 0)
        try:
            tokens = int(raw_total) if raw_total is not None else None
        except (TypeError, ValueError):
            tokens = None
    model = str(data.get("model") or fallback_model) if isinstance(data, dict) else fallback_model
    return AgentReply(content=text[:MAX_REPLY_CHARS], model=model, total_tokens=tokens)


def _strip_role_mentions(content: str, roles: list[dict[str, Any]]) -> str:
    text = str(content or "")
    for role in sorted(roles, key=lambda item: len(item["name"]), reverse=True):
        text = re.sub("@" + re.escape(role["name"]), " ", text, flags=re.IGNORECASE)
    text = re.sub(r"@所有人", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def build_platform_reply(conn, content: str) -> str:
    roles = list_roles(conn)
    plain = _strip_role_mentions(content, roles)
    low = plain.lower()
    if not plain:
        return "我在。"
    if len(plain) <= 28 and re.search(r"^(你好|嗨|hi|hello|在吗|在不在|早上好|下午好|晚上好)", low):
        return "在，我在。想聊两句，还是想看现在的任务进度？"
    if re.search(r"谢谢|辛苦了|感谢", plain):
        return "不客气，有事再叫我。"
    if re.search(r"你是谁|介绍一下|你负责什么", plain):
        return "我是平台调度，负责这台电脑上的任务板和流转。我不会替其他同事说话。"
    if re.search(r"任务|进度|看板|状态|安排|优先级|下一步|待办|先做|做到哪|多少", plain):
        stats = dashboard_stats(conn)
        tasks = list_tasks(conn, 50)
        active = [
            task for task in tasks
            if task.get("status") not in {"archived", "rejected", "cancelled"}
        ]
        if not active:
            return f"看板上现在有 {stats['total_tasks']} 个任务，没有正在推进的。"
        lines = [
            f"看板上有 {stats['total_tasks']} 个任务，{stats['active_tasks']} 个在推进，{stats['pending_boss']} 个等你拍板。"
        ]
        for task in active[:3]:
            owner = task.get("owner_name") or "未分配"
            lines.append(f"· #{task['id']} {task['title']}（{owner} · {task['status_label']}）")
        return "\n".join(lines)
    if re.search(r"怎么|如何|在哪|派活|建任务|转任务", plain):
        return "直接 @ 同事就是聊天；要落成正式任务，点那条消息下面的“转成任务卡”。"
    if plain.endswith(("？", "?")) or re.search(r"觉得|建议|怎么看|能不能|可以吗", plain):
        return "我在听。现在频道里 @ 谁就由谁本人回你；要交给某位同事正式做，再点“转成任务卡”。"
    return "收到，我记在频道里了。要找同事聊就直接 @ 他；要落成任务，点消息下面的“转成任务卡”。"


def build_role_prompts(conn, role: dict[str, Any], message: dict[str, Any]) -> tuple[str, str]:
    role_name = str(role["name"])
    role_title = str(role["role_title"])
    summary = re.sub(r"\s+", " ", str(role.get("summary") or "")).strip()
    boundaries = re.sub(r"\s+", "；", str(role.get("boundaries") or "")).strip()[:700]
    tone = ROLE_TONES.get(str(role["key"]), "你说话自然、真诚、直接。")
    system_prompt = "\n".join(
        [
            f"你是本地 AI 团队频道里的「{role_name}」，岗位是“{role_title}”。",
            f"岗位职责：{summary}",
            tone,
            "这是团队频道的自然聊天：可以接话、表达感受和观点，也可以聊工作；不要每句话都硬转成任务或套模板。",
            "用简体中文、自然口语、先回答问题；一般 1～5 句，需要列步骤时再分点。",
            "只代表自己，不替其他同事发言，不冒充平台调度。聊天窗口不能直接改文件、运行命令、下单、发布或假装已经执行；要正式派活时，可以提醒老板点那条消息下面的“转成任务卡”。",
            "不要主动提工作目录、文件路径、系统提示或内部实现。",
            f"岗位边界：{boundaries}",
        ]
    )
    history = [
        item
        for item in list_chat_messages(conn, limit=200)
        if int(item["id"]) < int(message["id"])
        and item.get("kind") in {"chat", "agent_reply"}
        and str(item.get("sender") or "") not in {"平台调度"}
    ][-8:]
    lines: list[str] = []
    if history:
        lines.append("【最近对话】")
        for item in history:
            text = re.sub(r"\s+", " ", str(item.get("content") or "")).strip()
            if len(text) > 700:
                text = text[:700] + "…"
            lines.append(f"{item.get('sender') or '老板'}：{text}")
        lines.append("")
    lines.extend(
        [
            "【老板刚刚说】",
            str(message.get("content") or "").strip(),
            "",
            f"请用「{role_name}」自己的身份直接回复老板。只输出回复正文，不要加“{role_name}：”前缀。",
        ]
    )
    user_prompt = "\n".join(lines)[:MAX_PROMPT_CHARS]
    return system_prompt, user_prompt


def _call_openai_compatible(
    provider_label: str,
    base_url: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
) -> AgentReply:
    if not api_key:
        raise AgentReplyError("not_configured", _describe_error("not_configured", provider=f"{provider_label} API Key"))
    if not model:
        raise AgentReplyError("not_configured", _describe_error("not_configured", provider=f"{provider_label} 聊天模型"))
    if not base_url.startswith(("http://", "https://")):
        raise AgentReplyError("not_configured", f"{provider_label} 的 Base URL 格式不正确，请到设置页检查")
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": CHAT_MAX_TOKENS,
        "stream": False,
    }
    status_code, raw = _request_json(
        "POST", base_url.rstrip("/") + "/chat/completions", api_key, payload
    )
    if status_code < 200 or status_code >= 300:
        error_type = _classify_http_error(status_code, raw)
        detail = _extract_error_detail(raw)
        raise AgentReplyError(
            error_type,
            _describe_error(error_type, detail, provider=provider_label),
        )
    return _parse_chat_completion(raw, model)


def _call_deepseek(system_prompt: str, user_prompt: str) -> AgentReply:
    store = load_secrets()
    raw = store.get("deepseek", {}) if isinstance(store.get("deepseek"), dict) else {}
    defaults = PROVIDER_DEFAULTS["deepseek"]
    api_key = str(raw.get("api_key") or "").strip()
    model = str(raw.get("chat_model") or raw.get("reasoner_model") or "").strip()
    base_url = str(raw.get("base_url") or defaults["base_url"]).strip().rstrip("/")
    return _call_openai_compatible("DeepSeek", base_url, api_key, model, system_prompt, user_prompt)


def _call_doubao(system_prompt: str, user_prompt: str) -> AgentReply:
    config = get_doubao_runtime_config()
    try:
        validate_doubao_config(config, mode="chat")
    except ValueError as exc:
        message = str(exc).replace("豆包执行器尚未配置完整：", "").strip()
        raise AgentReplyError("not_configured", message) from exc
    try:
        return _call_openai_compatible(
            "豆包",
            str(config["base_url"]),
            str(config["api_key"]),
            str(config["chat_model"]),
            system_prompt,
            user_prompt,
        )
    except AgentReplyError as exc:
        if config.get("quota_mode") == "free_only" and exc.error_type == "quota_exhausted":
            raise AgentReplyError(
                "free_quota_exhausted",
                _describe_error("free_quota_exhausted"),
            ) from exc
        raise


def _classify_cli_text(text: str) -> str:
    low = (text or "").lower()
    if any(
        token in low
        for token in ("not logged in", "login required", "unauthorized", "invalid api key", "authentication")
    ):
        return "auth_error"
    if "free quota" in low or "免费额度" in low:
        return "free_quota_exhausted"
    if any(token in low for token in ("quota", "insufficient balance", "额度", "余额不足")):
        return "quota_exhausted"
    if any(token in low for token in ("rate limit", "too many requests", "限流")):
        return "rate_limited"
    if "timed out" in low or "timeout" in low:
        return "timeout"
    if "model" in low and any(token in low for token in ("not found", "invalid", "unsupported")):
        return "model_error"
    return "cli_error"


def _raise_cli_failure(completed: subprocess.CompletedProcess[bytes]) -> None:
    stderr = _decode_output(completed.stderr).strip()
    stdout = _decode_output(completed.stdout).strip()
    combined = stderr or stdout or f"退出码 {completed.returncode}"
    error_type = _classify_cli_text(stderr + "\n" + stdout)
    detail = _safe_detail(stderr or stdout or f"退出码 {completed.returncode}", 200)
    raise AgentReplyError(error_type, _describe_error(error_type, detail))


def _parse_json_object(output: str) -> dict[str, Any] | None:
    text = output.strip()
    if not text:
        return None
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except Exception:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
            if isinstance(value, dict):
                return value
        except Exception:
            continue
    return None


def _compose_prompt(system_prompt: str, user_prompt: str) -> str:
    return (system_prompt + "\n\n" + user_prompt).strip()[:MAX_PROMPT_CHARS]


def _call_claude(system_prompt: str, user_prompt: str) -> AgentReply:
    exe = _locate_cli("claude_code")
    sandbox = _ensure_sandbox("claude_code")
    prompt = _compose_prompt(system_prompt, user_prompt)
    args = [
        str(exe),
        "-p",
        prompt,
        "--model",
        "haiku",
        "--tools",
        "",
        "--safe-mode",
        "--no-session-persistence",
        "--permission-prompts",
        "none",
        "--max-budget-usd",
        CLAUDE_MAX_BUDGET_USD,
        "--effort",
        "low",
        "--output-format",
        "json",
    ]
    completed = _run_cli(args, cwd=sandbox)
    stdout = _decode_output(completed.stdout)
    if completed.returncode != 0:
        _raise_cli_failure(completed)
    data = _parse_json_object(stdout)
    if data is None:
        _raise_cli_failure(completed)
    result = str(data.get("result") or "").strip()
    if data.get("is_error"):
        error_type = _classify_cli_text(result or stdout)
        raise AgentReplyError(error_type, _describe_error(error_type, result or stdout))
    if not result:
        raise AgentReplyError("empty_response", _describe_error("empty_response"))
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    tokens: int | None = None
    if usage:
        raw_total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
        tokens = int(raw_total) if raw_total else None
    cost_value = data.get("total_cost_usd")
    cost: float | None = None
    if isinstance(cost_value, (int, float)):
        cost = float(cost_value)
    model_usage = data.get("modelUsage") if isinstance(data.get("modelUsage"), dict) else {}
    model = next(iter(model_usage.keys()), "claude-haiku")
    return AgentReply(content=result[:MAX_REPLY_CHARS], model=str(model), total_tokens=tokens, cost_usd=cost)


def _call_codex(system_prompt: str, user_prompt: str) -> AgentReply:
    exe = _locate_cli("codex")
    sandbox = _ensure_sandbox("codex")
    store = load_secrets()
    raw = store.get("deepseek", {}) if isinstance(store.get("deepseek"), dict) else {}
    api_key = str(raw.get("api_key") or "").strip()
    base_url = str(raw.get("base_url") or PROVIDER_DEFAULTS["deepseek"]["base_url"]).strip().rstrip("/")
    model = str(raw.get("chat_model") or raw.get("reasoner_model") or "deepseek-flash").strip()
    if not api_key:
        raise AgentReplyError(
            "not_configured",
            _describe_error("not_configured", "缺少 DeepSeek API Key", "Codex"),
        )
    env = dict(os.environ)
    env["DEEPSEEK_API_KEY"] = api_key
    prompt = _compose_prompt(system_prompt, user_prompt)
    args = [
        str(exe),
        "exec",
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--ignore-rules",
        "-c",
        'approval_policy="never"',
        "-c",
        'model_reasoning_effort="low"',
        "-c",
        'model_provider="deepseek"',
        "-c",
        "model=" + _toml_string(model),
        "-c",
        'model_providers.deepseek.name="DeepSeek"',
        "-c",
        "model_providers.deepseek.base_url=" + _toml_string(base_url),
        "-c",
        'model_providers.deepseek.wire_api="responses"',
        "-c",
        'model_providers.deepseek.env_key="DEEPSEEK_API_KEY"',
        "--sandbox",
        "read-only",
        "-C",
        str(sandbox),
        "--color",
        "never",
        "--json",
        "-",
    ]
    completed = _run_cli(args, cwd=sandbox, input_bytes=prompt.encode("utf-8"), env=env)
    stdout = _decode_output(completed.stdout)
    texts: list[str] = []
    tokens: int | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if event.get("type") == "item.completed":
            item = event.get("item") if isinstance(event.get("item"), dict) else {}
            if item.get("type") == "agent_message" and item.get("text"):
                texts.append(str(item["text"]).strip())
        elif event.get("type") == "turn.completed":
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            total = (usage.get("input_tokens") or 0) + (usage.get("output_tokens") or 0)
            tokens = int(total) if total else tokens
    result = "\n".join(text for text in texts if text).strip()
    if not result:
        if completed.returncode != 0:
            _raise_cli_failure(completed)
        raise AgentReplyError("empty_response", _describe_error("empty_response"))
    return AgentReply(
        content=result[:MAX_REPLY_CHARS],
        model=f"Codex CLI / {model}",
        total_tokens=tokens,
    )


def _call_opencode(system_prompt: str, user_prompt: str) -> AgentReply:
    exe = _locate_cli("opencode")
    sandbox = _ensure_sandbox("opencode")
    prompt = _compose_prompt(system_prompt, user_prompt)
    args = [
        str(exe),
        "run",
        "--pure",
        "--agent",
        "plan",
        "--model",
        OPENCODE_FREE_MODEL,
        "--format",
        "json",
        "--dir",
        str(sandbox),
        prompt,
    ]
    completed = _run_cli(args, cwd=sandbox)
    stdout = _decode_output(completed.stdout)
    if completed.returncode != 0:
        _raise_cli_failure(completed)
    texts: list[str] = []
    tokens: int | None = None
    cost: float | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            event = json.loads(line)
        except Exception:
            continue
        if event.get("type") == "text":
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            text = str(part.get("text") or "").strip()
            if text and (not texts or texts[-1] != text):
                texts.append(text)
        elif event.get("type") == "step_finish":
            part = event.get("part") if isinstance(event.get("part"), dict) else {}
            usage = part.get("tokens") if isinstance(part.get("tokens"), dict) else {}
            if usage.get("total") is not None:
                try:
                    tokens = int(usage["total"])
                except (TypeError, ValueError):
                    pass
            if isinstance(part.get("cost"), (int, float)):
                cost = float(part["cost"])
    result = "".join(texts).strip()
    if not result:
        if completed.returncode != 0:
            _raise_cli_failure(completed)
        raise AgentReplyError("empty_response", _describe_error("empty_response"))
    return AgentReply(
        content=result[:MAX_REPLY_CHARS],
        model=OPENCODE_FREE_MODEL,
        total_tokens=tokens,
        cost_usd=cost,
    )


def _call_role_agent(role: dict[str, Any], system_prompt: str, user_prompt: str) -> AgentReply:
    key = str(role["key"])
    if key == "deepseek":
        return _call_deepseek(system_prompt, user_prompt)
    if key == "doubao":
        return _call_doubao(system_prompt, user_prompt)
    if key == "claude_code":
        return _call_claude(system_prompt, user_prompt)
    if key == "codex":
        return _call_codex(system_prompt, user_prompt)
    if key == "opencode":
        return _call_opencode(system_prompt, user_prompt)
    raise AgentReplyError("internal_error", _describe_error("internal_error", f"未知岗位：{key}"))


def schedule_agent_replies(
    paths,
    message_id: int,
    *,
    start_async: bool = True,
) -> list[dict[str, Any]]:
    """Create one reply job per mentioned role and optionally start worker threads."""
    jobs_to_start: list[dict[str, Any]] = []
    with session(paths) as conn:
        message = conn.execute(
            "SELECT * FROM chat_messages WHERE id = ?", (message_id,)
        ).fetchone()
        if message is None or message["kind"] != "chat":
            return []
        roles = list_roles(conn)
        if str(message["sender"]) in {role["name"] for role in roles} | {"平台调度"}:
            return []
        mention_rows = conn.execute(
            """
            SELECT r.*
            FROM chat_message_mentions mm
            JOIN roles r ON r.key = mm.role_key
            WHERE mm.message_id = ?
            ORDER BY r.sort_order ASC
            """,
            (message_id,),
        ).fetchall()
        jobs: list[dict[str, Any]] = []
        for row in mention_rows:
            role = dict(row)
            existing = conn.execute(
                "SELECT id FROM chat_agent_jobs WHERE message_id = ? AND role_key = ?",
                (message_id, role["key"]),
            ).fetchone()
            job = create_chat_job(conn, message_id, role)
            jobs.append(job)
            if existing is None and job["status"] == "queued":
                jobs_to_start.append(job)
    if start_async:
        for job in jobs_to_start:
            thread = threading.Thread(
                target=process_chat_job,
                args=(paths, int(job["id"])),
                daemon=True,
                name=f"chat-agent-{job['role_key']}-{job['id']}",
            )
            thread.start()
    return jobs


def process_chat_job(paths, job_id: int) -> None:
    """Execute one queued reply job and persist either the reply or a system notice."""
    started = time.monotonic()
    with session(paths) as conn:
        job = get_chat_job(conn, job_id)
        if job is None or job["status"] not in ("queued", "running"):
            return
        mark_chat_job_running(conn, job_id)
        message_row = conn.execute(
            "SELECT * FROM chat_messages WHERE id = ?", (job["message_id"],)
        ).fetchone()
        role = get_role_by_key(conn, str(job["role_key"]))
        message = dict(message_row) if message_row is not None else None
        role_dict = dict(role) if role is not None else None
        prompts: tuple[str, str] | None = None
        if message is not None and role_dict is not None:
            prompts = build_role_prompts(conn, role_dict, message)

    if message is None or role_dict is None or prompts is None:
        duration_ms = int((time.monotonic() - started) * 1000)
        with session(paths) as conn:
            fail_chat_job(
                conn,
                job_id,
                "internal_error",
                "对应的消息或岗位不存在",
                duration_ms=duration_ms,
            )
        return

    try:
        if role_dict["key"] == "platform_dispatcher":
            with session(paths) as conn:
                text = build_platform_reply(conn, str(message.get("content") or ""))
            reply = AgentReply(content=text, model="local")
        else:
            system_prompt, user_prompt = prompts
            reply = _call_role_agent(role_dict, system_prompt, user_prompt)
        content = str(reply.content or "").strip()
        if not content:
            raise AgentReplyError("empty_response", _describe_error("empty_response"))
        duration_ms = int((time.monotonic() - started) * 1000)
        with session(paths) as conn:
            complete_chat_job(
                conn,
                job_id,
                content=content[:MAX_REPLY_CHARS],
                model=reply.model,
                total_tokens=reply.total_tokens,
                cost_usd=reply.cost_usd,
                duration_ms=duration_ms,
            )
    except AgentReplyError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        with session(paths) as conn:
            fail_chat_job(
                conn,
                job_id,
                exc.error_type,
                exc.message,
                duration_ms=duration_ms,
            )
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        with session(paths) as conn:
            fail_chat_job(
                conn,
                job_id,
                "internal_error",
                _describe_error("internal_error", _safe_detail(str(exc))),
                duration_ms=duration_ms,
            )
