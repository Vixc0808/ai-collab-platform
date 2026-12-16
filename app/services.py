from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from .db import now_iso


STATUS_LABELS = {
    "draft": "草稿",
    "pending_confirmation": "待确认",
    "pending_approval": "需审批",
    "pending_execution": "待执行",
    "in_progress": "执行中",
    "pending_review": "待复核",
    "pending_boss": "待老板拍板",
    "archived": "已归档",
    "rejected": "已打回",
    "failed": "失败",
    "cancelled": "已取消",
}

TEMPLATES = [
    {"key": "custom", "label": "自由任务"},
    {"key": "douyin_single", "label": "抖音单条公开链接采集"},
    {"key": "content_draft", "label": "内容运营初稿"},
    {"key": "tech_task", "label": "技术/研发任务"},
    {"key": "review_task", "label": "独立复核/审查"},
    {"key": "video_edit", "label": "视频剪辑（粗剪→精剪）"},
    {"key": "subtitle_workflow", "label": "字幕转写与配音"},
    {"key": "image_post", "label": "图像后期（去背景/放大）"},
    {"key": "blender_task", "label": "Blender 3D/合成自动化"},
    {"key": "handoff_task", "label": "跨岗位交接/协作"},
]

PLAN_STATUS_LABELS = {
    "draft": "草稿",
    "approved": "已批准",
    "rejected": "已驳回",
    "superseded": "已替换",
}

APPROVAL_STATUS_LABELS = {
    "pending": "待审批",
    "approved": "已批准",
    "rejected": "已拒绝",
}

HANDOFF_STATUS_LABELS = {
    "pending": "待确认",
    "approved": "已接手",
    "rejected": "已拒绝",
}

RISK_FLAGS = [
    {"key": "spend", "label": "花钱"},
    {"key": "install", "label": "安装软件"},
    {"key": "delete", "label": "删除"},
    {"key": "external", "label": "对外发布/发送"},
    {"key": "edit_important", "label": "改重要文件"},
    {"key": "merge_deploy", "label": "提交/合并/发布"},
]

ROLE_AVATARS = {
    "platform_dispatcher": "/static/avatars/official/platform_dispatcher.png",
    "deepseek": "/static/avatars/official/deepseek.png",
    "doubao": "/static/avatars/official/doubao.png",
    "opencode": "/static/avatars/official/opencode.png",
    "claude_code": "/static/avatars/official/claude_code.png",
    "codex": "/static/avatars/official/codex.png",
}

ROLE_ACCENTS = {
    "platform_dispatcher": "#38bdf8",
    "deepseek": "#8b5cf6",
    "doubao": "#fb923c",
    "opencode": "#34d399",
    "claude_code": "#fb7185",
    "codex": "#60a5fa",
}

ACTION_TRANSITIONS = {
    "submit": ("draft", "pending_confirmation", "提交确认"),
    "dispatch": ("pending_confirmation", "pending_execution", "确认派发"),
    "start": ("pending_execution", "in_progress", "开始执行"),
    "submit_review": ("in_progress", "pending_review", "提交复核"),
    "approve_review": ("pending_review", "pending_boss", "复核通过，提交老板拍板"),
    "return_to_owner": ("pending_review", "pending_execution", "复核打回，退回修改"),
    "archive": ("pending_boss", "archived", "老板通过并归档"),
    "reject": ("pending_boss", "rejected", "老板打回"),
    "reopen": ("rejected", "pending_execution", "重新打开"),
    "retry": ("failed", "pending_execution", "重试"),
}


