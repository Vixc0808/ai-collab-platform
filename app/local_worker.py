from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .config import StoragePaths, get_storage_paths
from .db import now_iso, session
from .media_workflows import (
    WorkflowError,
    _resolve_input,
    execute_media_action,
    local_workflow_specs,
)
from .services import (
    add_event,
    add_trace_span,
    create_chat_message,
    get_task,
    register_delivery,
)


LOCAL_TEMPLATES = {"video_edit", "subtitle_workflow", "image_post", "blender_task"}
MEDIA_SUFFIXES = {".mp4", ".mov", ".mkv", ".m4a", ".wav", ".mp3", ".png", ".jpg", ".jpeg", ".webp"}


def _append_log(log_path: Path, lines: list[str]) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as handle:
        for line in lines:
            handle.write(line + "\n")


def _primary_artifact(outputs: list[str]) -> str:
    existing = [item for item in outputs if item and Path(item).exists()]
    for item in existing:
        if Path(item).suffix.lower() in MEDIA_SUFFIXES:
            return item
    return existing[0] if existing else (outputs[0] if outputs else "")


def _actor_name(task: dict[str, Any]) -> str:
    return str(task.get("owner_name") or "执行岗位")


def _record_failure(
    paths: StoragePaths,
    task_id: int,
    run_id: int,
    error_type: str,
    message: str,
    duration_ms: int,
    execute: bool,
    action: str,
    trace_span_id: int | None = None,
) -> None:
    safe_message = str(message or "本地工作流执行失败")[:1200]
    with session(paths) as conn:
        conn.execute(
            "UPDATE runs SET status='failed', exit_code=2, error_type=?, error_message=?, duration_ms=?, finished_at=? WHERE id=?",
            (error_type, safe_message, duration_ms, now_iso(), run_id),
        )
        task = get_task(conn, task_id)
        if task is not None and not task.get("deleted_at"):
            actor = _actor_name(task)
            if task.get("status") == "in_progress":
                conn.execute("UPDATE tasks SET status='failed', updated_at=? WHERE id=?", (now_iso(), task_id))
            add_event(conn, task_id, "平台调度", "local_run_failed", f"{action} 执行失败：{safe_message}")
            meta = json.dumps({"error_type": error_type, "execute": execute}, ensure_ascii=False)
            if trace_span_id:
                conn.execute(
                    "UPDATE trace_spans SET status='failed', duration_ms=?, finished_at=?, metadata_json=? WHERE id=?",
                    (duration_ms, now_iso(), meta, trace_span_id),
                )
            else:
                add_trace_span(
                    conn, task_id, "tool", action, actor=actor, status="failed", run_id=run_id,
                    duration_ms=duration_ms, metadata={"error_type": error_type, "execute": execute},
                )
            create_chat_message(
                conn,
                content=f"{actor}的本地工作流“{action}”在任务卡 #{task_id} 失败：{safe_message}",
                mentions=[],
                sender="平台调度",
                kind="task_failed",
                related_task_id=task_id,
                auto_detect_mentions=False,
            )


