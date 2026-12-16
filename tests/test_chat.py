from __future__ import annotations

import os
import tempfile
import unittest

from app.db import init_storage, session
from app.services import (
    create_chat_message,
    get_task,
    handle_team_message,
    list_chat_messages,
    list_tasks,
    list_team_roles,
    requires_multi_confirmation,
)


class TeamChatTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_env = os.environ.get("AI_COLLAB_DATA_DIR")
        os.environ["AI_COLLAB_DATA_DIR"] = self._tmp.name
        init_storage()

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("AI_COLLAB_DATA_DIR", None)
        else:
            os.environ["AI_COLLAB_DATA_DIR"] = self._old_env
        self._tmp.cleanup()

    def test_chat_message_auto_detects_mentions_and_persists(self) -> None:
        with session() as conn:
            message = create_chat_message(conn, "@豆包 和 @DeepSeek 帮我看看这个想法")
            self.assertEqual("老板", message["sender"])
            self.assertEqual(["DeepSeek", "豆包"], [item["name"] for item in message["mentions"]])
            self.assertTrue(message["mentions"][0]["avatar"].endswith("official/deepseek.png"))

        init_storage()
        with session() as conn:
            messages = list_chat_messages(conn)
            self.assertEqual(1, len(messages))
            self.assertEqual(2, len(messages[0]["mentions"]))
            roles = {role["key"]: role for role in list_team_roles(conn)}
            self.assertEqual(1, roles["doubao"]["mention_count"])
            self.assertEqual(1, roles["deepseek"]["mention_count"])
            self.assertEqual(0, roles["codex"]["mention_count"])

    def test_explicit_mentions_and_after_id(self) -> None:
        with session() as conn:
            first = create_chat_message(
                conn,
                "@Claude Code 审查一下，再 @Codex 跑验证",
                mentions=["claude_code", "codex", "not_a_role"],
            )
            second = create_chat_message(conn, "普通消息，不点名")
            self.assertEqual(["Claude Code", "Codex"], [item["name"] for item in first["mentions"]])
            self.assertEqual([], second["mentions"])
            later = list_chat_messages(conn, after_id=first["id"])
            self.assertEqual([second["id"]], [item["id"] for item in later])

    def test_empty_message_rejected(self) -> None:
        with session() as conn:
            with self.assertRaises(ValueError):
                create_chat_message(conn, "   ")

    def test_multi_agent_confirmation_threshold(self) -> None:
        with session() as conn:
            self.assertTrue(requires_multi_confirmation(conn, "@所有人 开会", ["all"]))
            self.assertTrue(requires_multi_confirmation(conn, "@DeepSeek @豆包 @Codex 来一下"))
            self.assertFalse(requires_multi_confirmation(conn, "@豆包 你好", ["doubao"]))
            self.assertFalse(requires_multi_confirmation(conn, "普通消息"))

    def test_mention_all_expands_to_all_six_roles(self) -> None:
        with session() as conn:
            message = create_chat_message(conn, "@所有人 下午三点在频道集合")
            self.assertEqual(6, len(message["mentions"]))
            self.assertEqual(
                ["平台调度", "DeepSeek", "豆包", "opencode", "Claude Code", "Codex"],
                [item["name"] for item in message["mentions"]],
            )
            roles = list_team_roles(conn)
            self.assertTrue(all(role["mention_count"] == 1 for role in roles))

            explicit = create_chat_message(conn, "全员通知", mentions=["all"])
            self.assertEqual(6, len(explicit["mentions"]))

    def test_single_role_mention_saves_without_task_or_platform_reply(self) -> None:
        with session() as conn:
            before = len(list_tasks(conn))
            result = handle_team_message(conn, "@豆包 来活了", mentions=["doubao"])
            message = result["message"]
            reply = result["platform_reply"]
            created = result["created_task"]
            self.assertEqual("老板", message["sender"])
            self.assertEqual(["豆包"], [item["name"] for item in message["mentions"]])
            self.assertIsNone(reply)
            self.assertIsNone(created)
            self.assertEqual(before, len(list_tasks(conn)))

            messages = list_chat_messages(conn)
            self.assertEqual(1, len(messages))
            roles = {role["key"]: role for role in list_team_roles(conn)}
            self.assertEqual(1, roles["doubao"]["mention_count"])
            self.assertEqual(0, roles["deepseek"]["mention_count"])

    def test_mention_all_saves_without_auto_tasks_or_platform_reply(self) -> None:
        with session() as conn:
            before = len(list_tasks(conn))
            result = handle_team_message(conn, "@所有人 下午三点开个短会", mentions=["all"])
            self.assertIsNone(result["created_task"])
            self.assertIsNone(result["platform_reply"])
            self.assertEqual(before, len(list_tasks(conn)))
            self.assertEqual(6, len(result["message"]["mentions"]))


if __name__ == "__main__":
    unittest.main()
