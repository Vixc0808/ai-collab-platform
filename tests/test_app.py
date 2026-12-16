from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from app.db import init_storage, session
from app.services import (
    create_approval,
    create_context_snapshot,
    create_handoff,
    create_task,
    create_task_plan,
    dashboard_stats,
    decide_approval,
    decide_experience_card,
    decide_handoff,
    decide_task_plan,
    generate_packet,
    list_active_rules,
    list_experience_cards,
    get_task,
    list_deleted_tasks,
    list_roles,
    list_tasks,
    permanent_delete_task,
    register_delivery,
    restore_task,
    soft_delete_task,
    transition_task,
)


class CollaborationServiceTests(unittest.TestCase):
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

    def test_seed_roles_are_six_and_idempotent(self) -> None:
        init_storage()
        with session() as conn:
            roles = list_roles(conn)
        self.assertEqual(6, len(roles))
        self.assertEqual(
            ["平台调度", "DeepSeek", "豆包", "opencode", "Claude Code", "Codex"],
            [role["name"] for role in roles],
        )
        self.assertEqual("v1.7", roles[0]["doc_version"])
        doubao = next(role for role in roles if role["key"] == "doubao")
        self.assertIn("图像创意", doubao["role_title"])
        self.assertIn("提示词", doubao["responsibilities"])
        codex = next(role for role in roles if role["key"] == "codex")
        self.assertIn("图像制作", codex["role_title"])
        self.assertIn("Seedream", codex["responsibilities"])
        self.assertIn("Photoshop", codex["responsibilities"])

    def test_distilled_sop_rules_are_active_and_idempotent(self) -> None:
        init_storage()
        with session() as conn:
            rules = [dict(row) for row in conn.execute("SELECT * FROM rules ORDER BY id")]
            active = list_active_rules(conn)
        self.assertEqual(3, len(rules))
        self.assertEqual(
            ["image", "team_chat", "workflow"],
            [rule["scope"] for rule in rules],
        )
        self.assertTrue(all(rule["status"] == "active" for rule in rules))
        self.assertTrue(all(rule["effective_date"] == "2026-12-16" for rule in rules))
        self.assertEqual(3, len(active))
        self.assertTrue(rules[0]["content"].startswith("【SOP-IMG-01"))
        self.assertTrue(rules[1]["content"].startswith("【SOP-CHAT-01"))
        self.assertTrue(rules[2]["content"].startswith("【SOP-LEARN-01"))
        self.assertEqual("codex", rules[0]["role_key"])

        init_storage()
        with session() as conn:
            count = conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0]
        self.assertEqual(3, int(count))

    def test_archive_creates_experience_card_and_acceptance_promotes_rule_draft(self) -> None:
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "经验卡测试图像任务",
                    "description": "生成一张免费团队封面",
                    "owner_role_id": by_key["codex"]["id"],
                    "acceptance_criteria": "画面完整、无文字水印",
                },
            )
            for action in ("submit", "dispatch"):
                transition_task(conn, task_id, action)
            approval = create_approval(
                conn,
                task_id,
                gate_type="external",
                reason="测试外部发布审批",
            )
            decide_approval(conn, approval["id"], "approved", note="只批准本次")
            transition_task(conn, task_id, "start")
            register_delivery(
                conn,
                task_id,
                actor="Codex",
                summary="已生成封面",
                artifact_path="data/artifacts/demo.png",
                kind="image",
            )
            for action in ("approve_review", "archive"):
                transition_task(conn, task_id, action)
            cards = list_experience_cards(conn)
            self.assertEqual(1, len(cards))
            self.assertEqual("pending_review", cards[0]["status"])
            self.assertEqual(task_id, cards[0]["task_id"])
            self.assertIn("候选经验卡", cards[0]["content"])
            self.assertIn("置信度：低", cards[0]["content"])
            notice = conn.execute(
                "SELECT * FROM chat_messages WHERE kind = 'experience_candidate' AND related_task_id = ?",
                (task_id,),
            ).fetchone()
            self.assertIsNotNone(notice)

            decided = decide_experience_card(
                conn, cards[0]["id"], "accepted", "可复用到同类图像任务"
            )
            self.assertEqual("accepted", decided["status"])
            self.assertIsNotNone(decided["promoted_rule_id"])
            rule = conn.execute(
                "SELECT * FROM rules WHERE id = ?", (decided["promoted_rule_id"],)
            ).fetchone()
            self.assertEqual("experience", rule["scope"])
            self.assertEqual("draft", rule["status"])
            self.assertIn("老板决定", rule["content"])

    def test_full_task_flow_persists(self) -> None:
        with session() as conn:
            roles = list_roles(conn)
            by_key = {role["key"]: role for role in roles}
            task_id = create_task(
                conn,
                {
                    "title": "测试任务：口播稿",
                    "description": "围绕工作室开业写口播稿",
                    "template_key": "content_draft",
                    "owner_role_id": by_key["doubao"]["id"],
                    "reviewer_role_id": by_key["deepseek"]["id"],
                    "risk_flags": ["external"],
                },
            )
            self.assertEqual("draft", get_task(conn, task_id)["status"])

            for action in ("submit", "dispatch"):
                transition_task(conn, task_id, action)
            approval = create_approval(
                conn,
                task_id,
                gate_type="external",
                reason="测试对外发送审批",
            )
            decide_approval(conn, approval["id"], "approved", note="批准测试")
            transition_task(conn, task_id, "start")
            packet = generate_packet(conn, task_id)
            self.assertIn("豆包", packet)
            self.assertIn("测试任务：口播稿", packet)
            self.assertIn("豆包创意/提示词补充规则", packet)
            self.assertIn("出图提示词", packet)
            self.assertIn("免费文本模型", packet)

            task = register_delivery(
                conn,
                task_id,
                actor="豆包",
                summary="已交 3 条候选，1 条事实待核实",
                artifact_path="data/artifacts/demo.md",
            )
            self.assertEqual("pending_review", task["status"])
            self.assertEqual(1, len(task["artifacts"]))

            transition_task(conn, task_id, "approve_review")
            transition_task(conn, task_id, "archive")
            self.assertEqual("archived", get_task(conn, task_id)["status"])

        # Re-open storage and verify persistence/events survive.
        init_storage()
        with session() as conn:
            persisted = get_task(conn, task_id)
        self.assertIsNotNone(persisted)
        self.assertEqual("archived", persisted["status"])
        self.assertEqual(1, len(persisted["artifacts"]))
        self.assertGreaterEqual(len(persisted["events"]), 8)
        self.assertEqual("external", persisted["risk_flags"][0])

    def test_plan_gate_context_handoff_and_trace_spans(self) -> None:
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "计划门与交接测试",
                    "description": "验证未批准计划不能提交、交接会变更负责人并保留追踪",
                    "owner_role_id": by_key["codex"]["id"],
                    "plan_required": True,
                    "risk_flags": ["external"],
                    "out_of_scope": "不对外发布",
                    "cost_limit": "只用免费工具",
                    "stop_condition": "缺素材就停",
                    "context_refs": "任务 #1",
                },
            )
            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "submit")

            plan = create_task_plan(conn, task_id, "1. 分析源文件；2. 生成副本；3. 人工验收")
            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "submit")
            decide_task_plan(conn, plan["id"], "approved", note="按此执行")
            transition_task(conn, task_id, "submit")
            transition_task(conn, task_id, "dispatch")

            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "start")
            approval = create_approval(
                conn, task_id, gate_type="external", reason="验证开始前风险门"
            )
            decide_approval(conn, approval["id"], "approved", note="仅本次批准")

            snapshot = create_context_snapshot(conn, task_id)
            self.assertIn("不对外发布", snapshot["content"])
            self.assertIn("只用免费工具", snapshot["content"])
            self.assertIn("缺素材就停", snapshot["content"])
            self.assertIn("任务 #1", snapshot["content"])

            handoff = create_handoff(
                conn,
                task_id,
                to_role_id=by_key["doubao"]["id"],
                reason="补一轮免费创意",
                objective="给出 3 条画面建议",
                constraints="只用免费文本模型",
                artifacts=["docs/demo.md"],
            )
            decided = decide_handoff(conn, handoff["id"], "approved", note="交给豆包")
            self.assertEqual("approved", decided["status"])
            transition_task(conn, task_id, "start")

            task = get_task(conn, task_id)
            self.assertEqual(by_key["doubao"]["id"], task["owner_role_id"])
            span_names = {span["name"] for span in task["trace_spans"]}
            for name in (
                "task_created",
                "input_check",
                "plan_created",
                "plan_approved",
                "approval_requested",
                "approval_decided",
                "context_snapshot_created",
                "handoff_created",
                "handoff_approved",
                "status_changed",
            ):
                self.assertIn(name, span_names)

            packet = generate_packet(conn, task_id)
            self.assertIn("已批准计划", packet)
            self.assertIn("最小上下文包", packet)
            self.assertIn("只用免费工具", packet)

    def test_invalid_transition_and_reject_reason(self) -> None:
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "测试流转",
                    "description": "测试非法流转和打回原因",
                    "owner_role_id": by_key["codex"]["id"],
                },
            )
            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "archive")
            for action in ("submit", "dispatch", "start", "submit_review", "approve_review"):
                transition_task(conn, task_id, action)
            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "reject", message="")
            task = transition_task(conn, task_id, "reject", message="来源不足，下次附原始链接")
            self.assertEqual("rejected", task["status"])
            self.assertIn("来源不足", task["events"][-1]["message"])

    def test_default_workspace_never_created_from_metadata(self) -> None:
        # M1 safety check: creating a task must not touch arbitrary workspace paths.
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            bogus = str(Path(self._tmp.name) / "should-not-exist")
            task_id = create_task(
                conn,
                {
                    "title": "目录边界测试",
                    "description": "只保存路径，不执行",
                    "owner_role_id": by_key["codex"]["id"],
                    "workspace_path": bogus,
                },
            )
            self.assertFalse(Path(bogus).exists())
            self.assertEqual(bogus, get_task(conn, task_id)["workspace_path"])

    def test_codex_task_packet_contains_image_production_rules(self) -> None:
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "测试图像制作",
                    "description": "生成一张工作室封面图并导出不同尺寸",
                    "owner_role_id": by_key["codex"]["id"],
                },
            )
            packet = generate_packet(conn, task_id)
            self.assertIn("Codex 免费出图/本地后期补充规则", packet)
            self.assertIn("Seedream", packet)
            self.assertIn("free_only", packet)
            self.assertIn("【当前生效 SOP】", packet)
            self.assertIn("SOP-IMG-01", packet)

    def test_soft_delete_restore_and_permanent_delete(self) -> None:
        with session() as conn:
            by_key = {role["key"]: role for role in list_roles(conn)}
            task_id = create_task(
                conn,
                {
                    "title": "待删除的测试任务",
                    "description": "验证回收站流程",
                    "owner_role_id": by_key["doubao"]["id"],
                },
            )
            # Cannot permanently delete a task that is not in the recycle bin.
            with self.assertRaises(ValueError):
                permanent_delete_task(conn, task_id, confirm_title="待删除的测试任务")

            deleted = soft_delete_task(conn, task_id, reason="测试删除原因")
            self.assertTrue(deleted["deleted"])
            self.assertTrue(deleted["deleted_at"])
            self.assertEqual([], [t for t in list_tasks(conn) if t["id"] == task_id])
            self.assertEqual([task_id], [t["id"] for t in list_deleted_tasks(conn)])
            stats = dashboard_stats(conn)
            self.assertEqual(1, stats["trash_count"])
            self.assertEqual(0, stats["total_tasks"])

            # Deleted tasks cannot transition or generate packets until restored.
            with self.assertRaises(ValueError):
                transition_task(conn, task_id, "submit")
            with self.assertRaises(ValueError):
                generate_packet(conn, task_id)

            restored = restore_task(conn, task_id)
            self.assertFalse(restored["deleted"])
            self.assertEqual("draft", restored["status"])
            self.assertEqual([task_id], [t["id"] for t in list_tasks(conn)])
            self.assertEqual([], list_deleted_tasks(conn))

            soft_delete_task(conn, task_id)
            with self.assertRaises(ValueError):
                permanent_delete_task(conn, task_id, confirm_title="标题不对")
            result = permanent_delete_task(conn, task_id, confirm_title="待删除的测试任务")
            self.assertEqual(task_id, result["id"])
            self.assertIsNone(get_task(conn, task_id))
            self.assertEqual([], list_deleted_tasks(conn))


if __name__ == "__main__":
    unittest.main()