def _run_local_task(
    paths: StoragePaths,
    task_id: int,
    run_id: int,
    template_key: str,
    action: str,
    input_path: str,
    params: dict[str, Any],
    execute: bool,
    trace_span_id: int | None = None,
) -> None:
    started = time.monotonic()
    log_path = paths.runs_dir / f"task_{task_id}_run_{run_id}.log"
    output_dir = paths.runs_dir / f"task_{task_id}" / f"run_{run_id}"
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        _append_log(
            log_path,
            [
                f"[{now_iso()}] START task={task_id} run={run_id} template={template_key} action={action} execute={execute}",
                f"input={input_path}",
                f"params={json.dumps(params, ensure_ascii=False)}",
            ],
        )
        result = execute_media_action(
            template_key,
            action,
            input_path,
            output_dir,
            params=params,
            execute=execute,
        )
        duration_ms = int((time.monotonic() - started) * 1000)
        outputs = [str(item) for item in result.get("outputs") or []]
        warnings = [str(item) for item in result.get("warnings") or []]
        summary = str(result.get("summary") or action)
        actual_execution = bool(execute and result.get("status") == "executed")
        ok = bool(result.get("ok", True))
        if not ok:
            _record_failure(paths, task_id, run_id, "validation_failed", summary, duration_ms, execute, action, trace_span_id)
            _append_log(log_path, [f"[{now_iso()}] FAILED validation_failed", summary])
            return
        with session(paths) as conn:
            task = get_task(conn, task_id)
            if task is None or task.get("deleted_at"):
                raise RuntimeError("任务不存在或已进入回收站")
            actor = _actor_name(task)
            conn.execute(
                "UPDATE runs SET status='succeeded', exit_code=0, error_type='', error_message=?, duration_ms=?, finished_at=? WHERE id=?",
                ((warnings[0] if warnings else ""), duration_ms, now_iso(), run_id),
            )
            trace_status = "planned" if not actual_execution else "completed"
            trace_meta = json.dumps(
                {"template_key": template_key, "execute": execute, "output_count": len(outputs), "warnings": warnings[:4]},
                ensure_ascii=False,
            )
            if trace_span_id:
                conn.execute(
                    "UPDATE trace_spans SET actor=?, status=?, duration_ms=?, finished_at=?, metadata_json=? WHERE id=?",
                    (actor, trace_status, duration_ms, now_iso(), trace_meta, trace_span_id),
                )
            else:
                add_trace_span(
                    conn, task_id, "tool", action, actor=actor, status=trace_status, run_id=run_id,
                    duration_ms=duration_ms, metadata=json.loads(trace_meta),
                )
            if actual_execution:
                primary = _primary_artifact(outputs)
                register_delivery(
                    conn,
                    task_id,
                    actor=actor,
                    summary=f"{summary} 用时 {duration_ms / 1000:.1f} 秒。",
                    artifact_path=primary,
                    kind=f"local_{action}",
                )
                for extra in outputs:
                    if extra == primary:
                        continue
                    conn.execute(
                        "INSERT INTO artifacts(task_id, role_name, kind, path, summary, created_at) VALUES(?, ?, ?, ?, ?, ?)",
                        (task_id, actor, f"local_{action}_support", extra, "本地工作流辅助产物", now_iso()),
                    )
                output_lines = "\n".join(f"- {item}" for item in outputs[:8])
                extra_count = max(0, len(outputs) - 8)
                if extra_count:
                    output_lines += f"\n- 另有 {extra_count} 个产物，见任务卡"
                warning_text = ("\n提醒：\n" + "\n".join(f"- {item}" for item in warnings[:4])) if warnings else ""
                chat_text = f"任务卡 #{task_id} 本地工作流已完成。\n\n{summary}\n\n产物：\n{output_lines}{warning_text}"
                create_chat_message(
                    conn,
                    content=chat_text[:4000],
                    mentions=[],
                    sender=actor,
                    kind="task_delivery",
                    related_task_id=task_id,
                    auto_detect_mentions=False,
                )
            else:
                add_event(conn, task_id, "平台调度", "local_run_planned", f"{action} 预演完成：{summary}")
                output_lines = "\n".join(f"- {item}" for item in outputs[:6])
                create_chat_message(
                    conn,
                    content=f"任务卡 #{task_id} 的本地工作流“{action}”预演完成（未生成媒体成品）。\n\n{summary}\n\n计划文件：\n{output_lines}",
                    mentions=[],
                    sender=actor,
                    kind="task_note",
                    related_task_id=task_id,
                    auto_detect_mentions=False,
                )
        _append_log(
            log_path,
            [
                f"[{now_iso()}] SUCCEEDED status={result.get('status')} duration_ms={duration_ms} outputs={len(outputs)}",
                summary,
            ],
        )
    except WorkflowError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _record_failure(paths, task_id, run_id, exc.code, exc.message, duration_ms, execute, action, trace_span_id)
        _append_log(log_path, [f"[{now_iso()}] FAILED type={exc.code}", exc.message])
    except Exception as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        _record_failure(paths, task_id, run_id, "internal_error", str(exc), duration_ms, execute, action, trace_span_id)
        _append_log(log_path, [f"[{now_iso()}] FAILED internal_error", str(exc)])