def _decode_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        value = json.loads(raw)
        return value if isinstance(value, list) else []
    except json.JSONDecodeError:
        return []


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _decorate_role(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    role = dict(row)
    role["handle"] = "@" + role["name"]
    role["avatar"] = ROLE_AVATARS.get(role["key"], "/static/avatars/boss.svg")
    role["accent"] = ROLE_ACCENTS.get(role["key"], "#60a5fa")
    return role


def list_roles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM roles ORDER BY sort_order ASC").fetchall()
    return [_decorate_role(row) for row in rows]


def list_active_rules(conn: sqlite3.Connection, scope: str = "") -> list[dict[str, Any]]:
    clauses = ["status IN ('active', 'approved')"]
    params: list[Any] = []
    if scope:
        clauses.append("scope = ?")
        params.append(scope)
    rows = conn.execute(
        "SELECT * FROM rules WHERE " + " AND ".join(clauses) + " ORDER BY id ASC",
        tuple(params),
    ).fetchall()
    return [dict(row) for row in rows]


def get_role(conn: sqlite3.Connection, role_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM roles WHERE id = ?", (role_id,)).fetchone()
    return _decorate_role(row) if row is not None else None


def get_role_by_key(conn: sqlite3.Connection, key: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM roles WHERE key = ?", (key,)).fetchone()
    return _decorate_role(row) if row is not None else None


def add_event(
    conn: sqlite3.Connection,
    task_id: int,
    actor: str,
    event_type: str,
    message: str = "",
) -> None:
    conn.execute(
        "INSERT INTO task_events(task_id, actor, event_type, message, created_at) "
        "VALUES(?, ?, ?, ?, ?)",
        (task_id, actor, event_type, message, now_iso()),
    )


def add_trace_span(
    conn: sqlite3.Connection,
    task_id: int | None,
    kind: str,
    name: str,
    *,
    actor: str = "",
    status: str = "completed",
    metadata: dict[str, Any] | None = None,
    duration_ms: int = 0,
    trace_id: str = "",
    run_id: int | None = None,
    parent_span_id: int | None = None,
    started_at: str = "",
    finished_at: str = "",
) -> int:
    now = now_iso()
    trace_id = trace_id or (f"task-{task_id}" if task_id is not None else "system")
    cur = conn.execute(
        "INSERT INTO trace_spans(trace_id, task_id, run_id, parent_span_id, kind, name, actor, status, "
        "started_at, finished_at, duration_ms, metadata_json) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            trace_id,
            task_id,
            run_id,
            parent_span_id,
            kind,
            name,
            actor,
            status,
            started_at or now,
            finished_at or now,
            int(duration_ms or 0),
            json.dumps(metadata or {}, ensure_ascii=False),
        ),
    )
    return int(cur.lastrowid)


def create_task(conn: sqlite3.Connection, data: dict[str, Any]) -> int:
    title = str(data.get("title", "")).strip()
    description = str(data.get("description", "")).strip()
    if not title:
        raise ValueError("任务标题不能为空")
    if not description:
        raise ValueError("任务需求不能为空")

    owner_role_id = data.get("owner_role_id")
    if not owner_role_id:
        raise ValueError("必须选择主负责人")
    owner_role = get_role(conn, int(owner_role_id))
    if owner_role is None:
        raise ValueError("主负责人岗位不存在")

    reviewer_role_id = data.get("reviewer_role_id") or None
    reviewer_text = "老板"
    if reviewer_role_id:
        reviewer_role = get_role(conn, int(reviewer_role_id))
        if reviewer_role is None:
            raise ValueError("验收岗位不存在")
        reviewer_text = f"老板 + {reviewer_role['name']}"

    risk_flags = data.get("risk_flags") or []
    allowed_flags = {item["key"] for item in RISK_FLAGS}
    risk_flags = sorted({str(flag) for flag in risk_flags if str(flag) in allowed_flags})
    template_key = str(data.get("template_key") or "custom").strip()
    allowed_templates = {item["key"] for item in TEMPLATES}
    if template_key not in allowed_templates:
        template_key = "custom"

    now = now_iso()
    plan_required = 1 if data.get("plan_required") else 0
    cur = conn.execute(
        """
        INSERT INTO tasks(
            title, description, template_key, owner_role_id, reviewer_role_id,
            reviewer_text, status, priority, risk_flags, output_format,
            acceptance_criteria, workspace_path, plan_required, out_of_scope, cost_limit,
            stop_condition, context_refs, created_at, updated_at
        ) VALUES(?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            title,
            description,
            template_key,
            int(owner_role_id),
            int(reviewer_role_id) if reviewer_role_id else None,
            reviewer_text,
            str(data.get("priority") or "normal"),
            json.dumps(risk_flags, ensure_ascii=False),
            str(data.get("output_format") or "").strip(),
            str(data.get("acceptance_criteria") or "").strip(),
            str(data.get("workspace_path") or "").strip(),
            plan_required,
            str(data.get("out_of_scope") or "").strip(),
            str(data.get("cost_limit") or "").strip(),
            str(data.get("stop_condition") or "").strip(),
            str(data.get("context_refs") or "").strip(),
            now,
            now,
        ),
    )
    task_id = int(cur.lastrowid)
    add_event(conn, task_id, "老板 / 平台", "created", f"创建任务：{title}")
    add_trace_span(
        conn,
        task_id,
        "workflow",
        "task_created",
        actor="老板 / 平台",
        metadata={"template_key": template_key, "plan_required": bool(plan_required)},
    )
    add_trace_span(
        conn,
        task_id,
        "guardrail",
        "input_check",
        actor="平台调度",
        status="passed",
        metadata={"risk_flags": risk_flags},
    )
    return task_id


def _base_task_query() -> str:
    return """
        SELECT t.*, o.key AS owner_key, o.name AS owner_name, o.role_title AS owner_title,
               r.name AS reviewer_name
        FROM tasks t
        LEFT JOIN roles o ON o.id = t.owner_role_id
        LEFT JOIN roles r ON r.id = t.reviewer_role_id
    """


def _normalize_task(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    task = dict(row)
    task["risk_flags"] = _decode_json_list(task.get("risk_flags"))
    task["status_label"] = STATUS_LABELS.get(task.get("status", ""), task.get("status", ""))
    task["deleted"] = bool(str(task.get("deleted_at") or "").strip())
    return task


def list_tasks(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        _base_task_query() + " WHERE COALESCE(t.deleted_at, '') = '' ORDER BY t.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_normalize_task(row) for row in rows]


def list_deleted_tasks(conn: sqlite3.Connection, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        _base_task_query() + " WHERE COALESCE(t.deleted_at, '') != '' ORDER BY t.deleted_at DESC, t.id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_normalize_task(row) for row in rows]


def get_task(conn: sqlite3.Connection, task_id: int) -> dict[str, Any] | None:
    # Keep the task row and its runs/events in one consistent read snapshot.
    if not conn.in_transaction:
        conn.execute("BEGIN")
    row = conn.execute(_base_task_query() + " WHERE t.id = ?", (task_id,)).fetchone()
    if row is None:
        return None
    task = _normalize_task(row)
    task["events"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM task_events WHERE task_id = ? ORDER BY id ASC", (task_id,)
        ).fetchall()
    ]
    task["artifacts"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM artifacts WHERE task_id = ? ORDER BY id DESC", (task_id,)
        ).fetchall()
    ]
    task["approvals"] = []
    for row in conn.execute(
        "SELECT * FROM approvals WHERE task_id = ? ORDER BY id DESC", (task_id,)
    ).fetchall():
        item = dict(row)
        try:
            item["payload"] = json.loads(item.get("payload_json") or "{}")
        except json.JSONDecodeError:
            item["payload"] = {}
        task["approvals"].append(item)
    task["runs"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM runs WHERE task_id = ? ORDER BY id DESC", (task_id,)
        ).fetchall()
    ]
    task["packets"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM task_packets WHERE task_id = ? ORDER BY id DESC", (task_id,)
        ).fetchall()
    ]
    task["plans"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM task_plans WHERE task_id = ? ORDER BY id DESC", (task_id,)
        ).fetchall()
    ]
    task["handoffs"] = []
    for row in conn.execute(
        """
        SELECT h.*, fr.name AS from_role_name, tr.name AS to_role_name
        FROM handoffs h
        LEFT JOIN roles fr ON fr.id = h.from_role_id
        LEFT JOIN roles tr ON tr.id = h.to_role_id
        WHERE h.task_id = ?
        ORDER BY h.id DESC
        """,
        (task_id,),
    ).fetchall():
        item = dict(row)
        item["artifacts"] = _decode_json_list(item.get("artifacts_json"))
        try:
            item["context"] = json.loads(item.get("context_json") or "{}")
        except json.JSONDecodeError:
            item["context"] = {}
        task["handoffs"].append(item)
    task["context_snapshots"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM context_snapshots WHERE task_id = ? ORDER BY id DESC", (task_id,)
        ).fetchall()
    ]
    task["trace_spans"] = [
        dict(r) for r in conn.execute(
            "SELECT * FROM trace_spans WHERE task_id = ? ORDER BY id ASC", (task_id,)
        ).fetchall()
    ]
    return task


def available_actions(task: dict[str, Any]) -> list[dict[str, str]]:
    status = task["status"]
    actions: list[dict[str, str]] = []
    for action, (from_status, to_status, label) in ACTION_TRANSITIONS.items():
        if from_status == status:
            actions.append({"action": action, "to_status": to_status, "label": label})
    return actions


def get_task_plan(conn: sqlite3.Connection, plan_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM task_plans WHERE id = ?", (plan_id,)).fetchone()
    return dict(row) if row is not None else None


def create_task_plan(
    conn: sqlite3.Connection,
    task_id: int,
    content: str,
    created_by: str = "老板",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    content = str(content or "").strip()
    if not content:
        raise ValueError("计划内容不能为空")
    cur = conn.execute(
        "INSERT INTO task_plans(task_id, content, status, created_by, created_at) "
        "VALUES(?, ?, 'draft', ?, ?)",
        (task_id, content, created_by, now_iso()),
    )
    plan_id = int(cur.lastrowid)
    add_event(conn, task_id, created_by, "plan_created", f"提交执行计划 #{plan_id}")
    add_trace_span(
        conn,
        task_id,
        "plan",
        "plan_created",
        actor=created_by,
        metadata={"plan_id": plan_id},
    )
    plan = get_task_plan(conn, plan_id)
    if plan is None:
        raise ValueError("计划保存失败")
    return plan


def decide_task_plan(
    conn: sqlite3.Connection,
    plan_id: int,
    decision: str,
    actor: str = "老板",
    note: str = "",
) -> dict[str, Any]:
    decision = str(decision or "").strip().lower()
    aliases = {"approve": "approved", "reject": "rejected"}
    decision = aliases.get(decision, decision)
    if decision not in {"approved", "rejected"}:
        raise ValueError("计划决定必须是 approved 或 rejected")
    row = conn.execute("SELECT * FROM task_plans WHERE id = ?", (plan_id,)).fetchone()
    if row is None:
        raise ValueError("执行计划不存在")
    if row["status"] != "draft":
        raise ValueError("只有草稿计划可以审批")
    task_id = int(row["task_id"])
    note = str(note or "").strip()
    now = now_iso()
    if decision == "approved":
        conn.execute(
            "UPDATE task_plans SET status = 'superseded' WHERE task_id = ? AND status = 'approved' AND id <> ?",
            (task_id, plan_id),
        )
        conn.execute(
            "UPDATE task_plans SET status = 'approved', review_note = ?, approved_at = ? WHERE id = ?",
            (note, now, plan_id),
        )
    else:
        conn.execute(
            "UPDATE task_plans SET status = 'rejected', review_note = ?, approved_at = '' WHERE id = ?",
            (note, plan_id),
        )
    message = f"执行计划 #{plan_id}：{decision}" + (f"；说明：{note}" if note else "")
    add_event(conn, task_id, actor, f"plan_{decision}", message)
    add_trace_span(
        conn,
        task_id,
        "plan",
        f"plan_{decision}",
        actor=actor,
        status=decision,
        metadata={"plan_id": plan_id, "note": note[:200]},
    )
    plan = get_task_plan(conn, plan_id)
    if plan is None:
        raise ValueError("计划更新失败")
    return plan


def _latest_approved_plan(conn: sqlite3.Connection, task_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM task_plans WHERE task_id = ? AND status = 'approved' ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def get_approval(conn: sqlite3.Connection, approval_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    try:
        item["payload"] = json.loads(item.get("payload_json") or "{}")
    except json.JSONDecodeError:
        item["payload"] = {}
    return item


def create_approval(
    conn: sqlite3.Connection,
    task_id: int,
    gate_type: str,
    reason: str,
    *,
    payload: dict[str, Any] | None = None,
    risk_level: str = "medium",
    requested_by: str = "平台调度",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    gate_type = str(gate_type or "").strip()
    reason = str(reason or "").strip()
    if not gate_type:
        raise ValueError("审批类型不能为空")
    if not reason:
        raise ValueError("审批原因不能为空")
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO approvals(task_id, gate_type, status, reason, requested_by, created_at, "
        "risk_level, payload_json, resume_state_json) VALUES(?, ?, 'pending', ?, ?, ?, ?, ?, ?)",
        (
            task_id,
            gate_type,
            reason,
            requested_by,
            now,
            str(risk_level or "medium"),
            json.dumps(payload or {}, ensure_ascii=False),
            "{}",
        ),
    )
    approval_id = int(cur.lastrowid)
    add_event(conn, task_id, requested_by, "approval_requested", f"{gate_type} 等待老板审批：{reason}")
    add_trace_span(
        conn,
        task_id,
        "approval",
        "approval_requested",
        actor=requested_by,
        status="pending",
        metadata={"approval_id": approval_id, "gate_type": gate_type, "risk_level": risk_level},
    )
    approval = get_approval(conn, approval_id)
    if approval is None:
        raise ValueError("审批请求保存失败")
    return approval


def decide_approval(
    conn: sqlite3.Connection,
    approval_id: int,
    decision: str,
    actor: str = "老板",
    note: str = "",
) -> dict[str, Any]:
    decision = str(decision or "").strip().lower()
    decision = {"approve": "approved", "reject": "rejected"}.get(decision, decision)
    if decision not in {"approved", "rejected"}:
        raise ValueError("审批决定必须是 approved 或 rejected")
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    if row is None:
        raise ValueError("审批请求不存在")
    if row["status"] != "pending":
        raise ValueError("这条审批已经处理过")
    task_id = int(row["task_id"])
    note = str(note or "").strip()
    now = now_iso()
    conn.execute(
        "UPDATE approvals SET status = ?, decided_by = ?, decision_note = ?, decided_at = ? WHERE id = ?",
        (decision, actor, note, now, approval_id),
    )
    add_event(
        conn,
        task_id,
        actor,
        f"approval_{decision}",
        f"{row['gate_type']}：{decision}" + (f"；说明：{note}" if note else ""),
    )
    add_trace_span(
        conn,
        task_id,
        "approval",
        "approval_decided",
        actor=actor,
        status=decision,
        metadata={"approval_id": approval_id, "gate_type": row["gate_type"], "note": note[:200]},
    )
    approval = get_approval(conn, approval_id)
    if approval is None:
        raise ValueError("审批更新失败")
    return approval


def _handoff_query() -> str:
    return """
        SELECT h.*, fr.name AS from_role_name, tr.name AS to_role_name
        FROM handoffs h
        LEFT JOIN roles fr ON fr.id = h.from_role_id
        LEFT JOIN roles tr ON tr.id = h.to_role_id
    """


def get_handoff(conn: sqlite3.Connection, handoff_id: int) -> dict[str, Any] | None:
    row = conn.execute(_handoff_query() + " WHERE h.id = ?", (handoff_id,)).fetchone()
    if row is None:
        return None
    item = dict(row)
    item["artifacts"] = _decode_json_list(item.get("artifacts_json"))
    try:
        item["context"] = json.loads(item.get("context_json") or "{}")
    except json.JSONDecodeError:
        item["context"] = {}
    return item


def create_handoff(
    conn: sqlite3.Connection,
    task_id: int,
    to_role_id: int,
    reason: str,
    *,
    objective: str = "",
    constraints: str = "",
    artifacts: list[str] | None = None,
    context: dict[str, Any] | None = None,
    actor: str = "老板",
    from_role_id: int | None = None,
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    to_role = get_role(conn, int(to_role_id))
    if to_role is None:
        raise ValueError("接手岗位不存在")
    from_id = from_role_id or task.get("owner_role_id")
    from_role = get_role(conn, int(from_id)) if from_id else None
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("交接原因不能为空")
    objective = str(objective or "").strip()
    constraints = str(constraints or "").strip()
    artifacts = [str(item).strip() for item in (artifacts or []) if str(item).strip()]
    context = context if isinstance(context, dict) else {}
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO handoffs(task_id, from_role_id, to_role_id, reason, objective, constraints, "
        "artifacts_json, context_json, status, created_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
        (
            task_id,
            int(from_id) if from_id else None,
            int(to_role_id),
            reason,
            objective,
            constraints,
            json.dumps(artifacts, ensure_ascii=False),
            json.dumps(context, ensure_ascii=False),
            now,
        ),
    )
    handoff_id = int(cur.lastrowid)
    from_name = from_role["name"] if from_role else "未分配"
    add_event(conn, task_id, actor, "handoff_created", f"{from_name} → {to_role['name']}：{reason}")
    add_trace_span(
        conn,
        task_id,
        "handoff",
        "handoff_created",
        actor=actor,
        metadata={
            "handoff_id": handoff_id,
            "from_role_key": from_role["key"] if from_role else "",
            "to_role_key": to_role["key"],
            "reason": reason[:200],
        },
    )
    handoff = get_handoff(conn, handoff_id)
    if handoff is None:
        raise ValueError("交接保存失败")
    return handoff


def decide_handoff(
    conn: sqlite3.Connection,
    handoff_id: int,
    decision: str,
    actor: str = "老板",
    note: str = "",
) -> dict[str, Any]:
    decision = str(decision or "").strip().lower()
    decision = {"approve": "approved", "reject": "rejected"}.get(decision, decision)
    if decision not in {"approved", "rejected"}:
        raise ValueError("交接决定必须是 approved 或 rejected")
    row = conn.execute("SELECT * FROM handoffs WHERE id = ?", (handoff_id,)).fetchone()
    if row is None:
        raise ValueError("交接记录不存在")
    if row["status"] != "pending":
        raise ValueError("这条交接已经处理过")
    task_id = int(row["task_id"])
    to_role = get_role(conn, int(row["to_role_id"]))
    to_name = to_role["name"] if to_role else "接手岗位"
    note = str(note or "").strip()
    now = now_iso()
    if decision == "approved":
        conn.execute(
            "UPDATE tasks SET owner_role_id = ?, updated_at = ? WHERE id = ?",
            (int(row["to_role_id"]), now, task_id),
        )
    conn.execute(
        "UPDATE handoffs SET status = ?, decision_note = ?, decided_at = ? WHERE id = ?",
        (decision, note, now, handoff_id),
    )
    suffix = f"；说明：{note}" if note else ""
    add_event(
        conn,
        task_id,
        actor,
        f"handoff_{decision}",
        f"交接 #{handoff_id} → {to_name}：{decision}{suffix}",
    )
    add_trace_span(
        conn,
        task_id,
        "handoff",
        f"handoff_{decision}",
        actor=actor,
        status=decision,
        metadata={"handoff_id": handoff_id, "to_role": to_name, "note": note[:200]},
    )
    handoff = get_handoff(conn, handoff_id)
    if handoff is None:
        raise ValueError("交接更新失败")
    return handoff


def create_context_snapshot(
    conn: sqlite3.Connection,
    task_id: int,
    actor: str = "平台调度",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    role = get_role(conn, int(task["owner_role_id"])) if task.get("owner_role_id") else None
    active_rules = _active_rules_for_task(conn, task, role) if role else []
    lines = [
        f"【最小上下文｜任务 #{task_id}】{task['title']}",
        f"主负责人：{role['name'] if role else '未分配'}",
        f"目标：{str(task.get('description') or '').strip()}",
        f"验收标准：{task.get('acceptance_criteria') or '未填写'}",
    ]
    optional = [
        ("交付格式", task.get("output_format")),
        ("不做范围", task.get("out_of_scope")),
        ("成本上限 / 额度", task.get("cost_limit")),
        ("停止条件", task.get("stop_condition")),
        ("上下文引用", task.get("context_refs")),
    ]
    for label, value in optional:
        if str(value or "").strip():
            lines.append(f"{label}：{str(value).strip()}")
    if active_rules:
        refs = "、".join(
            str(item.get("content") or "").splitlines()[0].strip("【】")
            for item in active_rules
        )
        lines.append(f"生效规则：{refs}")
    content = "\n".join(lines).strip()[:6000]
    cur = conn.execute(
        "INSERT INTO context_snapshots(task_id, content, rule_ids_json, created_at) VALUES(?, ?, ?, ?)",
        (task_id, content, json.dumps([item["id"] for item in active_rules]), now_iso()),
    )
    snapshot_id = int(cur.lastrowid)
    add_event(conn, task_id, actor, "context_snapshot_created", f"生成最小上下文 #{snapshot_id}")
    add_trace_span(conn, task_id, "context", "context_snapshot_created", actor=actor, metadata={"snapshot_id": snapshot_id})
    row = conn.execute("SELECT * FROM context_snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    if row is None:
        raise ValueError("上下文保存失败")
    result = dict(row)
    result["rule_ids"] = json.loads(result.get("rule_ids_json") or "[]")
    return result


def _latest_context_snapshot(conn: sqlite3.Connection, task_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM context_snapshots WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def transition_task(
    conn: sqlite3.Connection,
    task_id: int,
    action: str,
    actor: str = "老板",
    message: str = "",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    if action not in ACTION_TRANSITIONS:
        raise ValueError("不支持的流转动作")
    from_status, to_status, label = ACTION_TRANSITIONS[action]
    if task["status"] != from_status:
        raise ValueError(
            f"当前状态是“{STATUS_LABELS.get(task['status'], task['status'])}”，不能执行“{label}”"
        )
    message = message.strip()
    if action in {"reject", "return_to_owner"} and not message:
        raise ValueError("打回必须填写原因")
    if action == "submit" and task.get("plan_required") and _latest_approved_plan(conn, task_id) is None:
        raise ValueError("任务设置了“先审批计划”：请先提交计划并由老板批准，再提交确认")
    risk_flags = task.get("risk_flags") or []
    if action == "start" and risk_flags:
        missing = [
            flag for flag in risk_flags
            if conn.execute(
                "SELECT 1 FROM approvals WHERE task_id = ? AND gate_type = ? AND status = 'approved' LIMIT 1",
                (task_id, flag),
            ).fetchone() is None
        ]
        if missing:
            labels = "、".join(
                next((item["label"] for item in RISK_FLAGS if item["key"] == flag), flag)
                for flag in missing
            )
            raise ValueError(f"任务带高风险动作（{labels}），请先在审批区由老板批准后再开始执行")
    conn.execute(
        "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
        (to_status, now_iso(), task_id),
    )
    event_message = f"{label}：{from_status} -> {to_status}"
    if message:
        event_message += f"；说明：{message}"
    add_event(conn, task_id, actor, "status_changed", event_message)
    add_trace_span(
        conn,
        task_id,
        "workflow",
        "status_changed",
        actor=actor,
        metadata={"action": action, "from": from_status, "to": to_status, "message": message[:300]},
    )
    if action == "start" and risk_flags:
        add_trace_span(
            conn,
            task_id,
            "guardrail",
            "risk_approval_check",
            actor="平台调度",
            status="passed",
            metadata={"risk_flags": risk_flags},
        )
    if action == "archive":
        add_trace_span(
            conn,
            task_id,
            "guardrail",
            "output_check",
            actor="平台调度",
            status="passed",
            metadata={"acceptance_criteria": str(task.get("acceptance_criteria") or "")[:200]},
        )
        create_experience_card(conn, task_id)
    return get_task(conn, task_id) or task


def soft_delete_task(
    conn: sqlite3.Connection,
    task_id: int,
    actor: str = "老板",
    reason: str = "",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务已经在回收站")
    now = now_iso()
    conn.execute(
        "UPDATE tasks SET deleted_at = ?, updated_at = ? WHERE id = ?",
        (now, now, task_id),
    )
    reason = reason.strip()
    message = "移入回收站" + (f"：{reason}" if reason else "")
    add_event(conn, task_id, actor, "deleted", message)
    return get_task(conn, task_id) or task


def restore_task(conn: sqlite3.Connection, task_id: int, actor: str = "老板") -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if not task.get("deleted_at"):
        raise ValueError("任务不在回收站")
    now = now_iso()
    conn.execute(
        "UPDATE tasks SET deleted_at = '', updated_at = ? WHERE id = ?",
        (now, task_id),
    )
    add_event(conn, task_id, actor, "restored", "从回收站恢复")
    return get_task(conn, task_id) or task


def permanent_delete_task(
    conn: sqlite3.Connection,
    task_id: int,
    confirm_title: str,
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if not task.get("deleted_at"):
        raise ValueError("只能永久删除回收站里的任务")
    if str(confirm_title).strip() != task["title"]:
        raise ValueError("确认标题不匹配，未删除")
    title = task["title"]
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return {"id": task_id, "title": title}


_IMAGE_TASK_HINTS = (
    "图像", "图片", "出图", "做图", "画一张", "封面", "头像", "图标",
    "海报", "插画", "配图", "seedream", "logo",
)


def _task_has_image_intent(task: dict[str, Any]) -> bool:
    text = " ".join(
        str(task.get(key) or "")
        for key in ("title", "description", "output_format", "acceptance_criteria")
    ).lower()
    return any(hint in text for hint in _IMAGE_TASK_HINTS)


def _active_rules_for_task(
    conn: sqlite3.Connection,
    task: dict[str, Any],
    role: dict[str, Any],
) -> list[dict[str, Any]]:
    if role.get("key") not in {"codex", "doubao"} or not _task_has_image_intent(task):
        return []
    return list_active_rules(conn, scope="image")


WORKFLOW_TEMPLATE_HINTS: dict[str, list[str]] = {
    "video_edit": [
        "先 probe 源素材，再自动粗剪；所有粗剪和导出只写副本，不覆盖原素材。",
        "自动粗剪可用 scripts/video_workflow.py rough-cut；无损切段用 lossless-cut；精剪在 Shotcut 或 Kdenlive 完成。",
        "交付写清源素材、粗剪结果、精剪工程、最终成片和验收证据。",
    ],
    "subtitle_workflow": [
        "先抽音轨；faster-whisper 模型大小需老板确认，脚本 scripts/subtitle_workflow.py 默认不自动下载模型。",
        "自动字幕必须人工校对断句、错字、术语时间轴；声音克隆默认关闭，未经批准不得启用。",
        "交付同时保留可编辑 SRT／ASS 和最终成片，并记录使用的模型与语言。",
    ],
    "image_post": [
        "原图只读；scripts/image_post_workflow.py 可做尺寸、格式转换和可选去背景；rembg／Upscayl 未安装时明确标记未执行。",
        "精确文字、Logo、品牌色用本地 HTML／PS／字体排版；放大前先确认是否真的需要。",
        "交付保留原图、处理后副本和验收记录，不覆盖原件。",
    ],
    "blender_task": [
        "用 scripts/blender_workflow.py 在副本上运行 Blender 脚本，保留原始 .blend 与运行日志。",
        "渲染多角度自检图后人工检查；不启用第三方付费插件或 Premium 功能。",
        "交付写清脚本、工程文件、渲染图、版本和未解决项。",
    ],
    "handoff_task": [
        "交接使用结构化字段：原因、目标、约束、已有产物、需要回传的结果；不要把整段聊天原样转交。",
        "交接被老板确认后才变更主负责人；原任务卡、产物和事件记录保留。",
    ],
}


def build_task_packet(
    task: dict[str, Any],
    role: dict[str, Any],
    active_rules: list[dict[str, Any]] | None = None,
    *,
    plan_text: str = "",
    context_text: str = "",
) -> str:
    risks = "、".join(
        item["label"] for item in RISK_FLAGS if item["key"] in task.get("risk_flags", [])
    ) or "无特殊标记，但默认红线仍需遵守"
    lines = [
        f"【任务卡 #{task['id']}】{task['title']}",
        f"岗位：{role['name']}（{role['role_title']}）",
        f"一句话职责：{role['summary']}",
    ]
    if role["key"] == "doubao":
        lines.extend([
            "",
            "【豆包创意/提示词补充规则】",
            "你是内容运营/图像创意岗：负责图像创意、视觉方案、出图提示词和画面建议；不负责最终出图和后期成片。",
            "图像任务先交最多 3 个创意或提示词方案，写清主体、环境、风格、颜色、光影、构图、尺寸或比例、避免项和待核实项。",
            "只使用免费文本模型出文案、图像创意和提示词；不调用 Seedream/Seedance 生成模型、不消耗图像/视频额度，不声称已经生成图片；实际出图交给 Codex 用免费 Seedream。",
        ])
    if role["key"] == "codex":
        lines.extend([
            "",
            "【Codex 免费出图/本地后期补充规则】",
            "图像任务由 Codex 负责全流程：结合豆包创意补全出图提示词，调用免费 Seedream（如 Doubao-Seedream-4.0）生成并下载保存，再用本机 Photoshop 2024 / ffmpeg 做裁切、尺寸/格式转换、压缩、封面排版和批量导出。",
            "图像生成遵守 free_only，不自动切付费；视频生成已按要求停用，不调用视频模型；购买/订阅、访问新账号或对外发布前先问老板。",
            "交付写清实际模型、规格、tokens、耗时、原始生成文件、后期成品、原路径、输出副本和未解决项；保留原始文件，不覆盖原件。",
        ])
    template_hints = WORKFLOW_TEMPLATE_HINTS.get(str(task.get("template_key") or ""))
    if template_hints:
        lines.extend(["", "【工作流提示】", *template_hints])
    boundary_lines = []
    if task.get("plan_required"):
        boundary_lines.append("执行前必须先让老板批准执行计划。")
    for label, key in (
        ("不做什么", "out_of_scope"),
        ("成本上限 / 额度", "cost_limit"),
        ("停止条件", "stop_condition"),
        ("上下文引用", "context_refs"),
    ):
        value = str(task.get(key) or "").strip()
        if value:
            boundary_lines.append(f"{label}：{value}")
    if boundary_lines:
        lines.extend(["", "【执行边界】", *boundary_lines])
    lines.extend([
        "",
        "【任务需求】",
        task["description"].strip(),
        "",
        "【交付格式】",
        task.get("output_format") or "用简体中文、大白话交付；先给结论，再给依据和未解决问题。",
        "",
        "【验收标准】",
        task.get("acceptance_criteria") or "结果可核对、来源清楚、明确标注未完成或不确定项。",
        "",
        "【审批门 / 风险标记】",
        risks,
        "",
        "【岗位边界】",
        "不拍板、不擅自对外发布、不花钱、不删除、不安装软件；需要这些动作先停下来问老板。",
        "不清楚时一次只问一个问题，并给编号选项和推荐；拿不准的写进“待我拍板”。",
        "",
    ])
    if context_text.strip():
        lines.extend(["【最小上下文包】", context_text.strip(), ""])
    if plan_text.strip():
        lines.extend(["【已批准计划】", plan_text.strip(), ""])
    if active_rules:
        lines.append("【当前生效 SOP】")
        for rule in active_rules:
            scope = str(rule.get("scope") or "global")
            lines.append(f"[{scope}]")
            lines.append(str(rule.get("content") or "").strip())
            lines.append("")
    lines.extend([
        "【本次输出】",
        "请把结果直接贴在平台的任务详情里；如果有文件，写清文件路径和摘要。",
    ])
    return "\n".join(lines).strip() + "\n"


def generate_packet(conn: sqlite3.Connection, task_id: int) -> str:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    if not task.get("owner_role_id"):
        raise ValueError("任务没有主负责人")
    role = get_role(conn, int(task["owner_role_id"]))
    if role is None:
        raise ValueError("主负责人岗位不存在")
    active_rules = _active_rules_for_task(conn, task, role)
    plan = _latest_approved_plan(conn, task_id)
    context = _latest_context_snapshot(conn, task_id)
    if context is None:
        context = create_context_snapshot(conn, task_id, actor="平台调度")
    content = build_task_packet(
        task,
        role,
        active_rules,
        plan_text=str(plan.get("content") or "") if plan else "",
        context_text=str(context.get("content") or ""),
    )
    conn.execute(
        "INSERT INTO task_packets(task_id, role_key, content, created_at) VALUES(?, ?, ?, ?)",
        (task_id, role["key"], content, now_iso()),
    )
    add_event(conn, task_id, "平台调度", "packet_generated", f"生成 {role['name']} 任务包")
    add_trace_span(
        conn,
        task_id,
        "packet",
        "packet_generated",
        actor="平台调度",
        metadata={
            "role_key": role["key"],
            "plan_id": plan["id"] if plan else None,
            "context_id": context["id"] if context else None,
        },
    )
    return content


def register_delivery(
    conn: sqlite3.Connection,
    task_id: int,
    actor: str,
    summary: str,
    artifact_path: str = "",
    kind: str = "result",
) -> dict[str, Any]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    if task.get("deleted_at"):
        raise ValueError("任务在回收站，请先恢复")
    summary = summary.strip()
    artifact_path = artifact_path.strip()
    if not summary:
        raise ValueError("交付说明不能为空")
    now = now_iso()
    if artifact_path:
        conn.execute(
            "INSERT INTO artifacts(task_id, role_name, kind, path, summary, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?)",
            (task_id, actor or task.get("owner_name") or "", kind, artifact_path, summary, now),
        )
    add_event(conn, task_id, actor or task.get("owner_name") or "执行岗位", "delivery", summary)
    add_trace_span(
        conn,
        task_id,
        "delivery",
        "delivery_registered",
        actor=actor or task.get("owner_name") or "执行岗位",
        metadata={"artifact_path": artifact_path, "kind": kind},
    )
    if task["status"] == "in_progress":
        conn.execute(
            "UPDATE tasks SET status = 'pending_review', updated_at = ? WHERE id = ?",
            (now, task_id),
        )
        add_event(conn, task_id, "平台调度", "status_changed", "收到交付，进入待复核")
    return get_task(conn, task_id) or task


def dashboard_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    total_tasks = int(
        conn.execute("SELECT COUNT(*) FROM tasks WHERE COALESCE(deleted_at, '') = ''").fetchone()[0]
    )
    trash_count = int(
        conn.execute("SELECT COUNT(*) FROM tasks WHERE COALESCE(deleted_at, '') != ''").fetchone()[0]
    )
    role_count = int(conn.execute("SELECT COUNT(*) FROM roles").fetchone()[0])
    counts = {
        row["status"]: int(row["count"])
        for row in conn.execute(
            "SELECT status, COUNT(*) AS count FROM tasks "
            "WHERE COALESCE(deleted_at, '') = '' GROUP BY status"
        ).fetchall()
    }
    return {
        "total_tasks": total_tasks,
        "trash_count": trash_count,
        "role_count": role_count,
        "status_counts": counts,
        "active_tasks": sum(
            counts.get(status, 0)
            for status in ("pending_confirmation", "pending_execution", "in_progress", "pending_review")
        ),
        "pending_boss": counts.get("pending_boss", 0) + counts.get("pending_approval", 0),
        "archived": counts.get("archived", 0),
    }


def list_team_roles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    roles = list_roles(conn)
    counts = {
        row["role_key"]: int(row["count"])
        for row in conn.execute(
            "SELECT role_key, COUNT(*) AS count FROM chat_message_mentions GROUP BY role_key"
        ).fetchall()
    }
    for role in roles:
        role["mention_count"] = counts.get(role["key"], 0)
    return roles


def _resolve_mentions(
    conn: sqlite3.Connection,
    content: str,
    mentions: list[str] | None = None,
    auto_detect: bool = True,
) -> list[dict[str, Any]]:
    roles = list_roles(conn)
    by_key = {role["key"]: role for role in roles}
    chosen: list[dict[str, Any]] = []
    seen: set[str] = set()

    if mentions and "all" in mentions:
        chosen = list(roles)
        seen = {role["key"] for role in roles}
    elif mentions:
        for key in mentions:
            if key in by_key and key not in seen:
                chosen.append(by_key[key])
                seen.add(key)
    elif auto_detect:
        lower = content.lower()
        if "@所有人" in content:
            chosen = list(roles)
            seen = {role["key"] for role in roles}
        else:
            for role in sorted(roles, key=lambda item: len(item["name"]), reverse=True):
                token = ("@" + role["name"]).lower()
                if token in lower and role["key"] not in seen:
                    chosen.append(role)
                    seen.add(role["key"])

    chosen.sort(key=lambda item: item["sort_order"])
    return chosen


def requires_multi_confirmation(
    conn: sqlite3.Connection,
    content: str,
    mentions: list[str] | None = None,
) -> bool:
    """SOP-CHAT-01: 3+ agents in one message require explicit confirmation."""
    return len(_resolve_mentions(conn, content, mentions or None, True)) >= 3


def _message_with_mentions(conn: sqlite3.Connection, message_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        return None
    message = dict(row)
    if message.get("related_task_id"):
        message["task_url"] = f"/tasks/{message['related_task_id']}"
    else:
        message["task_url"] = None
    mention_rows = conn.execute(
        """
        SELECT r.key, r.name, r.role_title, r.sort_order
        FROM chat_message_mentions mm
        JOIN roles r ON r.key = mm.role_key
        WHERE mm.message_id = ?
        ORDER BY r.sort_order ASC
        """,
        (message_id,),
    ).fetchall()
    message["mentions"] = [
        {
            **dict(item),
            "handle": "@" + item["name"],
            "avatar": ROLE_AVATARS.get(item["key"], "/static/avatars/boss.svg"),
            "accent": ROLE_ACCENTS.get(item["key"], "#60a5fa"),
        }
        for item in mention_rows
    ]
    return message


def _chat_job_query() -> str:
    return """
        SELECT j.*, r.name AS role_name, r.role_title, r.sort_order
        FROM chat_agent_jobs j
        LEFT JOIN roles r ON r.key = j.role_key
    """


def _decorate_chat_job(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    job = dict(row)
    role_name = str(job.get("role_name") or job.get("sender") or "")
    job["role_name"] = role_name
    job["handle"] = "@" + role_name if role_name else ""
    job["avatar"] = ROLE_AVATARS.get(
        str(job.get("role_key") or ""),
        "/static/avatars/official/platform_dispatcher.png",
    )
    job["accent"] = ROLE_ACCENTS.get(str(job.get("role_key") or ""), "#60a5fa")
    return job


def create_chat_job(
    conn: sqlite3.Connection,
    message_id: int,
    role: dict[str, Any],
) -> dict[str, Any]:
    now = now_iso()
    conn.execute(
        "INSERT OR IGNORE INTO chat_agent_jobs(message_id, role_key, sender, status, created_at) "
        "VALUES(?, ?, ?, 'queued', ?)",
        (message_id, role["key"], role["name"], now),
    )
    row = conn.execute(
        _chat_job_query() + " WHERE j.message_id = ? AND j.role_key = ?",
        (message_id, role["key"]),
    ).fetchone()
    if row is None:
        raise ValueError("创建自动回复任务失败")
    return _decorate_chat_job(row)


def get_chat_job(conn: sqlite3.Connection, job_id: int) -> dict[str, Any] | None:
    row = conn.execute(_chat_job_query() + " WHERE j.id = ?", (job_id,)).fetchone()
    return _decorate_chat_job(row) if row is not None else None


def list_chat_jobs(
    conn: sqlite3.Connection,
    active_only: bool = True,
    message_id: int = 0,
    limit: int = 100,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if active_only:
        clauses.append("j.status IN ('queued', 'running')")
    if message_id:
        clauses.append("j.message_id = ?")
        params.append(int(message_id))
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(int(limit), 500)))
    rows = conn.execute(
        _chat_job_query() + where + " ORDER BY j.id ASC LIMIT ?",
        tuple(params),
    ).fetchall()
    return [_decorate_chat_job(row) for row in rows]


def mark_chat_job_running(conn: sqlite3.Connection, job_id: int) -> None:
    conn.execute(
        "UPDATE chat_agent_jobs SET status = 'running', "
        "started_at = CASE WHEN started_at = '' THEN ? ELSE started_at END "
        "WHERE id = ? AND status IN ('queued', 'running')",
        (now_iso(), job_id),
    )


def complete_chat_job(
    conn: sqlite3.Connection,
    job_id: int,
    content: str,
    model: str = "",
    total_tokens: int | None = None,
    cost_usd: float | None = None,
    duration_ms: int = 0,
) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM chat_agent_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None or row["status"] not in ("queued", "running"):
        return None
    role = get_role_by_key(conn, str(row["role_key"]))
    sender = role["name"] if role is not None else str(row["sender"])
    reply = create_chat_message(
        conn,
        content=content,
        mentions=[],
        sender=sender,
        kind="agent_reply",
        auto_detect_mentions=False,
    )
    conn.execute(
        "UPDATE chat_agent_jobs SET status = 'succeeded', reply_message_id = ?, model = ?, "
        "total_tokens = ?, cost_usd = ?, duration_ms = ?, error_type = '', error_message = '', "
        "finished_at = ? WHERE id = ?",
        (
            reply["id"],
            model,
            total_tokens,
            cost_usd,
            int(duration_ms or 0),
            now_iso(),
            job_id,
        ),
    )
    return reply


def fail_chat_job(
    conn: sqlite3.Connection,
    job_id: int,
    error_type: str,
    error_message: str,
    model: str = "",
    duration_ms: int = 0,
) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM chat_agent_jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None or row["status"] not in ("queued", "running"):
        return None
    role = get_role_by_key(conn, str(row["role_key"]))
    role_name = role["name"] if role is not None else str(row["sender"])
    safe_message = re.sub(r"\s+", " ", str(error_message or "自动回复失败")).strip()[:300]
    notice = create_chat_message(
        conn,
        content=f"{role_name} 暂时没能回复：{safe_message}",
        mentions=[],
        sender="平台调度",
        kind="agent_error",
        auto_detect_mentions=False,
    )
    conn.execute(
        "UPDATE chat_agent_jobs SET status = 'failed', model = ?, error_type = ?, "
        "error_message = ?, duration_ms = ?, finished_at = ? WHERE id = ?",
        (
            model,
            str(error_type or "internal_error"),
            safe_message,
            int(duration_ms or 0),
            now_iso(),
            job_id,
        ),
    )
    return notice


def create_chat_message(
    conn: sqlite3.Connection,
    content: str,
    mentions: list[str] | None = None,
    sender: str = "老板",
    thread_key: str = "team",
    kind: str = "chat",
    related_task_id: int | None = None,
    auto_detect_mentions: bool = True,
) -> dict[str, Any]:
    content = str(content or "").strip()
    if not content:
        raise ValueError("消息不能为空")
    if len(content) > 4000:
        raise ValueError("单条消息最多 4000 字")
    sender = str(sender or "老板").strip() or "老板"
    selected = _resolve_mentions(conn, content, mentions, auto_detect_mentions)
    cur = conn.execute(
        "INSERT INTO chat_messages(thread_key, sender, content, kind, related_task_id, created_at) "
        "VALUES(?, ?, ?, ?, ?, ?)",
        (thread_key, sender, content, kind, related_task_id, now_iso()),
    )
    message_id = int(cur.lastrowid)
    for role in selected:
        conn.execute(
            "INSERT OR IGNORE INTO chat_message_mentions(message_id, role_key) VALUES(?, ?)",
            (message_id, role["key"]),
        )
    message = _message_with_mentions(conn, message_id)
    if message is None:
        raise ValueError("消息保存失败")
    return message


def list_chat_messages(
    conn: sqlite3.Connection,
    after_id: int = 0,
    limit: int = 200,
    thread_key: str = "team",
) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 500))
    if after_id > 0:
        rows = conn.execute(
            "SELECT id FROM chat_messages WHERE thread_key = ? AND id > ? ORDER BY id ASC LIMIT ?",
            (thread_key, after_id, limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id FROM chat_messages WHERE thread_key = ? ORDER BY id DESC LIMIT ?",
            (thread_key, limit),
        ).fetchall()
        rows = list(reversed(rows))
    messages = []
    for row in rows:
        message = _message_with_mentions(conn, int(row["id"]))
        if message is not None:
            messages.append(message)
    return messages


def _clean_card_text(value: Any, limit: int = 300) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:limit]


def get_experience_card(conn: sqlite3.Connection, card_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM experience_cards WHERE id = ?", (card_id,)).fetchone()
    return dict(row) if row is not None else None


def list_experience_cards(
    conn: sqlite3.Connection,
    status: str = "",
) -> list[dict[str, Any]]:
    status = str(status or "").strip()
    if status:
        rows = conn.execute(
            "SELECT * FROM experience_cards WHERE status = ? ORDER BY id DESC",
            (status,),
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM experience_cards ORDER BY id DESC").fetchall()
    return [dict(row) for row in rows]


def _build_experience_card(conn: sqlite3.Connection, task_id: int) -> tuple[str, str]:
    task = get_task(conn, task_id)
    if task is None:
        raise ValueError("任务不存在")
    owner = task.get("owner_name") or "未分配"
    runs = task.get("runs") or []
    artifacts = task.get("artifacts") or []
    run_lines: list[str] = []
    for run in runs[:3]:
        tokens = run.get("total_tokens")
        duration = run.get("duration_ms")
        run_lines.append(
            f"- run #{run.get('id')}：{run.get('adapter')} / {run.get('model') or '未记录'} / "
            f"{run.get('status')} / tokens {tokens if tokens is not None else '未知'} / "
            f"耗时 {duration if duration is not None else '未知'} ms"
        )
    if not run_lines:
        run_lines = ["- 无执行器运行记录"]
    artifact_lines = [
        f"- {item.get('kind')}：{item.get('path')}" for item in artifacts[:5]
    ] or ["- 无产物记录"]
    steps: list[str] = []
    for event in task.get("events") or []:
        if event.get("event_type") in {"status_changed", "delivery", "doubao_run_started", "packet_generated"}:
            text = _clean_card_text(event.get("message"), 160)
            if text and text not in steps:
                steps.append(text)
    step_text = "；".join(steps[-4:]) or "按任务卡执行并由老板验收"
    failures = [run for run in runs if run.get("status") == "failed"]
    failure_text = "本次有失败记录；需补充失败处理和重试结果" if failures else "本次未记录失败"
    title = f"候选经验卡：{task['title']}"
    content = "\n".join(
        [
            f"【候选经验卡｜来自任务 #{task_id}】{task['title']}",
            f"名称：{task['title']}经验卡",
            f"适用场景：{owner} 负责的“{task['title']}”同类任务（模板：{task.get('template_key') or 'custom'}）",
            "不适用场景：草案、回收站任务、无产物或无验收记录的一次性任务。",
            f"输入：{_clean_card_text(task.get('description'))}",
            f"输出：{_clean_card_text(task.get('acceptance_criteria') or task.get('output_format') or '见任务卡产物')}",
            f"步骤（从执行记录自动提取）：{_clean_card_text(step_text, 500)}",
            f"成本上限／额度模式：按任务卡执行；实际记录：{_clean_card_text('；'.join(run_lines), 500)}",
            f"验收标准：{_clean_card_text(task.get('acceptance_criteria') or '见任务卡', 300)}；本次状态：已归档",
            f"失败处理：{failure_text}",
            f"来源任务／日期／证据：任务 #{task_id}，{task.get('updated_at') or task.get('created_at') or ''}；产物：{_clean_card_text('；'.join(artifact_lines), 500)}",
            "置信度：低（目前仅本次样本；同类再成功 2～3 次后再考虑升级为正式 SOP）",
            "待老板决定：Accepted / Rejected / Backlog；批准后才进规则库。",
        ]
    )
    return title, content


def create_experience_card(conn: sqlite3.Connection, task_id: int) -> dict[str, Any] | None:
    existing = conn.execute(
        "SELECT id FROM experience_cards WHERE task_id = ? ORDER BY id DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if existing is not None:
        return get_experience_card(conn, int(existing["id"]))
    title, content = _build_experience_card(conn, task_id)
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO experience_cards(task_id, title, content, status, created_at) "
        "VALUES(?, ?, ?, 'pending_review', ?)",
        (task_id, title, content, now),
    )
    card_id = int(cur.lastrowid)
    add_event(conn, task_id, "平台调度", "experience_card_created", f"生成候选经验卡 #{card_id}")
    add_trace_span(
        conn,
        task_id,
        "learning",
        "experience_card_created",
        actor="平台调度",
        metadata={"card_id": card_id},
    )
    create_chat_message(
        conn,
        content=f"任务卡 #{task_id} 已归档，已自动生成候选经验卡 #{card_id}，等你标记 Accepted／Rejected／Backlog。",
        mentions=[],
        sender="平台调度",
        kind="experience_candidate",
        related_task_id=task_id,
        auto_detect_mentions=False,
    )
    return get_experience_card(conn, card_id)


def decide_experience_card(
    conn: sqlite3.Connection,
    card_id: int,
    decision: str,
    note: str = "",
) -> dict[str, Any]:
    decision = str(decision or "").strip().lower()
    if decision not in {"accepted", "rejected", "backlog"}:
        raise ValueError("决定必须是 accepted、rejected 或 backlog")
    row = conn.execute("SELECT * FROM experience_cards WHERE id = ?", (card_id,)).fetchone()
    if row is None:
        raise ValueError("候选经验卡不存在")
    if row["status"] != "pending_review":
        raise ValueError("候选经验卡已经处理过")
    note = str(note or "").strip()
    now = now_iso()
    rule_id: int | None = None
    if decision == "accepted":
        rule_content = str(row["content"]).strip()
        if note:
            rule_content += f"\n【老板决定】Accepted；说明：{note}"
        else:
            rule_content += "\n【老板决定】Accepted"
        cur = conn.execute(
            "INSERT INTO rules(role_key, scope, content, source_task_id, status, effective_date, created_at) "
            "VALUES('', 'experience', ?, ?, 'draft', '', ?)",
            (rule_content, row["task_id"], now),
        )
        rule_id = int(cur.lastrowid)
    conn.execute(
        "UPDATE experience_cards SET status = ?, decision_note = ?, promoted_rule_id = ?, decided_at = ? "
        "WHERE id = ?",
        (decision, note, rule_id, now, card_id),
    )
    if row["task_id"] is not None:
        suffix = f"；说明：{note}" if note else ""
        add_event(
            conn,
            int(row["task_id"]),
            "老板",
            f"experience_{decision}",
            f"候选经验卡 #{card_id}：{decision}{suffix}",
        )
        add_trace_span(
            conn,
            int(row["task_id"]),
            "learning",
            f"experience_card_{decision}",
            actor="老板",
            status=decision,
            metadata={"card_id": card_id, "rule_id": rule_id},
        )
    card = get_experience_card(conn, card_id)
    if card is None:
        raise ValueError("候选经验卡更新失败")
    return card


def handle_team_message(
    conn: sqlite3.Connection,
    content: str,
    mentions: list[str] | None = None,
    sender: str = "老板",
) -> dict[str, Any]:
    """Save a team message. Agent replies are scheduled separately by chat_agents."""
    user_message = create_chat_message(
        conn,
        content=content,
        mentions=mentions or None,
        sender=sender,
    )
    return {
        "message": user_message,
        "platform_reply": None,
        "created_task": None,
        "jobs": [],
    }
