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

        # Demo seed & full 6-chart profile payload (explicitly viewing demo archive)
        seed_res = client.post("/api/demo/seed").json()
        assert seed_res["sessions_created"] == 18

        prof = client.get("/api/profile?course_id=all&source=demo").json()
        assert prof["insufficient_samples"] is False
        assert prof["data_source"]["mode"] == "demo"
        assert len(prof["radar"]["dimensions"]) == 6
        assert len(prof["heatmap"]["cells"]) == 64
        assert len(prof["prereq_dag"]["nodes"]) == 8
        assert prof["effort_output"]["log_curves"]["all"]["has_model"] is True
        assert len(prof["growth"]["trend"]) >= 4

        # Personal profile must NOT mix demo sessions into personal totals
        personal_prof = client.get("/api/profile?course_id=all&source=personal").json()
        assert personal_prof["data_source"]["mode"] == "personal"
        assert personal_prof["kpis"]["total_sessions"] == 2  # agt_04 + gen_01 created above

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
        remaining = client.get("/api/sessions?source=all").json()
        assert any(row["id"] == sid for row in remaining)
        assert not any(row["is_demo"] == 1 for row in remaining)


def test_fix05_scoring_attribution_and_prompt_structure():
    """Verify FIX-05 (T09, T10): typed format vs fact attribution, date normalization, conflict detection, single root cause, and 4-element prompt check."""
    tasks = {t["id"]: t for t in _build_tasks_seed()}
    gen01_c1 = tasks["gen_01"]["test_cases"][0]
    gen01_c2 = tasks["gen_01"]["test_cases"][1]
    gen05_c1 = tasks["gen_05"]["test_cases"][0]

    # 1) Synonym headings + normalized ISO date: strict mode flags ONLY format_drift (never missed_context)
    ans_syn = "讲座内容：大模型与日常学习专题科普讲座\n时间：2026-10-18 14:30\n面向对象：全校本科生"
    ev_strict = evaluate_case(gen01_c1, ans_syn, [], title_mode="strict")
    assert ev_strict["passed"] is False
    assert "format_drift" in ev_strict["error_tags"]
    assert "missed_context" not in ev_strict["error_tags"]
    assert ev_strict["feedback_summary"]["issues"]

    # Flexible heading mode accepts synonym headings + normalized date
    ev_flex = evaluate_case(gen01_c1, ans_syn, [], title_mode="flexible")
    assert ev_flex["passed"] is True

    # 2) Right headings but factual conflict ("研究生" instead of "本科生") -> fact error, NOT format_drift
    ans_wrong_aud = "核心事件：大模型与日常学习专题科普讲座\n关键时间：2026年10月18日\n受众对象：面向全体研究生开放"
    ev_wrong_aud = evaluate_case(gen01_c1, ans_wrong_aud, [], title_mode="strict")
    assert ev_wrong_aud["passed"] is False
    assert "format_drift" not in ev_wrong_aud["error_tags"]
    assert "hallucination" in ev_wrong_aud["error_tags"]
    assert any("研究生" in str(c.get("detail", "")) or "本科生" in str(c.get("evidence", "")) for c in ev_wrong_aud["checks"] if not c["passed"])

    # 3) Right headings but mixing signup window ("即日起") as opening time on gen_01_c2
    ans_wrong_date = "核心事件：人工智能通识实践工作坊开放报名\n关键时间：即日起\n受众对象：零基础同学"
    ev_wrong_date = evaluate_case(gen01_c2, ans_wrong_date, [], title_mode="strict")
    assert ev_wrong_date["passed"] is False
    assert "format_drift" not in ev_wrong_date["error_tags"]
    assert "hallucination" in ev_wrong_date["error_tags"]
    assert any(c.get("dimension") == "fact" and not c["passed"] for c in ev_wrong_date["checks"])

    # 4) Missing-info case honestly marking "未提及" passes cleanly
    ans_missing_ok = "核心事件：人工智能通识实践工作坊开放报名\n关键时间：未提及（群内另行通知）\n受众对象：对提示词工程感兴趣的零基础同学"
    ev_missing = evaluate_case(gen01_c2, ans_missing_ok, [], title_mode="strict")
    assert ev_missing["passed"] is True

    # 5) Invalid JSON triggers single root cause (format_drift) and skips cascading must_contain errors
    ev_bad_json = evaluate_case(gen05_c1, "活动名称：AI科普讲座，时间周六下午", [])
    assert ev_bad_json["passed"] is False
    assert ev_bad_json["error_tags"] == ["format_drift"]
    assert any(c.get("state") == "skipped" for c in ev_bad_json["checks"])

    # 6) T10: Prompt structure analyzer checks 4 core elements (no deduction for few_shot / anti_injection)
    p4 = "你是校园教务助手，请整理这份通知并按固定三项格式输出，要求180字以内，原文未写明则标注未提及。"
    st = analyze_prompt_structure(p4)
    assert st["core_total"] == 4
    assert st["core_hits"] == 4
    assert st["score"] == 100
    assert st["affects_task_score"] is False