def start_local_worker(
    paths: StoragePaths | None = None,
    task_id: int = 0,
    *,
    action: str,
    input_path: str = "",
    params: dict[str, Any] | None = None,
    execute: bool = True,
) -> dict[str, Any]:
    paths = (paths or get_storage_paths()).ensure()
    action = str(action or "").strip()
    params = params if isinstance(params, dict) else {}
    with session(paths) as conn:
        task = get_task(conn, task_id)
        if task is None or task.get("deleted_at"):
            raise ValueError("任务不存在或已在回收站")
        template_key = str(task.get("template_key") or "")
        if template_key not in LOCAL_TEMPLATES:
            raise ValueError("当前任务模板不支持本地媒体工作流")
        spec = next((item for item in local_workflow_specs(template_key) if item["key"] == action), None)
        if spec is None:
            raise ValueError(f"当前模板不支持动作：{action}")
        if task.get("status") != "in_progress":
            raise ValueError("只有“执行中”的任务才能运行本地工作流；请先完成计划/审批并开始执行")
        active = conn.execute(
            "SELECT id FROM runs WHERE task_id = ? AND status IN ('queued', 'running') LIMIT 1",
            (task_id,),
        ).fetchone()
        if active is not None:
            raise ValueError("任务已经在运行中")
        try:
            resolved = _resolve_input(input_path, required=bool(spec.get("requires_input")))
        except WorkflowError as exc:
            raise ValueError(exc.message) from exc
        input_text = str(resolved) if resolved else ""
        actor = _actor_name(task)
        started_at = now_iso()
        adapter = f"local_{template_key}_{action}"[:80]
        command_text = json.dumps(
            {"action": action, "input": input_text, "params": params, "execute": bool(execute)},
            ensure_ascii=False,
        )[:2000]
        cur = conn.execute(
            "INSERT INTO runs(task_id, adapter, command, model, status, started_at) VALUES(?, ?, ?, ?, 'running', ?)",
            (task_id, adapter, command_text, "local", started_at),
        )
        run_id = int(cur.lastrowid)
        log_path = paths.runs_dir / f"task_{task_id}_run_{run_id}.log"
        conn.execute("UPDATE runs SET log_path = ? WHERE id = ?", (str(log_path), run_id))
        mode_text = "执行" if execute else "预演"
        add_event(conn, task_id, "平台调度", "local_run_started", f"{actor} 开始本地工作流：{action}（{mode_text}）")
        trace_span_id = add_trace_span(
            conn,
            task_id,
            "tool",
            action,
            actor=actor,
            status="running",
            run_id=run_id,
            metadata={"template_key": template_key, "execute": bool(execute)},
        )
        create_chat_message(
            conn,
            content=f"开始执行任务卡 #{task_id}：{actor} 运行本地工作流“{action}”（{mode_text}）…",
            mentions=[],
            sender="平台调度",
            kind="task_started",
            related_task_id=task_id,
            auto_detect_mentions=False,
        )
    thread = threading.Thread(
        target=_run_local_task,
        args=(paths, task_id, run_id, template_key, action, input_text, params, bool(execute), trace_span_id),
        daemon=True,
        name=f"local-task-{task_id}-run-{run_id}",
    )
    thread.start()
    return {
        "run_id": run_id,
        "task_id": task_id,
        "status": "running",
        "action": action,
        "execute": bool(execute),
        "template_key": template_key,
    }
