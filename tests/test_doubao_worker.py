from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import app.doubao_worker as doubao_worker
from app.db import init_storage, session
from app.doubao_worker import (
    classify_doubao_error,
    start_doubao_worker,
)
from app.secrets import update_settings
from app.services import (
    create_task,
    get_task,
    list_chat_messages,
    list_roles,
    transition_task,
)


class MockDoubaoHandler(BaseHTTPRequestHandler):
    mode = "success"
    requests: list[dict] = []
    video_polls = 0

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
        port = self.server.server_address[1]
        if self.path == "/api/v3/images/generations":
            self._send_json(200, {"data": [{"url": f"http://127.0.0.1:{port}/fake_image.png"}], "usage": {"total_tokens": 10}})
            return
        if self.path == "/api/v3/contents/generations/tasks":
            self._send_json(200, {"id": "vid-123"})
            return
        if type(self).mode == "quota":
            status = 429
            payload = {
                "error": {
                    "code": "QuotaExceeded",
                    "message": "Your free quota has been exhausted",
                }
            }
        else:
            status = 200
            payload = {
                "choices": [
                    {"message": {"role": "assistant", "content": "已完成任务：这是豆包的正式工作结果。"}}
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 201, "total_tokens": 321},
            }
        self._send_json(status, payload)

    def do_GET(self):
        port = self.server.server_address[1]
        if self.path == "/fake_image.png":
            self._send_bytes(200, b"\x89PNG\r\n\x1a\nFAKEIMAGE", "image/png")
            return
        if self.path == "/fake.mp4":
            self._send_bytes(200, b"FAKEVIDEOMP4", "video/mp4")
            return
        if self.path == "/api/v3/contents/generations/tasks/vid-123":
            type(self).video_polls += 1
            if type(self).video_polls < 2:
                self._send_json(200, {"id": "vid-123", "status": "running"})
            else:
                self._send_json(
                    200,
                    {
                        "id": "vid-123",
                        "status": "succeeded",
                        "content": {"video_url": f"http://127.0.0.1:{port}/fake.mp4"},
                        "usage": {"total_tokens": 999},
                    },
                )
            return
        self._send_json(404, {"error": {"message": "not found"}})

    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json")

    def _send_bytes(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        return


class DoubaoWorkerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("AI_COLLAB_DATA_DIR")
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()
        MockDoubaoHandler.mode = "success"
        MockDoubaoHandler.requests = []
        MockDoubaoHandler.video_polls = 0
        self._old_poll = doubao_worker.DOUBAO_VIDEO_POLL_SECONDS
        doubao_worker.DOUBAO_VIDEO_POLL_SECONDS = 0.02
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockDoubaoHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}/api/v3"
        update_settings(
            {
                "doubao": {
                    "api_key": "test-secret-key",
                    "base_url": self.base_url,
                    "chat_model": "doubao-test-model",
                    "image_model": "doubao-image-model",
                    "video_model": "doubao-video-model",
                    "quota_mode": "free_only",
                }
            }
        )

    def tearDown(self):
        doubao_worker.DOUBAO_VIDEO_POLL_SECONDS = self._old_poll
        self.server.shutdown()
        self.server.server_close()
        if self._old_env is None:
            os.environ.pop("AI_COLLAB_DATA_DIR", None)
        else:
            os.environ["AI_COLLAB_DATA_DIR"] = self._old_env
        self._tmp.cleanup()

    def _create_in_progress_task(self, conn, owner_key, title, description):
        roles = {role["key"]: role for role in list_roles(conn)}
        task_id = create_task(
            conn,
            {
                "title": title,
                "description": description,
                "owner_role_id": roles[owner_key]["id"],
                "template_key": "content_draft" if owner_key == "doubao" else "custom",
            },
        )
        for action in ("submit", "dispatch", "start"):
            transition_task(conn, task_id, action)
        return task_id

    def _create_in_progress_doubao_task(self, conn, title, description):
        return self._create_in_progress_task(conn, "doubao", title, description)

    def _create_in_progress_codex_task(self, conn, title, description):
        return self._create_in_progress_task(conn, "codex", title, description)

    def _wait_run(self, task_id, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with session() as conn:
                task = get_task(conn, task_id)
                if task and task["runs"] and task["runs"][0]["status"] != "running":
                    return task
            time.sleep(0.05)
        self.fail("Doubao worker did not finish in time")

    def test_success_creates_run_artifact_and_channel_reply(self):
        with session() as conn:
            ref_id = create_task(
                conn,
                {
                    "title": "工作室开业口播稿",
                    "description": "写一条 60 秒工作室开业口播稿",
                    "owner_role_id": {r["key"]: r for r in list_roles(conn)}["doubao"]["id"],
                },
            )
            task_id = self._create_in_progress_doubao_task(conn, "完成任务", f"完成任务#{ref_id}")

        started = start_doubao_worker(task_id=task_id)
        self.assertEqual("running", started["status"])
        task = self._wait_run(task_id)
        run = task["runs"][0]
        self.assertEqual("succeeded", run["status"])
        self.assertEqual(0, run["exit_code"])
        self.assertEqual(321, run["total_tokens"])
        self.assertEqual("doubao-test-model", run["model"])
        self.assertEqual("pending_review", task["status"])
        self.assertEqual(1, len(task["artifacts"]))
        artifact = task["artifacts"][0]
        self.assertEqual("doubao_output", artifact["kind"])
        self.assertTrue(os.path.exists(artifact["path"]))
        with open(artifact["path"], encoding="utf-8") as handle:
            self.assertIn("豆包的正式工作结果", handle.read())

        with session() as conn:
            messages = list_chat_messages(conn)
        deliveries = [m for m in messages if m["kind"] == "task_delivery"]
        self.assertEqual(1, len(deliveries))
        self.assertEqual("豆包", deliveries[0]["sender"])
        self.assertEqual(task_id, deliveries[0]["related_task_id"])

        request = MockDoubaoHandler.requests[0]
        self.assertEqual("/api/v3/chat/completions", request["path"])
        self.assertEqual("Bearer test-secret-key", request["authorization"])
        self.assertEqual("doubao-test-model", request["body"]["model"])
        combined_prompt = "\n".join(m["content"] for m in request["body"]["messages"])
        self.assertIn("工作室开业口播稿", combined_prompt)
        self.assertIn("写一条 60 秒工作室开业口播稿", combined_prompt)

    def test_free_quota_exhausted_marks_failed_and_writes_notice(self):
        MockDoubaoHandler.mode = "quota"
        with session() as conn:
            task_id = self._create_in_progress_doubao_task(conn, "额度测试", "测试免费额度用完后停止")
        start_doubao_worker(task_id=task_id)
        task = self._wait_run(task_id)
        run = task["runs"][0]
        self.assertEqual("failed", run["status"])
        self.assertEqual("free_quota_exhausted", run["error_type"])
        self.assertEqual("failed", task["status"])
        with session() as conn:
            messages = list_chat_messages(conn)
        notices = [m for m in messages if m["kind"] == "task_failed"]
        self.assertEqual(1, len(notices))
        self.assertIn("免费额度", notices[0]["content"])
        self.assertEqual("平台调度", notices[0]["sender"])

    def test_classify_error_variants(self):
        self.assertEqual("free_quota_exhausted", classify_doubao_error(429, "free quota exhausted"))
        self.assertEqual("auth_error", classify_doubao_error(401, "Invalid API key"))
        self.assertEqual("model_error", classify_doubao_error(404, "Invalid endpoint or model"))
        self.assertEqual("rate_limited", classify_doubao_error(429, "Rate limit exceeded"))
        self.assertEqual("provider_error", classify_doubao_error(503, "server unavailable"))

    def test_unconfigured_doubao_is_blocked(self):
        with session() as conn:
            task_id = self._create_in_progress_doubao_task(conn, "未配置测试", "没有 API Key 时阻止执行")
        update_settings({"doubao": {"api_key": "", "chat_model": ""}})
        # Empty api_key keeps existing key, so use a separate temp env with no secrets.
        self.server.shutdown()
        self.server.server_close()
        self._tmp.cleanup()
        self._tmp = tempfile.TemporaryDirectory()
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()
        with session() as conn:
            task_id = self._create_in_progress_doubao_task(conn, "未配置测试", "没有 API Key 时阻止执行")
        with self.assertRaises(ValueError) as ctx:
            start_doubao_worker(task_id=task_id)
        self.assertIn("尚未配置完整", str(ctx.exception))

    def test_image_task_generates_free_seedream_artifact(self):
        with session() as conn:
            task_id = self._create_in_progress_codex_task(conn, "生成团队头像封面图", "生成团队头像封面图，团队风")
        started = start_doubao_worker(task_id=task_id)
        self.assertEqual("image", started["mode"])
        self.assertEqual("doubao-image-model", started["model"])
        task = self._wait_run(task_id)
        run = task["runs"][0]
        self.assertEqual("doubao_image", run["adapter"])
        self.assertEqual("succeeded", run["status"])
        self.assertEqual("pending_review", task["status"])
        artifact = task["artifacts"][0]
        self.assertEqual("doubao_image", artifact["kind"])
        self.assertTrue(artifact["path"].endswith(".png"))
        self.assertIn("_codex_image_", artifact["path"])
        self.assertTrue(os.path.exists(artifact["path"]))
        with open(artifact["path"], "rb") as handle:
            self.assertTrue(handle.read().startswith(b"\x89PNG"))
        with session() as conn:
            messages = list_chat_messages(conn)
        delivery = [m for m in messages if m["kind"] == "task_delivery"][0]
        self.assertEqual("Codex", delivery["sender"])
        self.assertIn("图片已生成", delivery["content"])

    def test_video_generation_is_disabled(self):
        with session() as conn:
            task_id = self._create_in_progress_codex_task(conn, "生成视频", "生成视频：六个 AI 同事在工作室开会")
        with self.assertRaises(ValueError) as ctx:
            start_doubao_worker(task_id=task_id)
        self.assertIn("视频生成已按要求停用", str(ctx.exception))
        self.assertEqual(0, MockDoubaoHandler.video_polls)

    def test_doubao_image_words_stay_creative_chat_mode(self):
        with session() as conn:
            task_id = self._create_in_progress_doubao_task(conn, "出图提示词", "帮我生成社区头像和发布图，先给提示词和画面建议")
        started = start_doubao_worker(task_id=task_id)
        self.assertEqual("chat", started["mode"])
        task = self._wait_run(task_id)
        run = task["runs"][0]
        self.assertEqual("doubao_chat", run["adapter"])
        self.assertEqual("succeeded", run["status"])
        with session() as conn:
            messages = list_chat_messages(conn)
        delivery = [m for m in messages if m["kind"] == "task_delivery"][0]
        self.assertEqual("豆包", delivery["sender"])
        self.assertIn("_doubao_run_", task["artifacts"][0]["path"])
        prompt_text = "\n".join(
            str(message.get("content") or "")
            for message in MockDoubaoHandler.requests[0]["body"]["messages"]
        )
        self.assertIn("SOP-IMG-01", prompt_text)


if __name__ == "__main__":
    unittest.main()
