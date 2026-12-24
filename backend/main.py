"""FastAPI main application for the AI Agent Lab system (http://127.0.0.1:8000)."""

from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import (
    BASE_DIR,
    deserialize_task_row,
    get_conn,
    get_runtime_settings,
    init_db,
    now_iso,
    update_runtime_settings,
)
from backend.deepseek_client import run_case_deepseek
from backend.evaluator import analyze_prompt_structure, evaluate_case
from backend.metrics import aggregate_teacher_batch, compute_profile_dashboard, compute_round_diff
from backend.models import (
    ERROR_TYPES,
    MODULE_MAP,
    MODULES,
    SYSTEM_FULL_NAME,
    CompleteSessionRequest,
    CourseImportRequest,
    CustomTaskRequest,
    RunEvalRequest,
    SettingsUpdateRequest,
    SnapshotCreateRequest,
    TeacherBatchImportRequest,
)
from backend.seed_courses import (
    clear_demo_data,
    generate_sample_teacher_batch,
    seed_builtin_courses,
    seed_demo_data,
)
from backend.simulator import run_case_offline
from backend.tools_sandbox import get_tool_catalog

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed_builtin_courses()
    yield


app = FastAPI(
    title=SYSTEM_FULL_NAME,
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def disable_dev_asset_cache(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path == "/" or (path.startswith("/static/") and "/vendor/" not in path):
        response.headers["Cache-Control"] = "no-store, must-revalidate"
    return response


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Frontend entry & Health
# ---------------------------------------------------------------------------

@app.get("/", include_in_schema=False)
async def serve_index():
    index_file = STATIC_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {"system": SYSTEM_FULL_NAME, "status": "backend_ready"}


@app.get("/api/health")
async def health():
    settings = get_runtime_settings(include_secret=False)
    with get_conn() as conn:
        course_cnt = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
        task_cnt = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        session_cnt = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    return {
        "status": "ok",
        "system_name": SYSTEM_FULL_NAME,
        "courses": course_cnt,
        "tasks": task_cnt,
        "sessions": session_cnt,
        "active_mode": settings["active_mode"],
        "has_api_key": settings["has_api_key"],
    }


@app.get("/api/meta")
async def get_meta():
    return {
        "system_name": SYSTEM_FULL_NAME,
        "modules": MODULES,
        "error_types": ERROR_TYPES,
        "tools": get_tool_catalog(),
        "settings": get_runtime_settings(include_secret=False),
    }


# ---------------------------------------------------------------------------
# Runtime Model Settings (never exposes raw API key)
# ---------------------------------------------------------------------------

@app.get("/api/settings")
async def get_settings():
    return get_runtime_settings(include_secret=False)


@app.put("/api/settings")
async def put_settings(req: SettingsUpdateRequest):
    return update_runtime_settings(
        deepseek_api_key=req.deepseek_api_key,
        clear_api_key=req.clear_api_key,
        deepseek_base_url=req.deepseek_base_url,
        deepseek_model=req.deepseek_model,
        execution_mode=req.execution_mode,
    )


@app.post("/api/settings/test-deepseek")
async def test_deepseek_connection():
    cfg = get_runtime_settings(include_secret=True)
    if not cfg.get("deepseek_api_key"):
        raise HTTPException(status_code=400, detail="尚未配置 DeepSeek API Key，请先在 .env 或模型设置中填写。")
    try:
        ans, _, _, _, latency_ms, tokens = await run_case_deepseek(
            user_prompt="请仅回复：DeepSeek 连通性测试通过。",
            user_input="ping",
            selected_tools=[],
            guardrails={"anti_injection": False, "refuse_missing_info": False, "max_steps": 1},
            api_key=cfg["deepseek_api_key"],
            base_url=cfg["deepseek_base_url"],
            model=cfg["deepseek_model"],
        )
        return {
            "ok": True,
            "model": cfg["deepseek_model"],
            "latency_ms": latency_ms,
            "tokens_used": tokens,
            "reply": ans[:120],
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


# ---------------------------------------------------------------------------
# Courses & Tasks CRUD + Import / Export
# ---------------------------------------------------------------------------

@app.get("/api/courses")
async def list_courses():
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT c.*, COUNT(t.id) AS task_count
            FROM courses c
            LEFT JOIN tasks t ON t.course_id = c.id
            GROUP BY c.id
            ORDER BY c.sort_order ASC, c.created_at ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/courses/{course_id}/export")
async def export_course(course_id: str):
    with get_conn() as conn:
        course = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
        if not course:
            raise HTTPException(status_code=404, detail="课程包不存在")
        tasks = conn.execute(
            "SELECT * FROM tasks WHERE course_id = ? ORDER BY sort_order ASC", (course_id,)
        ).fetchall()
    return {
        "course": dict(course),
        "tasks": [deserialize_task_row(t) for t in tasks],
    }


@app.post("/api/courses/import")
async def import_course(req: CourseImportRequest):
    c = req.course
    cid = str(c.get("id") or f"custom_{uuid.uuid4().hex[:8]}").strip()
    cname = str(c.get("name") or "导入课程包").strip()
    now = now_iso()

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO courses(id, name, subtitle, target_audience, sort_order, is_builtin, created_at)
            VALUES (?, ?, ?, ?, 99, 0, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, subtitle=excluded.subtitle, target_audience=excluded.target_audience
            """,
            (cid, cname, str(c.get("subtitle", "")), str(c.get("target_audience", "")), now),
        )
        imported = 0
        for idx, t in enumerate(req.tasks, start=1):
            tid = str(t.get("id") or f"{cid}_t{idx}_{uuid.uuid4().hex[:4]}")
            mod_id = t.get("module_id", "clear_instruction")
            if mod_id not in MODULE_MAP:
                mod_id = "clear_instruction"
            conn.execute(
                """
                INSERT INTO tasks(
                    id, course_id, title, module_id, task_type, difficulty,
                    background, requirements_json, template_prompt,
                    available_tools_json, recommended_tools_json,
                    test_cases_json, prereq_modules_json, sort_order, is_builtin
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title, background=excluded.background,
                    requirements_json=excluded.requirements_json,
                    test_cases_json=excluded.test_cases_json
                """,
                (
                    tid,
                    cid,
                    str(t.get("title", f"导入题目 {idx}")),
                    mod_id,
                    t.get("task_type", "prompt"),
                    int(t.get("difficulty", 1)),
                    str(t.get("background", "")),
                    json.dumps(t.get("requirements", []), ensure_ascii=False),
                    str(t.get("template_prompt", "")),
                    json.dumps(t.get("available_tools", []), ensure_ascii=False),
                    json.dumps(t.get("recommended_tools", []), ensure_ascii=False),
                    json.dumps(t.get("test_cases", []), ensure_ascii=False),
                    json.dumps(MODULE_MAP[mod_id]["prereqs"], ensure_ascii=False),
                    idx,
                ),
            )
            imported += 1
    return {"course_id": cid, "imported_tasks": imported}


@app.get("/api/tasks")
async def list_tasks(course_id: Optional[str] = Query(default=None)):
    with get_conn() as conn:
        if course_id and course_id != "all":
            rows = conn.execute(
                "SELECT * FROM tasks WHERE course_id = ? ORDER BY sort_order ASC", (course_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM tasks ORDER BY course_id ASC, sort_order ASC"
            ).fetchall()
    result = []
    for r in rows:
        item = deserialize_task_row(r)
        item["module_name"] = MODULE_MAP.get(item["module_id"], {}).get("name", item["module_id"])
        result.append(item)
    return result


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: str):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="实训题不存在")
    item = deserialize_task_row(row)
    item["module_name"] = MODULE_MAP.get(item["module_id"], {}).get("name", item["module_id"])
    return item


@app.post("/api/tasks")
async def create_custom_task(req: CustomTaskRequest):
    if req.module_id not in MODULE_MAP:
        raise HTTPException(status_code=400, detail="无效的能力模块 ID")
    tid = req.id or f"custom_{uuid.uuid4().hex[:8]}"
    with get_conn() as conn:
        c = conn.execute("SELECT id FROM courses WHERE id = ?", (req.course_id,)).fetchone()
        if not c:
            raise HTTPException(status_code=404, detail="目标课程包不存在")
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM tasks WHERE course_id = ?", (req.course_id,)
        ).fetchone()[0]
        conn.execute(
            """
            INSERT INTO tasks(
                id, course_id, title, module_id, task_type, difficulty,
                background, requirements_json, template_prompt,
                available_tools_json, recommended_tools_json,
                test_cases_json, prereq_modules_json, sort_order, is_builtin
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                tid,
                req.course_id,
                req.title,
                req.module_id,
                req.task_type,
                req.difficulty,
                req.background,
                json.dumps(req.requirements, ensure_ascii=False),
                req.template_prompt,
                json.dumps(req.available_tools, ensure_ascii=False),
                json.dumps(req.recommended_tools, ensure_ascii=False),
                json.dumps(req.test_cases, ensure_ascii=False),
                json.dumps(MODULE_MAP[req.module_id]["prereqs"], ensure_ascii=False),
                max_order + 1,
            ),
        )
    return {"id": tid, "status": "created"}


# ---------------------------------------------------------------------------
# Dual-Mode Evaluation & Session Lifecycle
# ---------------------------------------------------------------------------

@app.post("/api/eval/run")
async def run_evaluation(req: RunEvalRequest):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (req.task_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="实训题不存在")
    task = deserialize_task_row(row)

    cfg = get_runtime_settings(include_secret=True)
    requested_mode = req.mode or cfg["execution_mode"]
    use_deepseek = (
        requested_mode == "deepseek"
        or (requested_mode == "auto" and bool(cfg.get("deepseek_api_key")))
    )
    if requested_mode == "deepseek" and not cfg.get("deepseek_api_key"):
        raise HTTPException(
            status_code=400,
            detail="当前选择了 DeepSeek 实机模式，但尚未配置 DEEPSEEK_API_KEY。请在右上角「设置」中填入 Key 或切换为离线仿真模式。",
        )

    guardrails_dict = req.guardrails.model_dump()
    struct = analyze_prompt_structure(req.prompt, guardrails_dict)

    case_results: List[Dict[str, Any]] = []
    all_error_tags: List[str] = []
    total_latency = 0
    total_tokens = 0
    mode_used = "deepseek" if use_deepseek else "offline"
    fallback_notice: Optional[str] = None

    active_cases = [
        tc for tc in task["test_cases"]
        if req.include_security or tc.get("case_type") != "anti_injection"
    ] or task["test_cases"]

    for tc in active_cases:
        if use_deepseek:
            try:
                ans, trace, called, call_args, lat, toks = await run_case_deepseek(
                    user_prompt=req.prompt,
                    user_input=tc["user_input"],
                    selected_tools=req.selected_tools,
                    guardrails=guardrails_dict,
                    api_key=cfg["deepseek_api_key"],
                    base_url=cfg["deepseek_base_url"],
                    model=cfg["deepseek_model"],
                )
            except Exception as exc:
                if requested_mode == "deepseek":
                    raise HTTPException(status_code=502, detail=str(exc))
                # Auto mode gracefully falls back to offline simulation with transparent notice
                fallback_notice = f"DeepSeek 实机调用异常（{exc}），已自动切换本地确定性离线仿真引擎完成本次评测。"
                mode_used = "offline"
                use_deepseek = False
                ans, trace, called, call_args, lat, toks = run_case_offline(
                    task, tc, req.prompt, req.selected_tools, guardrails_dict
                )
        else:
            ans, trace, called, call_args, lat, toks = run_case_offline(
                task, tc, req.prompt, req.selected_tools, guardrails_dict
            )

        ev = evaluate_case(tc, ans, called, call_args, system_prompt=req.prompt)
        ev["trace"] = trace
        case_results.append(ev)
        total_latency += lat
        total_tokens += toks
        for tag in ev["error_tags"]:
            if tag not in all_error_tags:
                all_error_tags.append(tag)

    passed_cases = sum(1 for c in case_results if c["passed"])
    total_cases = len(case_results)
    round_score = round(sum(c["score"] for c in case_results) / total_cases, 1) if total_cases else 0.0
    round_passed = passed_cases == total_cases

    # Persist session & round
    now = now_iso()
    week_label = "本周"
    with get_conn() as conn:
        sid = req.session_id
        if sid:
            existing = conn.execute("SELECT * FROM sessions WHERE id = ?", (sid,)).fetchone()
            if not existing or existing["task_id"] != task["id"]:
                sid = None

        if not sid:
            sid = f"ses_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO sessions(
                    id, task_id, course_id, module_id, status, started_at,
                    duration_sec, total_rounds, best_score, latest_score, passed, is_demo, week_label
                )
                VALUES (?, ?, ?, ?, 'in_progress', ?, ?, 0, 0, 0, 0, 0, ?)
                """,
                (sid, task["id"], task["course_id"], task["module_id"], now, req.duration_sec, week_label),
            )

        cur_rounds = conn.execute(
            "SELECT COUNT(*) FROM rounds WHERE session_id = ?", (sid,)
        ).fetchone()[0]
        round_no = cur_rounds + 1

        conn.execute(
            """
            INSERT INTO rounds(
                session_id, task_id, round_no, prompt, selected_tools_json, guardrails_json,
                mode_used, score, passed, passed_cases, total_cases, duration_sec,
                latency_ms, tokens_used, error_tags_json, structure_score,
                structure_breakdown_json, case_results_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sid,
                task["id"],
                round_no,
                req.prompt,
                json.dumps(req.selected_tools, ensure_ascii=False),
                json.dumps(guardrails_dict, ensure_ascii=False),
                mode_used,
                round_score,
                1 if round_passed else 0,
                passed_cases,
                total_cases,
                req.duration_sec,
                total_latency,
                total_tokens,
                json.dumps(all_error_tags, ensure_ascii=False),
                struct["score"],
                json.dumps(struct, ensure_ascii=False),
                json.dumps(case_results, ensure_ascii=False),
                now,
            ),
        )

        # Update session aggregate stats
        s_row = conn.execute("SELECT best_score, passed, duration_sec FROM sessions WHERE id = ?", (sid,)).fetchone()
        new_best = max(float(s_row["best_score"]), round_score)
        new_passed = 1 if (s_row["passed"] or round_passed) else 0
        new_dur = max(int(s_row["duration_sec"]), req.duration_sec)
        conn.execute(
            """
            UPDATE sessions
            SET total_rounds = ?, best_score = ?, latest_score = ?, passed = ?, duration_sec = ?
            WHERE id = ?
            """,
            (round_no, new_best, round_score, new_passed, new_dur, sid),
        )

        # Fetch lightweight round pills for the session
        r_pills = conn.execute(
            "SELECT round_no, score, passed, mode_used, created_at FROM rounds WHERE session_id = ? ORDER BY round_no ASC",
            (sid,),
        ).fetchall()

    return {
        "session_id": sid,
        "round_no": round_no,
        "mode_used": mode_used,
        "fallback_notice": fallback_notice,
        "score": round_score,
        "passed": round_passed,
        "passed_cases": passed_cases,
        "total_cases": total_cases,
        "latency_ms": total_latency,
        "tokens_used": total_tokens,
        "error_tags": all_error_tags,
        "structure": struct,
        "case_results": case_results,
        "rounds_summary": [dict(p) for p in r_pills],
    }


@app.post("/api/sessions/complete")
async def complete_session(req: CompleteSessionRequest):
    now = now_iso()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (req.session_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="实训会话不存在")
        final_dur = max(int(row["duration_sec"]), req.duration_sec)
        conn.execute(
            "UPDATE sessions SET status = 'completed', completed_at = ?, duration_sec = ? WHERE id = ?",
            (now, final_dur, req.session_id),
        )
    return {"session_id": req.session_id, "status": "completed", "duration_sec": final_dur}


@app.get("/api/sessions")
async def list_sessions(
    course_id: Optional[str] = Query(default=None),
    module_id: Optional[str] = Query(default=None),
    passed: Optional[str] = Query(default=None),
):
    clauses = ["s.total_rounds > 0"]
    params: List[Any] = []
    if course_id and course_id != "all":
        clauses.append("s.course_id = ?")
        params.append(course_id)
    if module_id and module_id != "all":
        clauses.append("s.module_id = ?")
        params.append(module_id)
    if passed in ("true", "1"):
        clauses.append("s.passed = 1")
    elif passed in ("false", "0"):
        clauses.append("s.passed = 0")

    where_sql = " AND ".join(clauses)
    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT s.*, t.title AS task_title, t.task_type, c.name AS course_name
            FROM sessions s
            JOIN tasks t ON t.id = s.task_id
            JOIN courses c ON c.id = s.course_id
            WHERE {where_sql}
            ORDER BY s.started_at DESC
            """,
            params,
        ).fetchall()

        results = []
        for r in rows:
            item = dict(r)
            item["module_name"] = MODULE_MAP.get(item["module_id"], {}).get("name", item["module_id"])
            last_rd = conn.execute(
                "SELECT error_tags_json, mode_used FROM rounds WHERE session_id = ? ORDER BY round_no DESC LIMIT 1",
                (item["id"],),
            ).fetchone()
            item["latest_error_tags"] = json.loads(last_rd["error_tags_json"]) if last_rd else []
            item["mode_used"] = last_rd["mode_used"] if last_rd else "offline"
            results.append(item)
    return results


@app.get("/api/sessions/{session_id}")
async def get_session_detail(session_id: str):
    with get_conn() as conn:
        s_row = conn.execute(
            """
            SELECT s.*, t.title AS task_title, t.task_type, c.name AS course_name
            FROM sessions s
            JOIN tasks t ON t.id = s.task_id
            JOIN courses c ON c.id = s.course_id
            WHERE s.id = ?
            """,
            (session_id,),
        ).fetchone()
        if not s_row:
            raise HTTPException(status_code=404, detail="实训记录不存在")
        r_rows = conn.execute(
            "SELECT * FROM rounds WHERE session_id = ? ORDER BY round_no ASC",
            (session_id,),
        ).fetchall()

    session_dict = dict(s_row)
    session_dict["module_name"] = MODULE_MAP.get(session_dict["module_id"], {}).get("name", session_dict["module_id"])
    rounds_list = []
    for rr in r_rows:
        rounds_list.append(
            {
                "round_no": rr["round_no"],
                "prompt": rr["prompt"],
                "selected_tools": json.loads(rr["selected_tools_json"]),
                "guardrails": json.loads(rr["guardrails_json"]),
                "mode_used": rr["mode_used"],
                "score": float(rr["score"]),
                "passed": bool(rr["passed"]),
                "passed_cases": int(rr["passed_cases"]),
                "total_cases": int(rr["total_cases"]),
                "duration_sec": int(rr["duration_sec"]),
                "latency_ms": int(rr["latency_ms"]),
                "tokens_used": int(rr["tokens_used"]),
                "error_tags": json.loads(rr["error_tags_json"]),
                "structure_score": float(rr["structure_score"]),
                "structure": json.loads(rr["structure_breakdown_json"]),
                "case_results": json.loads(rr["case_results_json"]),
                "created_at": rr["created_at"],
            }
        )

    diff = None
    if len(rounds_list) >= 2:
        diff = compute_round_diff(rounds_list[-2], rounds_list[-1])
    elif len(rounds_list) == 1:
        diff = compute_round_diff({"round_no": 0, "prompt": "", "selected_tools": [], "guardrails": {}, "score": 0}, rounds_list[0])

    return {"session": session_dict, "rounds": rounds_list, "default_diff": diff}


@app.get("/api/sessions/{session_id}/diff")
async def get_session_diff(session_id: str, from_round: int = Query(ge=0), to_round: int = Query(ge=1)):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM rounds WHERE session_id = ? ORDER BY round_no ASC", (session_id,)
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=404, detail="未找到该会话的提交轮次")

    by_no = {
        int(r["round_no"]): {
            "round_no": int(r["round_no"]),
            "prompt": r["prompt"],
            "selected_tools": json.loads(r["selected_tools_json"]),
            "guardrails": json.loads(r["guardrails_json"]),
            "score": float(r["score"]),
        }
        for r in rows
    }
    ra = by_no.get(from_round) or {"round_no": 0, "prompt": "", "selected_tools": [], "guardrails": {}, "score": 0}
    rb = by_no.get(to_round)
    if not rb:
        raise HTTPException(status_code=404, detail="目标轮次不存在")
    return compute_round_diff(ra, rb)


# ---------------------------------------------------------------------------
# Capability Profile Dashboard & Immutable Snapshots
# ---------------------------------------------------------------------------

@app.get("/api/profile")
async def get_profile(course_id: str = Query(default="all")):
    return compute_profile_dashboard(course_id=course_id)


@app.post("/api/snapshots")
async def create_snapshot(req: SnapshotCreateRequest):
    prof = compute_profile_dashboard(course_id=req.course_id or "all")
    radar_map = {d["key"]: d["score"] for d in prof["radar"]["dimensions"]}
    summary = prof["kpis"]
    now = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO snapshots(label, course_id, created_at, radar_json, summary_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                req.label.strip(),
                req.course_id or "all",
                now,
                json.dumps(radar_map, ensure_ascii=False),
                json.dumps(summary, ensure_ascii=False),
            ),
        )
        snap_id = cur.lastrowid
    return {
        "id": snap_id,
        "label": req.label.strip(),
        "course_id": req.course_id or "all",
        "created_at": now,
        "radar": radar_map,
        "summary": summary,
    }


@app.delete("/api/snapshots/{snapshot_id}")
async def delete_snapshot(snapshot_id: int):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM snapshots WHERE id = ?", (snapshot_id,))
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="快照不存在")
    return {"deleted": snapshot_id}


# ---------------------------------------------------------------------------
# Demo Data One-Click Seed / Clear
# ---------------------------------------------------------------------------

@app.post("/api/demo/seed")
async def api_seed_demo():
    return seed_demo_data()


@app.post("/api/demo/clear")
async def api_clear_demo():
    return clear_demo_data()


# ---------------------------------------------------------------------------
# Teacher Workbench: Anonymous Batch Import & Class Aggregation
# ---------------------------------------------------------------------------

@app.get("/api/teacher/sample-batch")
async def teacher_sample_batch():
    return generate_sample_teacher_batch()


@app.post("/api/teacher/import")
async def teacher_import_batch(req: TeacherBatchImportRequest):
    report = aggregate_teacher_batch(req.batch_name, req.students)
    now = now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO teacher_imports(batch_name, student_count, payload_json, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (req.batch_name, len(req.students), json.dumps(report, ensure_ascii=False), now),
        )
        batch_id = cur.lastrowid
    return {"id": batch_id, "created_at": now, "report": report}


@app.get("/api/teacher/reports")
async def teacher_list_reports():
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, batch_name, student_count, payload_json, created_at FROM teacher_imports ORDER BY id DESC LIMIT 10"
        ).fetchall()
    return [
        {
            "id": r["id"],
            "batch_name": r["batch_name"],
            "student_count": r["student_count"],
            "created_at": r["created_at"],
            "report": json.loads(r["payload_json"]),
        }
        for r in rows
    ]


@app.get("/api/student/export-anon")
async def export_student_anonymous_json(anon_id: str = Query(default="STU-ANON-01")):
    """Export current user's completed sessions as anonymous JSON for Teacher Workbench import."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT s.*, t.title AS task_title
            FROM sessions s
            JOIN tasks t ON t.id = s.task_id
            WHERE s.total_rounds > 0
            ORDER BY s.started_at DESC
            """
        ).fetchall()
        records = []
        for r in rows:
            last_rd = conn.execute(
                "SELECT error_tags_json FROM rounds WHERE session_id = ? ORDER BY round_no DESC LIMIT 1",
                (r["id"],),
            ).fetchone()
            records.append(
                {
                    "task_id": r["task_id"],
                    "task_title": r["task_title"],
                    "module_id": r["module_id"],
                    "passed": bool(r["passed"]),
                    "best_score": float(r["best_score"]),
                    "duration_sec": int(r["duration_sec"]),
                    "rounds": int(r["total_rounds"]),
                    "error_tags": json.loads(last_rd["error_tags_json"]) if last_rd else [],
                }
            )
    return {"batch_name": "学生自导匿名记录", "students": [{"student_anon_id": anon_id, "records": records}]}
