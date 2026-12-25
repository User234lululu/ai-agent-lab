"""SQLite persistence layer for the AI Agent Lab system."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Load .env once on module import (override=False keeps explicit process env vars intact)
load_dotenv(BASE_DIR / ".env", override=False)

DEFAULT_DB_PATH = DATA_DIR / "lab.db"


def get_db_path() -> Path:
    custom = os.environ.get("AI_AGENT_LAB_DB")
    if custom:
        p = Path(custom)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return DEFAULT_DB_PATH


@contextmanager
def get_conn() -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(str(get_db_path()), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create all required tables if they do not yet exist."""
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS courses (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                subtitle TEXT NOT NULL DEFAULT '',
                target_audience TEXT NOT NULL DEFAULT '',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_builtin INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                course_id TEXT NOT NULL,
                title TEXT NOT NULL,
                module_id TEXT NOT NULL,
                task_type TEXT NOT NULL DEFAULT 'prompt',
                difficulty INTEGER NOT NULL DEFAULT 1,
                background TEXT NOT NULL,
                requirements_json TEXT NOT NULL,
                template_prompt TEXT NOT NULL DEFAULT '',
                available_tools_json TEXT NOT NULL DEFAULT '[]',
                recommended_tools_json TEXT NOT NULL DEFAULT '[]',
                test_cases_json TEXT NOT NULL,
                prereq_modules_json TEXT NOT NULL DEFAULT '[]',
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_builtin INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                course_id TEXT NOT NULL,
                module_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'in_progress',
                started_at TEXT NOT NULL,
                completed_at TEXT,
                duration_sec INTEGER NOT NULL DEFAULT 0,
                total_rounds INTEGER NOT NULL DEFAULT 0,
                best_score REAL NOT NULL DEFAULT 0,
                latest_score REAL NOT NULL DEFAULT 0,
                passed INTEGER NOT NULL DEFAULT 0,
                is_demo INTEGER NOT NULL DEFAULT 0,
                week_label TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS rounds (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                round_no INTEGER NOT NULL,
                prompt TEXT NOT NULL,
                selected_tools_json TEXT NOT NULL DEFAULT '[]',
                guardrails_json TEXT NOT NULL DEFAULT '{}',
                mode_used TEXT NOT NULL DEFAULT 'offline',
                score REAL NOT NULL DEFAULT 0,
                passed INTEGER NOT NULL DEFAULT 0,
                passed_cases INTEGER NOT NULL DEFAULT 0,
                total_cases INTEGER NOT NULL DEFAULT 3,
                duration_sec INTEGER NOT NULL DEFAULT 0,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                tokens_used INTEGER NOT NULL DEFAULT 0,
                error_tags_json TEXT NOT NULL DEFAULT '[]',
                structure_score REAL NOT NULL DEFAULT 0,
                structure_breakdown_json TEXT NOT NULL DEFAULT '{}',
                case_results_json TEXT NOT NULL DEFAULT '[]',
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                course_id TEXT NOT NULL DEFAULT 'all',
                created_at TEXT NOT NULL,
                radar_json TEXT NOT NULL,
                summary_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS teacher_imports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_name TEXT NOT NULL,
                student_count INTEGER NOT NULL DEFAULT 0,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS classroom_polls (
                id TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                options_json TEXT NOT NULL,
                correct_option_id TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open',
                round_no INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS classroom_votes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                poll_id TEXT NOT NULL,
                round_no INTEGER NOT NULL DEFAULT 1,
                voter_id TEXT NOT NULL,
                option_id TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(poll_id, round_no, voter_id),
                FOREIGN KEY (poll_id) REFERENCES classroom_polls(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_course ON tasks(course_id);
            CREATE INDEX IF NOT EXISTS idx_tasks_module ON tasks(module_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_task ON sessions(task_id);
            CREATE INDEX IF NOT EXISTS idx_sessions_course ON sessions(course_id);
            CREATE INDEX IF NOT EXISTS idx_rounds_session ON rounds(session_id);
            """
        )
        # Idempotent additive schema migration (FIX-06 / ENG-01): preserves all historical rows
        ses_cols = {r["name"] for r in conn.execute("PRAGMA table_info(sessions)").fetchall()}
        if "owner_id" not in ses_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'legacy_unattributed'")
        if "source" not in ses_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN source TEXT NOT NULL DEFAULT 'personal'")
        if "rubric_version" not in ses_cols:
            conn.execute("ALTER TABLE sessions ADD COLUMN rubric_version TEXT NOT NULL DEFAULT 'v1'")

        rd_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rounds)").fetchall()}
        if "request_id" not in rd_cols:
            conn.execute("ALTER TABLE rounds ADD COLUMN request_id TEXT NOT NULL DEFAULT ''")

        # Normalize existing rows without guessing ownership by date or count
        conn.execute(
            "UPDATE sessions SET source = 'demo', owner_id = 'demo_archive' WHERE is_demo = 1 AND source != 'demo'"
        )
        conn.execute(
            "UPDATE sessions SET source = 'legacy' WHERE is_demo = 0 AND owner_id = 'legacy_unattributed' AND source = 'personal'"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_owner_source ON sessions(owner_id, source)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_rounds_request_id ON rounds(request_id)")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_runtime_settings(include_secret: bool = False) -> Dict[str, Any]:
    """Read merged runtime settings (DB overrides .env defaults)."""
    # Reload .env gently so if the user edits .env while server runs, it takes effect
    load_dotenv(BASE_DIR / ".env", override=True)
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
    db_map = {r["key"]: r["value"] for r in rows}

    api_key = db_map.get("deepseek_api_key")
    if api_key is None or api_key == "":
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    else:
        api_key = api_key.strip()

    base_url = (
        db_map.get("deepseek_base_url")
        or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    ).strip()
    model = (
        db_map.get("deepseek_model")
        or os.environ.get("DEEPSEEK_MODEL", "deepseek-flash")
    ).strip()
    execution_mode = db_map.get("execution_mode", "auto")

    has_key = bool(api_key)
    # SET-01 P0: Never return API key prefix/suffix fragments to the browser
    masked = "已配置（密钥不回显）" if has_key else "未配置"

    active_mode = (
        "deepseek"
        if (execution_mode == "deepseek" or (execution_mode == "auto" and has_key))
        else "offline"
    )

    result: Dict[str, Any] = {
        "has_api_key": has_key,
        "api_key_masked": masked,
        "deepseek_base_url": base_url,
        "deepseek_model": model,
        "execution_mode": execution_mode,
        "active_mode": active_mode,
    }
    if include_secret:
        result["deepseek_api_key"] = api_key
    return result


def update_runtime_settings(
    deepseek_api_key: Optional[str] = None,
    clear_api_key: bool = False,
    deepseek_base_url: Optional[str] = None,
    deepseek_model: Optional[str] = None,
    execution_mode: Optional[str] = None,
) -> Dict[str, Any]:
    with get_conn() as conn:
        if clear_api_key:
            conn.execute("DELETE FROM settings WHERE key = 'deepseek_api_key'")
        elif deepseek_api_key is not None and deepseek_api_key.strip():
            conn.execute(
                "INSERT INTO settings(key, value) VALUES('deepseek_api_key', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (deepseek_api_key.strip(),),
            )
        if deepseek_base_url is not None and deepseek_base_url.strip():
            conn.execute(
                "INSERT INTO settings(key, value) VALUES('deepseek_base_url', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (deepseek_base_url.strip(),),
            )
        if deepseek_model is not None and deepseek_model.strip():
            conn.execute(
                "INSERT INTO settings(key, value) VALUES('deepseek_model', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (deepseek_model.strip(),),
            )
        if execution_mode is not None:
            conn.execute(
                "INSERT INTO settings(key, value) VALUES('execution_mode', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (execution_mode,),
            )
    return get_runtime_settings(include_secret=False)


def deserialize_task_row(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        "id": row["id"],
        "course_id": row["course_id"],
        "title": row["title"],
        "module_id": row["module_id"],
        "task_type": row["task_type"],
        "difficulty": row["difficulty"],
        "background": row["background"],
        "requirements": json.loads(row["requirements_json"]),
        "template_prompt": row["template_prompt"],
        "available_tools": json.loads(row["available_tools_json"]),
        "recommended_tools": json.loads(row["recommended_tools_json"]),
        "test_cases": json.loads(row["test_cases_json"]),
        "prereq_modules": json.loads(row["prereq_modules_json"]),
        "sort_order": row["sort_order"],
        "is_builtin": bool(row["is_builtin"]),
    }
