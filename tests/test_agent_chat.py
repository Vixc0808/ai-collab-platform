from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import app.chat_agents as chat_agents
from app.chat_agents import (
    AgentReply,
    AgentReplyError,
    _call_claude,
    _call_codex,
    _call_doubao,
    _call_opencode,
    process_chat_job,
    schedule_agent_replies,
)
from app.db import init_storage, session
from app.secrets import update_settings
from app.services import (
    create_task,
    get_chat_job,
    handle_team_message,
    list_chat_jobs,
    list_chat_messages,
    list_roles,
)


class MockModelHandler(BaseHTTPRequestHandler):
    status = 200
    payload: dict = {}
    requests: list[dict] = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}
        type(self).requests.append(
            {
                "path": self.path,
                "authorization": self.headers.get("Authorization"),
                "body": body,
            }
        )
        data = json.dumps(type(self).payload, ensure_ascii=False).encode("utf-8")
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        return


class AgentChatTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("AI_COLLAB_DATA_DIR")
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()
        self._old_provider = os.environ.get("DEEPSEEK_API_KEY")
        MockModelHandler.status = 200
        MockModelHandler.payload = {}
        MockModelHandler.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockModelHandler)
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        if self._old_env is None:
            os.environ.pop("AI_COLLAB_DATA_DIR", None)
        else:
            os.environ["AI_COLLAB_DATA_DIR"] = self._old_env
        if self._old_provider is None:
            os.environ.pop("DEEPSEEK_API_KEY", None)
        else:
            os.environ["DEEPSEEK_API_KEY"] = self._old_provider
        self._tmp.cleanup()

    def _message(self, content: str, mentions: list[str] | None = None) -> dict:
        with session() as conn:
            return handle_team_message(conn, content, mentions=mentions)["message"]

    def test_schedule_creates_one_job_per_mentioned_role_and_no_duplicates(self) -> None:
        message = self._message("@豆包 陪我聊两句", ["doubao"])
        with session() as conn:
            jobs = schedule_agent_replies(
                chat_agents.get_storage_paths(), message["id"], start_async=False
            )
            self.assertEqual(["doubao"], [job["role_key"] for job in jobs])
            self.assertEqual("豆包", jobs[0]["role_name"])
            self.assertEqual("queued", jobs[0]["status"])
            repeated = schedule_agent_replies(
                chat_agents.get_storage_paths(), message["id"], start_async=False
            )
            self.assertEqual([jobs[0]["id"]], [job["id"] for job in repeated])
            self.assertEqual(1, len(list_chat_jobs(conn, active_only=True)))

    def test_mention_all_schedules_all_six_roles(self) -> None:
        message = self._message("@所有人 都在吗", ["all"])
        jobs = schedule_agent_replies(
            chat_agents.get_storage_paths(), message["id"], start_async=False
        )
        self.assertEqual(
            ["平台调度", "DeepSeek", "豆包", "opencode", "Claude Code", "Codex"],
            [job["role_name"] for job in jobs],
        )

    def test_plain_or_agent_message_never_schedules_replies(self) -> None:
        plain = self._message("今天先不派活")
        self.assertEqual(
            [],
            schedule_agent_replies(
                chat_agents.get_storage_paths(), plain["id"], start_async=False
            ),
        )
        reply = self._message("@DeepSeek 你好", ["deepseek"])
        with session() as conn:
            self.assertEqual(1, len(schedule_agent_replies(
                chat_agents.get_storage_paths(), reply["id"], start_async=False
            )))
        with session() as conn:
            first_job = list_chat_jobs(conn, active_only=True)[0]
        with patch("app.chat_agents._call_role_agent", return_value=AgentReply("你好", "mock")):
            process_chat_job(chat_agents.get_storage_paths(), first_job["id"])
        with session() as conn:
            messages = list_chat_messages(conn)
            agent_message = next(item for item in messages if item["sender"] == "DeepSeek")
        self.assertEqual(
            [],
            schedule_agent_replies(
                chat_agents.get_storage_paths(), agent_message["id"], start_async=False
            ),
        )

    def test_process_success_posts_as_agent_without_new_mentions(self) -> None:
        message = self._message("@DeepSeek 聊聊这个想法", ["deepseek"])
        jobs = schedule_agent_replies(
            chat_agents.get_storage_paths(), message["id"], start_async=False
        )
        with patch(
            "app.chat_agents._call_role_agent",
            return_value=AgentReply("我觉得可以先做最小版本。", "deepseek-flash", 123, 0.0),
        ):
            process_chat_job(chat_agents.get_storage_paths(), jobs[0]["id"])
        with session() as conn:
            job = get_chat_job(conn, jobs[0]["id"])
            messages = list_chat_messages(conn)
        self.assertEqual("succeeded", job["status"])
        self.assertEqual("deepseek-flash", job["model"])
        self.assertEqual(123, job["total_tokens"])
        reply = next(item for item in messages if item["sender"] == "DeepSeek")
        self.assertEqual("agent_reply", reply["kind"])
        self.assertEqual([], reply["mentions"])
        self.assertIn("最小版本", reply["content"])

    def test_process_failure_posts_platform_notice_and_does_not_impersonate(self) -> None:
        message = self._message("@Codex 你在吗", ["codex"])
        jobs = schedule_agent_replies(
            chat_agents.get_storage_paths(), message["id"], start_async=False
        )
        with patch(
            "app.chat_agents._call_role_agent",
            side_effect=AgentReplyError("cli_error", "命令行执行失败"),
        ):
            process_chat_job(chat_agents.get_storage_paths(), jobs[0]["id"])
        with session() as conn:
            job = get_chat_job(conn, jobs[0]["id"])
            messages = list_chat_messages(conn)
        self.assertEqual("failed", job["status"])
        self.assertEqual("cli_error", job["error_type"])
        self.assertFalse(any(item["sender"] == "Codex" for item in messages))
        notice = next(item for item in messages if item["kind"] == "agent_error")
        self.assertEqual("平台调度", notice["sender"])
        self.assertIn("Codex 暂时没能回复", notice["content"])

    def test_platform_dispatcher_reads_live_board(self) -> None:
        with session() as conn:
            roles = {role["key"]: role for role in list_roles(conn)}
            create_task(
                conn,
                {
                    "title": "整理频道对话",
                    "description": "把团队聊天整理成任务",
                    "owner_role_id": roles["deepseek"]["id"],
                },
            )
        message = self._message("@平台调度 现在看板什么情况", ["platform_dispatcher"])
        jobs = schedule_agent_replies(
            chat_agents.get_storage_paths(), message["id"], start_async=False
        )
        process_chat_job(chat_agents.get_storage_paths(), jobs[0]["id"])
        with session() as conn:
            replies = [m for m in list_chat_messages(conn) if m["sender"] == "平台调度"]
        self.assertEqual(1, len(replies))
        self.assertIn("1 个任务", replies[0]["content"])
        self.assertIn("整理频道对话", replies[0]["content"])

    def test_deepseek_uses_configured_api_and_returns_tokens(self) -> None:
        update_settings(
            {
                "deepseek": {
                    "api_key": "sk-test-secret",
                    "base_url": self.base_url,
                    "chat_model": "deepseek-flash",
                }
            }
        )
        MockModelHandler.payload = {
            "model": "deepseek-flash",
            "choices": [{"message": {"content": "DeepSeek本人回复"}}],
            "usage": {"total_tokens": 88},
        }
        reply = chat_agents._call_deepseek("系统身份", "老板问好")
        self.assertEqual("DeepSeek本人回复", reply.content)
        self.assertEqual(88, reply.total_tokens)
        request = MockModelHandler.requests[0]
        self.assertEqual("/chat/completions", request["path"])
        self.assertEqual("Bearer sk-test-secret", request["authorization"])
        self.assertEqual("deepseek-flash", request["body"]["model"])

    def test_doubao_free_only_quota_error_does_not_retry(self) -> None:
        update_settings(
            {
                "doubao": {
                    "api_key": "ark-test-secret",
                    "base_url": self.base_url,
                    "chat_model": "doubao-text",
                    "quota_mode": "free_only",
                }
            }
        )
        MockModelHandler.status = 429
        MockModelHandler.payload = {
            "error": {"code": "QuotaExceeded", "message": "Your free quota has been exhausted"}
        }
        with self.assertRaises(AgentReplyError) as ctx:
            _call_doubao("系统身份", "老板问好")
        self.assertEqual("free_quota_exhausted", ctx.exception.error_type)
        self.assertIn("free_only", ctx.exception.message)
        self.assertEqual(1, len(MockModelHandler.requests))

    def test_claude_cli_is_restricted_and_parsed(self) -> None:
        cli_json = {
            "is_error": False,
            "result": "Claude本人回复",
            "total_cost_usd": 0.003,
            "usage": {"input_tokens": 100, "output_tokens": 20},
            "modelUsage": {"claude-haiku-4-5": {}},
        }
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps(cli_json, ensure_ascii=False).encode("utf-8"), stderr=b""
        )
        with patch.object(chat_agents, "_locate_cli", return_value=Path("C:/fake/claude.exe")), patch.object(
            chat_agents, "_ensure_sandbox", return_value=Path(self._tmp.name)
        ), patch.object(chat_agents, "_run_cli", return_value=completed) as run:
            reply = _call_claude("系统", "老板问好")
        self.assertEqual("Claude本人回复", reply.content)
        self.assertEqual(120, reply.total_tokens)
        args = run.call_args.args[0]
        self.assertIn("--tools", args)
        self.assertIn("--safe-mode", args)
        self.assertIn("--max-budget-usd", args)
        self.assertIn("haiku", args)

    def test_codex_cli_uses_env_secret_and_ignores_user_hooks(self) -> None:
        update_settings(
            {
                "deepseek": {
                    "api_key": "test-codex-key-placeholder",
                    "base_url": "https://api.deepseek.com",
                    "chat_model": "deepseek-flash",
                }
            }
        )
        events = [
            {"type": "item.completed", "item": {"type": "agent_message", "text": "Codex本人回复"}},
            {"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 8}},
        ]
        stdout = "\n".join(json.dumps(item, ensure_ascii=False) for item in events).encode("utf-8")
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=b"")
        with patch.object(chat_agents, "_locate_cli", return_value=Path("C:/fake/codex.exe")), patch.object(
            chat_agents, "_ensure_sandbox", return_value=Path(self._tmp.name)
        ), patch.object(chat_agents, "_run_cli", return_value=completed) as run:
            reply = _call_codex("系统", "老板问好")
        self.assertEqual("Codex本人回复", reply.content)
        args = run.call_args.args[0]
        self.assertIn("--ignore-user-config", args)
        self.assertIn("--ephemeral", args)
        self.assertIn("read-only", args)
        self.assertNotIn("test-codex-key-placeholder", " ".join(args))
        self.assertEqual("test-codex-key-placeholder", run.call_args.kwargs["env"]["DEEPSEEK_API_KEY"])

    def test_opencode_cli_uses_free_plan_agent_and_parses_jsonl(self) -> None:
        events = [
            {"type": "text", "part": {"text": "opencode本人回复"}},
            {"type": "step_finish", "part": {"tokens": {"total": 77}, "cost": 0}},
        ]
        stdout = "\n".join(json.dumps(item, ensure_ascii=False) for item in events).encode("utf-8")
        completed = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=b"")
        with patch.object(chat_agents, "_locate_cli", return_value=Path("C:/fake/opencode.exe")), patch.object(
            chat_agents, "_ensure_sandbox", return_value=Path(self._tmp.name)
        ), patch.object(chat_agents, "_run_cli", return_value=completed) as run:
            reply = _call_opencode("系统", "老板问好")
        self.assertEqual("opencode本人回复", reply.content)
        self.assertEqual(77, reply.total_tokens)
        args = run.call_args.args[0]
        self.assertIn("--pure", args)
        self.assertIn("plan", args)
        self.assertIn("opencode/deepseek-v4.1-flash-free", args)


if __name__ == "__main__":
    unittest.main()
