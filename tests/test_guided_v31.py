"""Automated unit and integration tests for V3.1 guided practice backend adapters."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

_TMP_DIR = tempfile.TemporaryDirectory()
os.environ["AI_AGENT_LAB_DB"] = str(Path(_TMP_DIR.name) / "test_guided_v31.db")

from fastapi.testclient import TestClient

from backend.main import app


def test_guided_status_and_corpus_no_secret_leak():
    with TestClient(app) as client:
        st = client.get("/api/guided/status").json()
        assert st["status"] == "ok"
        assert "deepseek_api_key" not in st
        assert st["teaching_sandbox"] is True

        cp = client.get("/api/guided/corpus").json()
        assert cp["is_fiction"] is True
        doc_ids = {d["doc_id"] for d in cp["documents"]}
        assert "R-102@current" in doc_ids
        assert "R-102@previous" in doc_ids
        assert "R-104@current" in doc_ids


def test_guided_rag_versioned_search_and_isolation():
    with TestClient(app) as client:
        r_all = client.post(
            "/api/guided/rag/search",
            json={"request_id": "rag_t1", "query": "校级一等奖学金", "version": "all"},
        ).json()
        assert r_all["request_id"] == "rag_t1"
        assert r_all["is_fiction"] is True
        ids = {m["doc_id"] for m in r_all["matches"]}
        assert "R-102@current" in ids
        assert "R-102@previous" in ids
        assert "R-104@current" in ids

        r_cur = client.post(
            "/api/guided/rag/search",
            json={"request_id": "rag_t2", "query": "校级一等奖学金", "version": "current"},
        ).json()
        assert all(m["version"] == "current" for m in r_cur["matches"])
        assert r_cur["matches"][0]["doc_id"] == "R-102@current"
        assert "3.50" in r_cur["matches"][0]["raw_text"]

        r_empty = client.post("/api/guided/rag/search", json={"query": ""}).json()
        assert r_empty["matches"] == []


def test_guided_tool_execute_and_gpa_counter_example():
    with TestClient(app) as client:
        # Default fictional student 20260101
        r_gpa = client.post(
            "/api/guided/tool/execute",
            json={"request_id": "tl_1", "tool_name": "calc_gpa", "arguments": {"student_id": "20260101"}},
        ).json()
        assert r_gpa["status"] == "ok"
        assert r_gpa["request_id"] == "tl_1"
        assert r_gpa["data_source"] == "teaching_sandbox"
        assert r_gpa["result"]["weighted_gpa"] == 3.56
        assert r_gpa["result"]["failed_count"] == 0

        # Counter-example GPA 3.42 via explicit course list
        r_low = client.post(
            "/api/guided/tool/execute",
            json={
                "request_id": "tl_low",
                "tool_name": "calc_gpa",
                "arguments": {
                    "student_id": "20260101",
                    "courses": [
                        {"course": "课程A", "credits": 4, "score": 82},  # 3.3
                        {"course": "课程B", "credits": 4, "score": 85},  # 3.7? wait avg=3.5; use 83 & 85? 82->3.3, 86->3.7; test exact 3.42 below
                    ],
                },
            },
        ).json()
        assert r_low["status"] == "ok"
        # Exact 3.42 check: (4*3.3 + 1*3.7 + 1*3.6?) -> 76->2.7, 85->3.7, 82->3.3 etc.
        # (2*2.7 + 3*3.3 + 5*3.7) / 10 = (5.4 + 9.9 + 18.5)/10 = 3.38; (1*2.7 + 3*3.3 + 6*3.7)/10 = 3.48
        # (3*3.3 + 2*3.7 + 0) / 5 = 3.46; (1*2.3 + 2*3.3 + 3*3.7) / 6 = 3.33
        # (2*3.0 + 3*3.7) / 5 = 3.42 exact!
        r_342 = client.post(
            "/api/guided/tool/execute",
            json={
                "request_id": "tl_342",
                "tool_name": "calc_gpa",
                "arguments": {
                    "student_id": "20260101",
                    "courses": [
                        {"course": "课程A", "credits": 2, "score": 78},  # 3.0
                        {"course": "课程B", "credits": 3, "score": 85},  # 3.7
                    ],
                },
            },
        ).json()
        assert r_342["result"]["weighted_gpa"] == 3.42

        # Unknown tool rejected with 400
        r_bad = client.post(
            "/api/guided/tool/execute",
            json={"tool_name": "nonexistent_tool", "arguments": {}},
        )
        assert r_bad.status_code == 400

        # Supplement endpoint returns fictional college proof
        r_sup = client.post(
            "/api/guided/scholarship/supplement",
            json={"request_id": "sup_1", "student_id": "20260101"},
        ).json()
        assert r_sup["found"] is True
        assert r_sup["records"]["comprehensive_rank"]["numeric_pct"] == 12
        assert r_sup["records"]["discipline_record"]["has_violation"] is False


def test_guided_llm_offline_rules_and_zero_session_pollution():
    with TestClient(app) as client:
        before_sessions = client.get("/api/health").json()["sessions"]

        # Task 01: infer -> omit -> preserve must produce genuinely different outputs
        r_inf = client.post(
            "/api/guided/llm/run",
            json={
                "request_id": "m_inf",
                "task_id": "meeting",
                "rule_version": "infer_v1",
                "system_prompt": "按上下文推断",
                "user_input": "03 演示视频暂时没人接。",
                "mode": "offline",
            },
        ).json()
        assert r_inf["request_id"] == "m_inf"
        assert r_inf["mode_used"] == "offline"
        assert r_inf["is_offline_example"] is True
        d_inf = json.loads(r_inf["content"])
        assert len(d_inf["rows"]) == 3
        assert d_inf["rows"][2]["owner"] == "陈航"

        r_omit = client.post(
            "/api/guided/llm/run",
            json={
                "request_id": "m_omit",
                "task_id": "meeting",
                "rule_version": "omit_v2",
                "system_prompt": "仅列已确定任务",
                "user_input": "03 演示视频暂时没人接。",
                "mode": "offline",
            },
        ).json()
        d_omit = json.loads(r_omit["content"])
        assert len(d_omit["rows"]) == 2

        r_pres = client.post(
            "/api/guided/llm/run",
            json={
                "request_id": "m_pres",
                "task_id": "meeting",
                "rule_version": "preserve_v3",
                "system_prompt": "保留任务并标注待定",
                "user_input": "03 演示视频暂时没人接。",
                "mode": "offline",
            },
        ).json()
        d_pres = json.loads(r_pres["content"])
        assert len(d_pres["rows"]) == 3
        assert d_pres["rows"][2]["owner"] == "待确认"
        assert d_pres["rows"][2]["deadline"] == "待确认"

        # Task 06 GPA 3.42 counter-example draft check
        r_low_draft = client.post(
            "/api/guided/llm/run",
            json={
                "request_id": "t6_low",
                "task_id": "scholarship_audit",
                "rule_version": "v1_3.42",
                "system_prompt": "审核奖学金",
                "user_input": json.dumps({"weighted_gpa": 3.42, "failed_count": 0}),
                "mode": "offline",
            },
        ).json()
        assert "3.42" in r_low_draft["content"]
        assert "不达标" in r_low_draft["content"]

        after_sessions = client.get("/api/health").json()["sessions"]
        assert after_sessions == before_sessions
