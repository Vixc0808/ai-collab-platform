from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from .chat_agents import schedule_agent_replies
from .config import APP_NAME, APP_VERSION, BASE_DIR
from .db import init_storage, recover_interrupted_chat_jobs, session
from .doubao_worker import (
    MODE_MODEL_FIELDS,
    MODE_MODEL_LABELS,
    determine_doubao_mode,
    start_doubao_worker,
    validate_doubao_config,
)
from .local_worker import LOCAL_TEMPLATES, start_local_worker
from .media_workflows import action_catalog_for_api, discover_tools, local_workflow_specs
from .secrets import get_public_settings, update_settings
from .services import (
    APPROVAL_STATUS_LABELS,
    HANDOFF_STATUS_LABELS,
    PLAN_STATUS_LABELS,
    RISK_FLAGS,
    STATUS_LABELS,
    TEMPLATES,
    available_actions,
    create_approval,
    create_chat_message,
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
    get_task,
    handle_team_message,
    list_chat_jobs,
    list_chat_messages,
    list_deleted_tasks,
    list_experience_cards,
    list_roles,
    list_team_roles,
    list_tasks,
    permanent_delete_task,
    register_delivery,
    requires_multi_confirmation,
    restore_task,
    soft_delete_task,
    transition_task,
)


class TaskCreateRequest(BaseModel):
    title: str
    description: str
    template_key: str = "custom"
    owner_role_id: int
    reviewer_role_id: int | None = None
    priority: str = "normal"
    risk_flags: list[str] = Field(default_factory=list)
    output_format: str = ""
    acceptance_criteria: str = ""
    workspace_path: str = ""
    plan_required: bool = False
    out_of_scope: str = ""
    cost_limit: str = ""
    stop_condition: str = ""
    context_refs: str = ""


class TransitionRequest(BaseModel):
    action: str
    message: str = ""
    actor: str = "老板"


class DeliveryRequest(BaseModel):
    actor: str = ""
    summary: str
    artifact_path: str = ""
    kind: str = "result"


class ChatMessageRequest(BaseModel):
    content: str
    mentions: list[str] = Field(default_factory=list)
    sender: str = "老板"
    confirm_multi: bool = False


class ExperienceDecisionRequest(BaseModel):
    decision: str
    note: str = ""


class PlanCreateRequest(BaseModel):
    content: str
    actor: str = "老板"


class PlanDecisionRequest(BaseModel):
    decision: str
    note: str = ""
    actor: str = "老板"


class ApprovalCreateRequest(BaseModel):
    gate_type: str
    reason: str
    payload: dict[str, Any] = Field(default_factory=dict)
    risk_level: str = "medium"
    requested_by: str = "平台调度"


class ApprovalDecisionRequest(BaseModel):
    decision: str
    note: str = ""
    actor: str = "老板"


class HandoffCreateRequest(BaseModel):
    to_role_id: int
    reason: str
    objective: str = ""
    constraints: str = ""
    artifacts: list[str] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)
    actor: str = "老板"


class HandoffDecisionRequest(BaseModel):
    decision: str
    note: str = ""
    actor: str = "老板"


class LocalRunRequest(BaseModel):
    action: str
    input_path: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    execute: bool = True


class ProviderSettingsRequest(BaseModel):
    api_key: str = ""
    base_url: str = ""
    chat_model: str = ""
    reasoner_model: str = ""
    image_model: str = ""
    video_model: str = ""
    quota_mode: str = ""


class SettingsUpdateRequest(BaseModel):
    deepseek: ProviderSettingsRequest | None = None
    doubao: ProviderSettingsRequest | None = None


class DeleteTaskRequest(BaseModel):
    reason: str = ""
    actor: str = "老板"


class PurgeTaskRequest(BaseModel):
    confirm_title: str
    actor: str = "老板"


def _template_context(request: Request, **extra: Any) -> dict[str, Any]:
    context = {
        "request": request,
        "app_name": APP_NAME,
        "app_version": APP_VERSION,
    }
    context.update(extra)
    return context


