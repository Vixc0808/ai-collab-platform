from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Iterator

from .config import StoragePaths, get_storage_paths
from .seed_data import ROLE_DOC_VERSION, ROLE_SEEDS, RULE_SEEDS


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL,
    name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    kind TEXT NOT NULL,
    work_mode TEXT NOT NULL,
    summary TEXT NOT NULL,
    responsibilities TEXT NOT NULL,
    boundaries TEXT NOT NULL,
    default_reviewer TEXT NOT NULL,
    doc_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    template_key TEXT NOT NULL DEFAULT 'custom',
    owner_role_id INTEGER REFERENCES roles(id),
    reviewer_role_id INTEGER REFERENCES roles(id),
    reviewer_text TEXT NOT NULL DEFAULT '老板',
    status TEXT NOT NULL DEFAULT 'draft',
    priority TEXT NOT NULL DEFAULT 'normal',
    risk_flags TEXT NOT NULL DEFAULT '[]',
    output_format TEXT NOT NULL DEFAULT '',
    acceptance_criteria TEXT NOT NULL DEFAULT '',
    workspace_path TEXT NOT NULL DEFAULT '',
    plan_required INTEGER NOT NULL DEFAULT 0,
    out_of_scope TEXT NOT NULL DEFAULT '',
    cost_limit TEXT NOT NULL DEFAULT '',
    stop_condition TEXT NOT NULL DEFAULT '',
    context_refs TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    actor TEXT NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    role_name TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'file',
    path TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    gate_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    reason TEXT NOT NULL DEFAULT '',
    requested_by TEXT NOT NULL DEFAULT '平台调度',
    decided_by TEXT NOT NULL DEFAULT '',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    adapter TEXT NOT NULL,
    command TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    exit_code INTEGER,
    cost_usd REAL,
    total_tokens INTEGER,
    duration_ms INTEGER,
    error_type TEXT NOT NULL DEFAULT '',
    log_path TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role_key TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'global',
    content TEXT NOT NULL,
    source_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    effective_date TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    created_by TEXT NOT NULL DEFAULT '老板',
    review_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    approved_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    from_role_id INTEGER REFERENCES roles(id) ON DELETE SET NULL,
    to_role_id INTEGER NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    objective TEXT NOT NULL DEFAULT '',
    constraints TEXT NOT NULL DEFAULT '',
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    context_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS context_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    rule_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trace_spans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE CASCADE,
    run_id INTEGER REFERENCES runs(id) ON DELETE SET NULL,
    parent_span_id INTEGER REFERENCES trace_spans(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'completed',
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    duration_ms INTEGER DEFAULT 0,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS experience_cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending_review',
    decision_note TEXT NOT NULL DEFAULT '',
    promoted_rule_id INTEGER REFERENCES rules(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS task_packets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    role_key TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_key TEXT NOT NULL DEFAULT 'team',
    sender TEXT NOT NULL DEFAULT '老板',
    content TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'chat',
    related_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_message_mentions (
    message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    role_key TEXT NOT NULL,
    PRIMARY KEY (message_id, role_key)
);

CREATE TABLE IF NOT EXISTS chat_agent_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
    role_key TEXT NOT NULL,
    sender TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    reply_message_id INTEGER REFERENCES chat_messages(id) ON DELETE SET NULL,
    model TEXT NOT NULL DEFAULT '',
    total_tokens INTEGER,
    cost_usd REAL,
    duration_ms INTEGER,
    error_type TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    UNIQUE(message_id, role_key)
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_task_events_task_id ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_task_id ON artifacts(task_id);
CREATE INDEX IF NOT EXISTS idx_approvals_task_id ON approvals(task_id);
CREATE INDEX IF NOT EXISTS idx_runs_task_id ON runs(task_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_thread_id ON chat_messages(thread_key, id);
CREATE INDEX IF NOT EXISTS idx_chat_mentions_role_key ON chat_message_mentions(role_key);
CREATE INDEX IF NOT EXISTS idx_chat_agent_jobs_message_id ON chat_agent_jobs(message_id);
CREATE INDEX IF NOT EXISTS idx_chat_agent_jobs_status ON chat_agent_jobs(status);
CREATE INDEX IF NOT EXISTS idx_experience_cards_task_id ON experience_cards(task_id);
CREATE INDEX IF NOT EXISTS idx_experience_cards_status ON experience_cards(status);
CREATE INDEX IF NOT EXISTS idx_task_plans_task_id ON task_plans(task_id);
CREATE INDEX IF NOT EXISTS idx_task_plans_status ON task_plans(status);
CREATE INDEX IF NOT EXISTS idx_handoffs_task_id ON handoffs(task_id);
CREATE INDEX IF NOT EXISTS idx_handoffs_status ON handoffs(status);
CREATE INDEX IF NOT EXISTS idx_context_snapshots_task_id ON context_snapshots(task_id);
CREATE INDEX IF NOT EXISTS idx_trace_spans_task_id ON trace_spans(task_id);
CREATE INDEX IF NOT EXISTS idx_trace_spans_trace_id ON trace_spans(trace_id);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def connect(paths: StoragePaths | None = None) -> sqlite3.Connection:
    paths = paths or get_storage_paths()
    conn = sqlite3.connect(paths.db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session(paths: StoragePaths | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(paths)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_storage(paths: StoragePaths | None = None) -> StoragePaths:
    paths = (paths or get_storage_paths()).ensure()
    conn = connect(paths)
    try:
        conn.executescript(SCHEMA)
        migrate_tasks(conn)
        migrate_approvals(conn)
        migrate_chat_messages(conn)
        migrate_runs(conn)
        seed_roles(conn)
        seed_rules(conn)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', '2') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        conn.commit()
    finally:
        conn.close()
    return paths


def migrate_tasks(conn: sqlite3.Connection) -> None:
    """Add workflow fields and soft-delete support to existing local databases."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()}
    additions = {
        "deleted_at": "TEXT NOT NULL DEFAULT ''",
        "plan_required": "INTEGER NOT NULL DEFAULT 0",
        "out_of_scope": "TEXT NOT NULL DEFAULT ''",
        "cost_limit": "TEXT NOT NULL DEFAULT ''",
        "stop_condition": "TEXT NOT NULL DEFAULT ''",
        "context_refs": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")


def migrate_approvals(conn: sqlite3.Connection) -> None:
    """Add structured payload/risk fields to existing approvals."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(approvals)").fetchall()}
    additions = {
        "risk_level": "TEXT NOT NULL DEFAULT 'medium'",
        "payload_json": "TEXT NOT NULL DEFAULT '{}'",
        "resume_state_json": "TEXT NOT NULL DEFAULT '{}'",
    }
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE approvals ADD COLUMN {name} {definition}")


def migrate_chat_messages(conn: sqlite3.Connection) -> None:
    """Add columns introduced after the first team-channel release."""
    columns = {
        row[1] for row in conn.execute("PRAGMA table_info(chat_messages)").fetchall()
    }
    if "kind" not in columns:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN kind TEXT NOT NULL DEFAULT 'chat'")
    if "related_task_id" not in columns:
        conn.execute(
            "ALTER TABLE chat_messages ADD COLUMN related_task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL"
        )


def migrate_runs(conn: sqlite3.Connection) -> None:
    """Add observability columns for real model executions."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(runs)").fetchall()}
    additions = {
        "model": "TEXT NOT NULL DEFAULT ''",
        "total_tokens": "INTEGER",
        "duration_ms": "INTEGER",
        "error_type": "TEXT NOT NULL DEFAULT ''",
    }
    for name, definition in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE runs ADD COLUMN {name} {definition}")


def seed_roles(conn: sqlite3.Connection) -> None:
    now = now_iso()
    for role in ROLE_SEEDS:
        conn.execute(
            """
            INSERT INTO roles(
                key, sort_order, name, role_title, kind, work_mode, summary,
                responsibilities, boundaries, default_reviewer, doc_version,
                created_at, updated_at
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                sort_order=excluded.sort_order,
                name=excluded.name,
                role_title=excluded.role_title,
                kind=excluded.kind,
                work_mode=excluded.work_mode,
                summary=excluded.summary,
                responsibilities=excluded.responsibilities,
                boundaries=excluded.boundaries,
                default_reviewer=excluded.default_reviewer,
                doc_version=excluded.doc_version,
                updated_at=excluded.updated_at
            """,
            (
                role["key"],
                role["sort_order"],
                role["name"],
                role["role_title"],
                role["kind"],
                role["work_mode"],
                role["summary"],
                role["responsibilities"],
                role["boundaries"],
                role["default_reviewer"],
                ROLE_DOC_VERSION,
                now,
                now,
            ),
        )


def seed_rules(conn: sqlite3.Connection) -> int:
    """Insert distilled SOPs once and promote the original drafts to active."""
    changed = 0
    now = now_iso()
    for rule in RULE_SEEDS:
        marker = str(rule["marker"]).strip()
        existing = conn.execute(
            "SELECT id, content, status FROM rules WHERE content LIKE ? LIMIT 1",
            (marker + "%",),
        ).fetchone()
        source_task_id = rule.get("source_task_id")
        if source_task_id is not None:
            task_exists = conn.execute(
                "SELECT 1 FROM tasks WHERE id = ? LIMIT 1", (int(source_task_id),)
            ).fetchone()
            if task_exists is None:
                source_task_id = None
        content = str(rule["content"]).strip()
        status = str(rule.get("status") or "active")
        effective_date = str(rule.get("effective_date") or "")
        values = (
            str(rule.get("role_key") or ""),
            str(rule.get("scope") or "global"),
            content,
            source_task_id,
            status,
            effective_date,
        )
        if existing is not None:
            if (
                existing["status"] == "draft"
                and status == "active"
                and "v0.1 草稿" in str(existing["content"])
            ):
                conn.execute(
                    "UPDATE rules SET role_key = ?, scope = ?, content = ?, source_task_id = ?, "
                    "status = ?, effective_date = ? WHERE id = ?",
                    values + (int(existing["id"]),),
                )
                changed += 1
            continue
        conn.execute(
            "INSERT INTO rules(role_key, scope, content, source_task_id, status, effective_date, created_at) "
            "VALUES(?, ?, ?, ?, ?, ?, ?)",
            values + (now,),
        )
        changed += 1
    return changed


def recover_interrupted_chat_jobs(conn: sqlite3.Connection) -> int:
    """Mark replies left queued/running by a previous server process as interrupted."""
    rows = conn.execute(
        "SELECT id FROM chat_agent_jobs WHERE status IN ('queued', 'running')"
    ).fetchall()
    if not rows:
        return 0
    conn.execute(
        "UPDATE chat_agent_jobs SET status = 'failed', error_type = 'interrupted', "
        "error_message = '本地平台重启，自动回复中断', finished_at = ? "
        "WHERE status IN ('queued', 'running')",
        (now_iso(),),
    )
    return len(rows)