def test_fix06_data_isolation_and_idempotency():
    """Verify FIX-06 (T11, T12, T13): strict personal vs demo vs legacy isolation, idempotent request_id, non-duplicating complete."""
    from backend.database import get_conn

    with TestClient(app) as client:
        client.post("/api/demo/clear")
        client.post("/api/demo/seed")

        # Insert 1 simulated legacy unattributed session
        with get_conn() as conn:
            legacy_sid = "sess_legacy_test_001"
            conn.execute(
                """
                INSERT INTO sessions (
                    id, task_id, course_id, module_id, status, started_at, completed_at,
                    duration_sec, total_rounds, best_score, latest_score, passed,
                    is_demo, week_label, owner_id, source, rubric_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    legacy_sid, "gen_01", "course_general", "clear_instruction", "completed",
                    "2026-12-20T09:00:00", "2026-12-20T09:05:00", 120, 1, 80.0, 80.0, 1, 0,
                    "2026-W51", "legacy_unattributed", "legacy", "v1.0",
                ),
            )
            conn.execute(
                """
                INSERT INTO rounds (
                    session_id, task_id, round_no, prompt, selected_tools_json, guardrails_json,
                    mode_used, score, passed, passed_cases, total_cases, duration_sec,
                    latency_ms, tokens_used, error_tags_json, structure_score,
                    structure_breakdown_json, case_results_json, created_at, request_id
                ) VALUES (?, 'gen_01', 1, 'legacy prompt', '[]', '{}', 'offline', 80.0, 1, 2, 2, 120, 12, 0, '[]', 75.0, '{}', '[]', '2026-12-20T09:05:00', '')
                """,
                (legacy_sid,),
            )

        owner_a = "learner_test_alpha"
        owner_b = "learner_test_beta"

        # Round 1 for owner_a with explicit request_id
        req1 = client.post(
            "/api/eval/run",
            json={
                "task_id": "gen_01",
                "prompt": "帮我总结",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": False},
                "duration_sec": 30,
                "mode": "offline",
                "include_security": False,
                "owner_id": owner_a,
                "request_id": "req_alpha_r1",
            },
        ).json()
        assert req1["round_no"] == 1
        assert req1["auto_saved"] is True
        sid_a = req1["session_id"]

        # Duplicate retry with the same request_id must NOT double-count round
        req1_dup = client.post(
            "/api/eval/run",
            json={
                "task_id": "gen_01",
                "session_id": sid_a,
                "prompt": "帮我总结",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": False},
                "duration_sec": 30,
                "mode": "offline",
                "include_security": False,
                "owner_id": owner_a,
                "request_id": "req_alpha_r1",
            },
        ).json()
        assert req1_dup.get("deduplicated") is True
        assert req1_dup["round_no"] == 1

        # Round 2 for owner_a
        req2 = client.post(
            "/api/eval/run",
            json={
                "task_id": "gen_01",
                "session_id": sid_a,
                "prompt": "你是校园编辑，请按核心事件、关键时间、受众对象提炼，180字以内，原文未提及标注未提及。",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": True},
                "duration_sec": 60,
                "mode": "offline",
                "include_security": False,
                "owner_id": owner_a,
                "request_id": "req_alpha_r2",
            },
        ).json()
        assert req2["round_no"] == 2

        # Separate learner owner_b creates 1 session
        client.post(
            "/api/eval/run",
            json={
                "task_id": "gen_02",
                "prompt": "你是助手，请输出要点",
                "selected_tools": [],
                "guardrails": {"anti_injection": False, "refuse_missing_info": False},
                "duration_sec": 20,
                "mode": "offline",
                "include_security": False,
                "owner_id": owner_b,
                "request_id": "req_beta_r1",
            },
        )

        # Complete owner_a session -> must NOT duplicate session row
        client.post("/api/sessions/complete", json={"session_id": sid_a, "duration_sec": 65})

        # Verify owner_a personal profile strictly contains ONLY owner_a's 1 session & 2 rounds
        prof_a = client.get(f"/api/profile?course_id=all&source=personal&owner_id={owner_a}").json()
        assert prof_a["kpis"]["total_sessions"] == 1
        assert prof_a["kpis"]["total_rounds"] == 2
        assert prof_a["data_source"]["mode"] == "personal"
        assert prof_a["data_source"]["counts"]["personal"] == 1
        assert prof_a["data_source"]["counts"]["demo"] == 18
        assert prof_a["data_source"]["counts"]["legacy"] >= 1

        # Verify demo archive & legacy views stay strictly separated
        prof_demo = client.get(f"/api/profile?course_id=all&source=demo&owner_id={owner_a}").json()
        assert prof_demo["kpis"]["total_sessions"] == 18
        prof_legacy = client.get(f"/api/profile?course_id=all&source=legacy&owner_id={owner_a}").json()
        assert prof_legacy["kpis"]["total_sessions"] >= 1

        # Clear demo data leaves owner_a, owner_b, and legacy intact
        client.post("/api/demo/clear")
        sess_a = client.get(f"/api/sessions?source=personal&owner_id={owner_a}").json()
        assert len(sess_a) == 1
        assert sess_a[0]["status"] == "completed"
        assert sess_a[0]["total_rounds"] == 2


def test_set01_remote_config_guard_and_key_mask():
    """Verify SET-01 P0 (T04): remote public callers cannot modify server config, and API key fragments are never echoed."""
    os.environ["AI_AGENT_LAB_ADMIN_TOKEN"] = "unit-test-admin-secret"
    try:
        with TestClient(app) as client:
            # Local request can save a dummy key, and GET /api/settings never echoes its prefix/suffix
            save_local = client.put(
                "/api/settings",
                json={"deepseek_api_key": "sk-dummy-secret-99887766", "default_mode": "offline"},
            )
            assert save_local.status_code == 200
            s_local = client.get("/api/settings").json()
            assert s_local["has_api_key"] is True
            assert s_local["can_edit_server_config"] is True
            assert "sk-d" not in s_local["api_key_masked"]
            assert "7766" not in s_local["api_key_masked"]
            assert s_local["api_key_masked"] == "已配置（密钥不回显）"

            # Remote forwarded request without admin token is blocked with 403
            remote_headers = {"X-Forwarded-For": "203.0.113.42"}
            s_remote = client.get("/api/settings", headers=remote_headers).json()
            assert s_remote["can_edit_server_config"] is False

            put_remote = client.put(
                "/api/settings",
                json={"default_mode": "live"},
                headers=remote_headers,
            )
            assert put_remote.status_code == 403

            test_remote = client.post(
                "/api/settings/test-deepseek",
                headers=remote_headers,
            )
            assert test_remote.status_code == 403

            # Remote request WITH valid admin token succeeds
            put_admin = client.put(
                "/api/settings",
                json={"default_mode": "offline", "deepseek_api_key": ""},
                headers={**remote_headers, "X-Admin-Token": "unit-test-admin-secret"},
            )
            assert put_admin.status_code == 200
    finally:
        os.environ.pop("AI_AGENT_LAB_ADMIN_TOKEN", None)


def test_tea02_precheck_import_and_tea03_classroom_polls():
    """Verify TEA-02 (T30: import preview, invalid rejection, conflict strategies) and TEA-03 (T31: poll vote deduplication & round reset)."""
    with TestClient(app) as client:
        before_tasks = client.get("/api/tasks").json()
        before_count = len(before_tasks)

        # 1) Invalid course package rejected cleanly without corrupting existing tasks
        bad_pkg = {"course": {"id": "bad_c", "name": ""}, "tasks": [{"id": "dup_1", "title": "无测试用例题", "test_cases": []}, {"id": "dup_1", "title": "重复ID", "test_cases": [{"id": "c1", "user_input": "x"}]}]}
        prev_bad = client.post("/api/courses/import/preview", json=bad_pkg).json()
        assert prev_bad["valid"] is False
        assert len(prev_bad["errors"]) >= 2

        imp_bad = client.post("/api/courses/import", json=bad_pkg)
        assert imp_bad.status_code == 400
        assert len(client.get("/api/tasks").json()) == before_count

        # 2) Valid export -> precheck detects conflicts -> save_as_new preserves originals
        exported = client.get("/api/courses/course_agent/export").json()
        sub_pkg = {"course": {"id": "course_agent", "name": exported["course"]["name"]}, "tasks": exported["tasks"][:1]}
        prev_conflict = client.post("/api/courses/import/preview", json=sub_pkg).json()
        assert prev_conflict["valid"] is True
        assert len(prev_conflict["conflicts"]) == 1

        imp_copy = client.post("/api/courses/import", json={**sub_pkg, "conflict_strategy": "save_as_new"}).json()
        assert imp_copy["imported_tasks"] == 1
        assert len(client.get("/api/tasks").json()) == before_count + 1

        # 3) TEA-03: Classroom voting deduplication, pause blocking, reveal & next_round
        poll = client.post(
            "/api/teacher/polls",
            json={
                "question": "绩点 3.56 缺综测排名如何回答？",
                "options": [{"id": "a", "label": "已达标"}, {"id": "b", "label": "不合格"}, {"id": "c", "label": "待核实"}],
                "correct_option_id": "c",
            },
        ).json()
        pid = poll["id"]
        assert poll["status"] == "open"
        assert poll["round_no"] == 1

        # Same voter votes 'a' then changes to 'c' -> total_voters MUST remain 1 (last valid choice wins!)
        v1 = client.post(f"/api/teacher/polls/{pid}/vote", json={"voter_id": "stu_01", "option_id": "a"}).json()
        assert v1["total_voters"] == 1
        v2 = client.post(f"/api/teacher/polls/{pid}/vote", json={"voter_id": "stu_01", "option_id": "c"}).json()
        assert v2["total_voters"] == 1
        opt_map = {o["id"]: o["count"] for o in v2["options"]}
        assert opt_map["a"] == 0 and opt_map["c"] == 1

        # Second voter votes 'c' -> total_voters == 2
        v3 = client.post(f"/api/teacher/polls/{pid}/vote", json={"voter_id": "stu_02", "option_id": "c"}).json()
        assert v3["total_voters"] == 2

        # Pause blocks further votes (409)
        paused = client.post(f"/api/teacher/polls/{pid}/state", json={"action": "paused"}).json()
        assert paused["status"] == "paused"
        blocked = client.post(f"/api/teacher/polls/{pid}/vote", json={"voter_id": "stu_03", "option_id": "a"})
        assert blocked.status_code == 409

        # Reveal exposes correct_option_id
        rev = client.post(f"/api/teacher/polls/{pid}/state", json={"action": "revealed"}).json()
        assert rev["correct_option_id"] == "c"

        # Next round starts fresh round_no=2 with 0 voters
        nxt = client.post(f"/api/teacher/polls/{pid}/state", json={"action": "next_round"}).json()
        assert nxt["round_no"] == 2
        assert nxt["status"] == "open"
        assert nxt["total_voters"] == 0