def create_app() -> FastAPI:
    paths = init_storage()
    with session(paths) as conn:
        recover_interrupted_chat_jobs(conn)
    app = FastAPI(title=APP_NAME, version=APP_VERSION)
    templates = Jinja2Templates(directory=str(BASE_DIR / "app" / "templates"))
    static_dir = BASE_DIR / "app" / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "app": APP_NAME, "version": APP_VERSION}

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        with session(paths) as conn:
            stats = dashboard_stats(conn)
            tasks = list_tasks(conn, 30)
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context=_template_context(request, stats=stats, tasks=tasks),
        )

    @app.get("/roles", response_class=HTMLResponse)
    def roles_page(request: Request) -> HTMLResponse:
        with session(paths) as conn:
            roles = list_roles(conn)
        return templates.TemplateResponse(
            request=request,
            name="roles.html",
            context=_template_context(request, roles=roles),
        )

    @app.get("/team", response_class=HTMLResponse)
    def team_page(request: Request) -> HTMLResponse:
        with session(paths) as conn:
            roles = list_team_roles(conn)
            messages = list_chat_messages(conn, limit=200)
            active_jobs = list_chat_jobs(conn, active_only=True)
        return templates.TemplateResponse(
            request=request,
            name="team.html",
            context=_template_context(
                request,
                roles=roles,
                messages=messages,
                active_jobs=active_jobs,
            ),
        )

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request=request,
            name="settings.html",
            context=_template_context(request),
        )

    @app.get("/tasks/new", response_class=HTMLResponse)
    def new_task_page(request: Request) -> HTMLResponse:
        with session(paths) as conn:
            roles = list_roles(conn)
        return templates.TemplateResponse(
            request=request,
            name="new_task.html",
            context=_template_context(
                request,
                roles=roles,
                templates_list=TEMPLATES,
                risk_flags=RISK_FLAGS,
                status_labels=STATUS_LABELS,
            ),
        )

    @app.get("/tasks/{task_id}", response_class=HTMLResponse)
    def task_detail_page(request: Request, task_id: int) -> HTMLResponse:
        with session(paths) as conn:
            task = get_task(conn, task_id)
            if task is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            if task.get("deleted_at"):
                return RedirectResponse(url="/recycle-bin", status_code=303)
            actions = available_actions(task)
            roles = list_roles(conn)
            has_running_run = any(run.get("status") in {"queued", "running"} for run in task.get("runs", []))
            is_local_template = str(task.get("template_key") or "") in LOCAL_TEMPLATES
            owner_key = str(task.get("owner_key") or "")
            doubao_mode = determine_doubao_mode(conn, task) if owner_key in {"doubao", "codex"} else "chat"
            auto_worker_available = not is_local_template and (
                owner_key == "doubao" or (owner_key == "codex" and doubao_mode == "image")
            )
            media_disabled = not is_local_template and owner_key == "codex" and doubao_mode == "video"
            worker_label = "Codex" if owner_key == "codex" else "豆包"
            worker_button_label = "让 Codex 出图" if owner_key == "codex" else "让豆包执行"
        doubao_settings = get_public_settings().get("doubao", {})
        required_mode = "image" if owner_key == "codex" and doubao_mode == "image" else "chat"
        doubao_ready = bool(doubao_settings.get("configured") and doubao_settings.get(MODE_MODEL_FIELDS[required_mode]))
        return templates.TemplateResponse(
            request=request,
            name="task_detail.html",
            context=_template_context(
                request,
                task=task,
                actions=actions,
                roles=roles,
                risk_flags=RISK_FLAGS,
                risk_label_map={item["key"]: item["label"] for item in RISK_FLAGS},
                template_labels={item["key"]: item["label"] for item in TEMPLATES},
                status_labels=STATUS_LABELS,
                doubao_ready=doubao_ready,
                doubao_required_label=MODE_MODEL_LABELS[required_mode],
                has_running_run=has_running_run,
                auto_worker_available=auto_worker_available,
                worker_label=worker_label,
                worker_button_label=worker_button_label,
                media_disabled=media_disabled,
                is_local_template=is_local_template,
                local_workflow_specs=local_workflow_specs(str(task.get("template_key") or "")),
                local_tools=discover_tools(),
                plan_status_labels=PLAN_STATUS_LABELS,
                approval_status_labels=APPROVAL_STATUS_LABELS,
                handoff_status_labels=HANDOFF_STATUS_LABELS,
            ),
        )

    @app.get("/recycle-bin", response_class=HTMLResponse)
    def recycle_bin_page(request: Request) -> HTMLResponse:
        with session(paths) as conn:
            deleted_tasks = list_deleted_tasks(conn)
        return templates.TemplateResponse(
            request=request,
            name="recycle_bin.html",
            context=_template_context(request, tasks=deleted_tasks, status_labels=STATUS_LABELS),
        )

    @app.get("/api/roles")
    def api_roles() -> list[dict[str, Any]]:
        with session(paths) as conn:
            return list_roles(conn)

    @app.get("/api/settings")
    def api_settings() -> dict[str, Any]:
        return get_public_settings()

    @app.post("/api/settings")
    def api_update_settings(payload: SettingsUpdateRequest) -> dict[str, Any]:
        data = payload.model_dump(exclude_none=True)
        return update_settings(data)

    @app.get("/api/local-workflows")
    def api_local_workflows() -> dict[str, Any]:
        return action_catalog_for_api()

    @app.get("/api/chat/messages")
    def api_chat_messages(after_id: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        with session(paths) as conn:
            return list_chat_messages(conn, after_id=after_id, limit=limit)

    @app.post("/api/chat/messages", status_code=201)
    def api_create_chat_message(payload: ChatMessageRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                if requires_multi_confirmation(conn, payload.content, payload.mentions) and not payload.confirm_multi:
                    raise HTTPException(
                        status_code=409,
                        detail="一次点名 3 位以上会分别调用模型，可能消耗额度；请确认后再发送",
                    )
                result = handle_team_message(
                    conn,
                    content=payload.content,
                    mentions=payload.mentions,
                    sender=payload.sender,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        result["jobs"] = schedule_agent_replies(paths, int(result["message"]["id"]))
        return result

    @app.get("/api/chat/jobs")
    def api_chat_jobs(
        active_only: bool = True,
        message_id: int = 0,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        with session(paths) as conn:
            return list_chat_jobs(
                conn,
                active_only=active_only,
                message_id=message_id,
                limit=limit,
            )

    @app.get("/api/experience-cards")
    def api_experience_cards(status: str = "") -> list[dict[str, Any]]:
        with session(paths) as conn:
            return list_experience_cards(conn, status=status)

    @app.post("/api/experience-cards/{card_id}/decide")
    def api_decide_experience_card(
        card_id: int,
        payload: ExperienceDecisionRequest,
    ) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                card = decide_experience_card(
                    conn,
                    card_id,
                    decision=payload.decision,
                    note=payload.note,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"card": card}

    @app.post("/api/tasks/{task_id}/plans", status_code=201)
    def api_create_task_plan(task_id: int, payload: PlanCreateRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                plan = create_task_plan(conn, task_id, payload.content, created_by=payload.actor)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"plan": plan}

    @app.post("/api/plans/{plan_id}/decide")
    def api_decide_task_plan(plan_id: int, payload: PlanDecisionRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                plan = decide_task_plan(
                    conn, plan_id, payload.decision, actor=payload.actor, note=payload.note
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"plan": plan}

    @app.post("/api/tasks/{task_id}/context", status_code=201)
    def api_create_context_snapshot(task_id: int) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                snapshot = create_context_snapshot(conn, task_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"snapshot": snapshot}

    @app.post("/api/tasks/{task_id}/approvals", status_code=201)
    def api_create_approval(task_id: int, payload: ApprovalCreateRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                approval = create_approval(
                    conn,
                    task_id,
                    gate_type=payload.gate_type,
                    reason=payload.reason,
                    payload=payload.payload,
                    risk_level=payload.risk_level,
                    requested_by=payload.requested_by,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"approval": approval}

    @app.post("/api/approvals/{approval_id}/decide")
    def api_decide_approval(approval_id: int, payload: ApprovalDecisionRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                approval = decide_approval(
                    conn, approval_id, payload.decision, actor=payload.actor, note=payload.note
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"approval": approval}

    @app.post("/api/tasks/{task_id}/handoffs", status_code=201)
    def api_create_handoff(task_id: int, payload: HandoffCreateRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                handoff = create_handoff(
                    conn,
                    task_id,
                    to_role_id=payload.to_role_id,
                    reason=payload.reason,
                    objective=payload.objective,
                    constraints=payload.constraints,
                    artifacts=payload.artifacts,
                    context=payload.context,
                    actor=payload.actor,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"handoff": handoff}

    @app.post("/api/handoffs/{handoff_id}/decide")
    def api_decide_handoff(handoff_id: int, payload: HandoffDecisionRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                handoff = decide_handoff(
                    conn, handoff_id, payload.decision, actor=payload.actor, note=payload.note
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"handoff": handoff}

    @app.get("/api/tasks")
    def api_tasks() -> list[dict[str, Any]]:
        with session(paths) as conn:
            return list_tasks(conn)

    @app.post("/api/tasks", status_code=201)
    def api_create_task(payload: TaskCreateRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                task_id = create_task(conn, payload.model_dump())
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"id": task_id, "status": "draft"}

    @app.get("/api/tasks/{task_id}")
    def api_task(task_id: int) -> dict[str, Any]:
        with session(paths) as conn:
            task = get_task(conn, task_id)
            if task is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            return task

    @app.post("/api/tasks/{task_id}/transition")
    def api_transition(task_id: int, payload: TransitionRequest) -> dict[str, Any]:
        will_launch_doubao = False
        with session(paths) as conn:
            current = get_task(conn, task_id)
            if current is None:
                raise HTTPException(status_code=404, detail="任务不存在")
            is_local_template = str(current.get("template_key") or "") in LOCAL_TEMPLATES
            owner_key = str(current.get("owner_key") or "")
            current_mode = determine_doubao_mode(conn, current) if owner_key in {"doubao", "codex"} else "chat"
            if not is_local_template and payload.action == "start" and owner_key == "codex" and current_mode == "video":
                raise HTTPException(status_code=400, detail="视频生成已按要求停用，当前只支持文字和免费 Seedream 图像任务")
            will_launch_doubao = not is_local_template and payload.action == "start" and (
                owner_key == "doubao" or (owner_key == "codex" and current_mode == "image")
            )
            if will_launch_doubao:
                try:
                    validate_doubao_config(mode=current_mode)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                active = conn.execute(
                    "SELECT id FROM runs WHERE task_id = ? AND status IN ('queued', 'running') LIMIT 1",
                    (task_id,),
                ).fetchone()
                if active is not None:
                    raise HTTPException(status_code=400, detail="任务已经在运行中")
            try:
                task = transition_task(conn, task_id, payload.action, payload.actor, payload.message)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        run_info = None
        if will_launch_doubao:
            try:
                run_info = start_doubao_worker(paths, task_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            with session(paths) as conn:
                task = get_task(conn, task_id) or task
        return {"task": task, "available_actions": available_actions(task), "run": run_info}

    @app.post("/api/tasks/{task_id}/run")
    def api_run_doubao_task(task_id: int) -> dict[str, Any]:
        with session(paths) as conn:
            task = get_task(conn, task_id)
            if task is None or task.get("deleted_at"):
                raise HTTPException(status_code=404, detail="任务不存在或已在回收站")
            owner_key = str(task.get("owner_key") or "")
            if str(task.get("template_key") or "") in LOCAL_TEMPLATES:
                raise HTTPException(status_code=400, detail="本地媒体模板请使用“运行本地工作流”入口")
            mode = determine_doubao_mode(conn, task) if owner_key in {"doubao", "codex"} else "chat"
            if owner_key == "codex" and mode == "video":
                raise HTTPException(status_code=400, detail="视频生成已按要求停用，当前只支持文字和免费 Seedream 图像任务")
            if not (owner_key == "doubao" or (owner_key == "codex" and mode == "image")):
                raise HTTPException(status_code=400, detail="当前任务不是可自动执行的豆包文字/创意任务或 Codex 免费图像任务")
            if task.get("status") != "in_progress":
                raise HTTPException(status_code=400, detail="只有“执行中”的任务才能让豆包执行")
            active = conn.execute(
                "SELECT id FROM runs WHERE task_id = ? AND status IN ('queued', 'running') LIMIT 1",
                (task_id,),
            ).fetchone()
            if active is not None:
                raise HTTPException(status_code=400, detail="任务已经在运行中")
        try:
            run_info = start_doubao_worker(paths, task_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        with session(paths) as conn:
            task = get_task(conn, task_id)
        return {
            "task": task,
            "run": run_info,
            "available_actions": available_actions(task) if task else [],
        }

    @app.post("/api/tasks/{task_id}/run-local")
    def api_run_local_task(task_id: int, payload: LocalRunRequest) -> dict[str, Any]:
        try:
            run_info = start_local_worker(
                paths,
                task_id,
                action=payload.action,
                input_path=payload.input_path,
                params=payload.params,
                execute=payload.execute,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        with session(paths) as conn:
            task = get_task(conn, task_id)
        return {
            "task": task,
            "run": run_info,
            "available_actions": available_actions(task) if task else [],
        }

    @app.post("/api/tasks/{task_id}/packet")
    def api_packet(task_id: int) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                packet = generate_packet(conn, task_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"packet": packet}

    @app.post("/api/tasks/{task_id}/deliveries")
    def api_delivery(task_id: int, payload: DeliveryRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                task = register_delivery(
                    conn,
                    task_id,
                    actor=payload.actor,
                    summary=payload.summary,
                    artifact_path=payload.artifact_path,
                    kind=payload.kind,
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"task": task}

    @app.post("/api/tasks/{task_id}/delete")
    def api_delete_task(task_id: int, payload: DeleteTaskRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                task = soft_delete_task(conn, task_id, actor=payload.actor, reason=payload.reason)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"task": task}

    @app.post("/api/tasks/{task_id}/restore")
    def api_restore_task(task_id: int) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                task = restore_task(conn, task_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"task": task}

    @app.post("/api/tasks/{task_id}/purge")
    def api_purge_task(task_id: int, payload: PurgeTaskRequest) -> dict[str, Any]:
        with session(paths) as conn:
            try:
                deleted = permanent_delete_task(conn, task_id, payload.confirm_title)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"deleted": deleted}

    return app


app = create_app()
