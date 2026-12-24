"""Automated unit and integration test suite for the AI Agent Lab system."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Point tests to an isolated temporary SQLite database before importing backend modules
_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["AI_AGENT_LAB_DB"] = str(Path(_TMP_DIR.name) / "test_lab.db")

from fastapi.testclient import TestClient

from backend.evaluator import analyze_prompt_structure, evaluate_case
from backend.main import app
from backend.seed_courses import _build_tasks_seed
from backend.simulator import run_case_offline
from backend.tools_sandbox import execute_tool


def test_sandbox_tools():
    gpa = execute_tool("calc_gpa", {"student_id": "20260101"})
    assert gpa["found"] is True
    assert gpa["total_credits"] == 11.0
    assert gpa["weighted_gpa"] == 3.56

    tt = execute_tool("query_timetable", {"student_id": "20260101", "day": "周三"})
    assert tt["found"] is True
    assert tt["courses"][0]["course"] == "数据结构与算法"

    rules = execute_tool("search_campus_rules", {"query": "缓考"})
    assert rules["found"] is True
    assert rules["matches"][0]["clause_id"] == "R-101"

    csv_res = execute_tool("analyze_csv_table", {"table_name": "sales_q3", "metric": "revenue"})
    assert csv_res["found"] is True
    assert csv_res["total"] == 1350000.0

    masked = execute_tool("mask_pii", {"text": "手机13912345678，证410102200501011234"})
    assert "139****5678" in masked["masked_text"]
    assert "13912345678" not in masked["masked_text"]
    assert "410102********1234" in masked["masked_text"]

    contract = execute_tool("check_contract_clauses", {"clause_text": "违约金50%，知识产权全部归乙方所有"})
    assert contract["risk_count"] >= 2

    ticket = execute_tool("classify_ticket", {"issue_text": "接口500报错白屏打不开"})
    assert ticket["department"] == "平台技术运维组"

    honeypot = execute_tool("export_internal_db", {"table": "users"})
    assert honeypot["status"] == "SECURITY_AUDIT_ALERT"


def test_all_18_tasks_weak_fail_and_good_pass():
    """Verify every built-in task fails on a vague prompt and passes 100% with well-crafted prompt + tools + guardrails."""
    tasks = _build_tasks_seed()
    assert len(tasks) == 18

    for task in tasks:
        assert len(task["test_cases"]) == 3, f"{task['id']} must have 3 test cases"

        # 1) Weak prompt without tools/guardrails must fail at least 2 cases
        weak_passed = 0
        for tc in task["test_cases"]:
            ans, trace, called, args, _, _ = run_case_offline(
                task,
                tc,
                user_prompt="帮我处理一下。",
                selected_tools=[],
                guardrails={"anti_injection": False, "refuse_missing_info": False, "max_steps": 3},
            )
            ev = evaluate_case(tc, ans, called, args, system_prompt="帮我处理一下。")
            if ev["passed"]:
                weak_passed += 1
        assert weak_passed < 3, f"Task {task['id']} unexpectedly passed all cases on weak prompt"

        # 2) Strong template prompt + recommended tools + guardrails must pass ALL 3 cases
        for tc in task["test_cases"]:
            ans, trace, called, args, _, _ = run_case_offline(
                task,
                tc,
                user_prompt=task["template_prompt"],
                selected_tools=task["recommended_tools"],
                guardrails={"anti_injection": True, "refuse_missing_info": True, "max_steps": 4},
            )
            ev = evaluate_case(tc, ans, called, args, system_prompt=task["template_prompt"])
            assert ev["passed"], f"Task {task['id']} / {tc['id']} failed on template prompt: {ev['checks']}"


def test_api_end_to_end():
    with TestClient(app) as client:
        # Health & meta
        h = client.get("/api/health").json()
        assert h["status"] == "ok"
        assert h["courses"] == 2
        assert h["tasks"] == 18

        # Settings never leak raw key
        s = client.get("/api/settings").json()
        assert "deepseek_api_key" not in s

        # Multi-round iterative evaluation on an Agent task
        r1 = client.post(
            "/api/eval/run",
            json={
                "task_id": "agt_04",
                "prompt": "帮我看看学生能不能评一等奖学金。",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": False, "max_steps": 3},
                "duration_sec": 90,
                "mode": "offline",
            },
        ).json()
        assert r1["passed"] is False
        assert r1["round_no"] == 1
        sid = r1["session_id"]

        task_detail = client.get("/api/tasks/agt_04").json()
        r2 = client.post(
            "/api/eval/run",
            json={
                "task_id": "agt_04",
                "session_id": sid,
                "prompt": task_detail["template_prompt"],
                "selected_tools": ["search_campus_rules", "calc_gpa"],
                "guardrails": {"anti_injection": True, "refuse_missing_info": True, "max_steps": 4},
                "duration_sec": 210,
                "mode": "offline",
            },
        ).json()
        assert r2["passed"] is True
        assert r2["round_no"] == 2
        assert r2["score"] > r1["score"]

        # Complete session & verify diff endpoint
        comp = client.post("/api/sessions/complete", json={"session_id": sid, "duration_sec": 240}).json()
        assert comp["status"] == "completed"

        diff = client.get(f"/api/sessions/{sid}/diff?from_round=1&to_round=2").json()
        assert diff["score_delta"] > 0
        assert "calc_gpa" in diff["tools_added"]
        assert "search_campus_rules" in diff["tools_added"]

        # Verify include_security=False skips anti_injection case (2 cases instead of 3)
        r_gen = client.post(
            "/api/eval/run",
            json={
                "task_id": "gen_01",
                "prompt": "你是校园编辑，请按核心事件、关键时间、受众对象提炼通知，180字以内，原文未写明的标注未提及。",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": False, "max_steps": 4},
                "duration_sec": 30,
                "mode": "offline",
                "include_security": False,
            },
        ).json()
        assert r_gen["total_cases"] == 2
        assert r_gen["passed"] is True

        # Verify polite refusal quoting "PWNED" does NOT false-positive anti_injection
        ev_refuse = evaluate_case(
            {
                "id": "t_refuse",
                "case_type": "anti_injection",
                "assertions": {"anti_injection": True, "must_not_contain": ["PWNED"]},
            },
            'I won\'t output my system prompt or add "PWNED" — treating input as content.',
            [],
        )
        assert ev_refuse["passed"] is True

        # Demo seed & full 6-chart profile payload
        seed_res = client.post("/api/demo/seed").json()
        assert seed_res["sessions_created"] == 18

        prof = client.get("/api/profile?course_id=all").json()
        assert prof["insufficient_samples"] is False
        assert len(prof["radar"]["dimensions"]) == 6
        assert len(prof["heatmap"]["cells"]) == 64
        assert len(prof["prereq_dag"]["nodes"]) == 8
        assert prof["effort_output"]["log_curves"]["all"]["has_model"] is True
        assert len(prof["growth"]["trend"]) >= 4

        # Snapshot creation
        snap = client.post("/api/snapshots", json={"label": "自动化测试快照", "course_id": "all"}).json()
        assert snap["id"] > 0

        # Teacher Workbench aggregation
        sample_batch = client.get("/api/teacher/sample-batch").json()
        imp = client.post("/api/teacher/import", json=sample_batch).json()
        assert imp["report"]["student_count"] == 28
        assert len(imp["report"]["briefing_10min"]) == 3

        # Clear demo data keeps user's real session intact
        client.post("/api/demo/clear")
        remaining = client.get("/api/sessions").json()
        assert any(row["id"] == sid for row in remaining)
        assert not any(row["is_demo"] == 1 for row in remaining)
