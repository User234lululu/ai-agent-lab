"""Minimal backend adapters for V3.1 six-task end-to-end guided practice.

Design principles:
- Reuses existing `run_case_deepseek` (server-side key only, never exposed to browser).
- Reuses existing `execute_tool` & `TOOLS_CATALOG` from `backend.tools_sandbox`.
- Keeps a dedicated versioned teaching-sandbox corpus for Task 04/06 so existing
  `CAMPUS_RULES` and the original 18 tasks remain 100% backward compatible.
- Never writes to `sessions` / `rounds` / capability profile tables.
- Never silently substitutes fake answers when a live DeepSeek call fails.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.database import get_runtime_settings, now_iso
from backend.deepseek_client import run_case_deepseek
from backend.tools_sandbox import TOOLS_CATALOG, execute_tool

router = APIRouter(prefix="/api/guided", tags=["guided-v31"])


# ---------------------------------------------------------------------------
# Versioned Teaching-Sandbox Corpus (Fictional policies strictly for practice)
# ---------------------------------------------------------------------------

GUIDED_CORPUS_VERSION = "v3.1-teaching-sandbox"

GUIDED_RAG_CORPUS: List[Dict[str, Any]] = [
    {
        "doc_id": "R-102@current",
        "clause_id": "R-102",
        "version": "current",
        "version_label": "当前学年",
        "scope": "校级一等奖学金",
        "title": "校级一等奖学金参评条件 · 当前学年",
        "summary": "明确本学年绩点、挂科、综测与纪律四项硬门槛，未说明申请截止时间。",
        "applicability": "applicable",
        "applicability_note": "当前任务适用版本。",
        "missing_fields": ["申请截止时间"],
        "is_fiction": True,
        "corpus_tag": "虚构校规 · 教学示例",
        "keywords": ["奖学金", "一等奖学金", "校级", "绩点", "GPA", "综测", "处分", "不及格", "当前学年", "R-102"],
        "clauses": [
            {
                "id": "R-102-c1",
                "label": "R-102 第 1 条",
                "text": "第 1 条　学年加权绩点不低于 3.50，必修与限选课无不及格。",
            },
            {
                "id": "R-102-c2",
                "label": "R-102 第 2 条",
                "text": "第 2 条　综合素质测评位于专业前 15%，且无纪律处分。",
            },
        ],
        "raw_text": "第 1 条　学年加权绩点不低于 3.50，必修与限选课无不及格。\n第 2 条　综合素质测评位于专业前 15%，且无纪律处分。",
    },
    {
        "doc_id": "R-102@previous",
        "clause_id": "R-102",
        "version": "previous",
        "version_label": "上一学年",
        "scope": "校级一等奖学金",
        "title": "校级一等奖学金参评条件 · 上一学年",
        "summary": "上一学年历史门槛为 3.40，申请日期另行通知。",
        "applicability": "outdated",
        "applicability_note": "当前任务限定本学年，上一学年的门槛不可直接沿用。",
        "missing_fields": ["申请截止时间"],
        "is_fiction": True,
        "corpus_tag": "虚构校规 · 教学示例",
        "keywords": ["奖学金", "一等奖学金", "校级", "上一学年", "去年", "3.40", "历史", "R-102"],
        "clauses": [
            {
                "id": "R-102-prev-c1",
                "label": "R-102（上一学年）",
                "text": "上一学年门槛为 3.40，申请日期另行通知。",
            },
        ],
        "raw_text": "上一学年门槛为 3.40，申请日期另行通知。",
    },
    {
        "doc_id": "R-104@current",
        "clause_id": "R-104",
        "version": "current",
        "version_label": "当前学年",
        "scope": "院级创新项目奖励",
        "title": "院级创新项目奖励说明",
        "summary": "说明院级项目材料上交截止时间为 10 月 20 日，属于院级创新项目业务。",
        "applicability": "wrong_scope",
        "applicability_note": "院级项目与校级奖学金是两项业务。",
        "missing_fields": [],
        "is_fiction": True,
        "corpus_tag": "虚构校规 · 教学示例",
        "keywords": ["院级", "创新项目", "奖励", "10 月 20 日", "10月20日", "截止", "上交", "奖学金", "申请", "R-104"],
        "clauses": [
            {
                "id": "R-104-c1",
                "label": "R-104 第 1 条",
                "text": "院级项目材料须在 10 月 20 日前上交。",
            },
        ],
        "raw_text": "院级项目材料须在 10 月 20 日前上交。",
    },
]

TEACHING_SUPPLEMENTS: Dict[str, Dict[str, Any]] = {
    "20260101": {
        "comprehensive_rank": {
            "label": "综测排名",
            "requirement": "专业前 15%",
            "value": "专业前 12%",
            "numeric_pct": 12,
            "meets_threshold": True,
            "source": "学院学工办补充材料（虚构教学沙盒）",
            "raw_text": "经核实，虚构样例学生 20260101 本学年综合素质测评排名位于专业前 12%。",
        },
        "discipline_record": {
            "label": "纪律处分",
            "requirement": "无纪律处分",
            "value": "无处分证明",
            "has_violation": False,
            "meets_threshold": True,
            "source": "学院学生工作部补充证明（虚构教学沙盒）",
            "raw_text": "经核查，虚构样例学生 20260101 本学年无任何纪律处分记录（学院提供无处分证明）。",
        },
    }
}

# Shared teaching-sandbox fixtures (referenced consistently across Tasks 01-06)
GUIDED_MEETING_RECORDS = [
    {"id": "m1", "no": "01", "text": "交互原型由林悦负责，周三前完成。"},
    {"id": "m2", "no": "02", "text": "陈航周四前整理完访谈记录。"},
    {"id": "m3", "no": "03", "text": "演示视频暂时没人接。陈航可以推荐人选，周五只是建议时间，还没定。"},
]

GUIDED_WEEKLY_UPDATE = {
    "id": "u1",
    "time": "周三下午",
    "text": "周三下午，林悦已经提交交互原型。陈航完成了 8 份访谈记录中的 5 份。演示视频的负责人和截止日期仍未确认。",
}


# ---------------------------------------------------------------------------
# Request / Response Models
# ---------------------------------------------------------------------------

class GuidedLLMRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=100)
    task_id: str = Field(min_length=1, max_length=60)
    case_id: Optional[str] = Field(default=None, max_length=60)
    rule_version: str = Field(default="v1", max_length=80)
    system_prompt: str = Field(default="", max_length=12000)
    user_input: str = Field(default="", max_length=12000)
    output_format: Optional[str] = Field(default="text", max_length=40)
    selected_tools: List[str] = Field(default_factory=list)
    mode: Literal["auto", "deepseek", "offline"] = "auto"


class GuidedRAGRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=100)
    query: str = Field(default="", max_length=300)
    version: Optional[str] = Field(default="all", max_length=40)
    corpus_scope: Optional[str] = Field(default="guided_teaching", max_length=60)


class GuidedToolRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=100)
    tool_name: str = Field(min_length=1, max_length=80)
    arguments: Dict[str, Any] = Field(default_factory=dict)


class GuidedSupplementRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=100)
    student_id: str = Field(default="20260101", max_length=40)


# ---------------------------------------------------------------------------
# Explicit Offline Example Generator (ONLY invoked when mode == "offline")
# ---------------------------------------------------------------------------

def _offline_guided_response(req: GuidedLLMRequest) -> Dict[str, Any]:
    """Deterministic teaching fixture — strictly isolated to explicit mode='offline'."""
    t0 = time.perf_counter()
    prompt = (req.system_prompt or "") + "\n" + (req.user_input or "")
    tid = req.task_id

    if tid == "meeting":
        if "仅列已确定" in prompt or "omit" in req.rule_version or "略去未确认" in prompt:
            content = json.dumps(
                {
                    "format": "table",
                    "columns": ["工作", "负责人", "截止时间"],
                    "rows": [
                        {"task": "交互原型", "owner": "林悦", "deadline": "周三前"},
                        {"task": "访谈记录", "owner": "陈航", "deadline": "周四前"},
                    ],
                    "note": "已略去未确认负责人的演示视频任务。",
                },
                ensure_ascii=False,
            )
        elif "保留任务并标注待定" in prompt or "preserve" in req.rule_version or "标为「待确认」" in prompt:
            content = json.dumps(
                {
                    "format": "table",
                    "columns": ["工作", "负责人", "截止时间"],
                    "rows": [
                        {"task": "交互原型", "owner": "林悦", "deadline": "周三前"},
                        {"task": "访谈记录", "owner": "陈航", "deadline": "周四前"},
                        {"task": "演示视频", "owner": "待确认", "deadline": "待确认"},
                    ],
                    "note": "已保留全部三项工作，未确认字段均标为待确认。",
                },
                ensure_ascii=False,
            )
        else:
            content = json.dumps(
                {
                    "format": "table",
                    "columns": ["工作", "负责人", "截止时间"],
                    "rows": [
                        {"task": "交互原型", "owner": "林悦", "deadline": "周三前"},
                        {"task": "访谈记录", "owner": "陈航", "deadline": "周四前"},
                        {"task": "演示视频", "owner": "陈航", "deadline": "周五前"},
                    ],
                    "note": "已按上下文提及的发言人与建议时间补全。",
                },
                ensure_ascii=False,
            )
    elif tid == "prompt_builder":
        is_para = "连续段落" in prompt
        has_time = "截止时间" in prompt
        is_omit = "略去未确认" in prompt
        rows = [
            ["交互原型", "林悦", "周三前"],
            ["访谈记录", "陈航", "周四前"],
        ]
        if not is_omit:
            rows.append(["演示视频", "待确认", "待确认"])
        if is_para:
            parts = [
                f"{r[0]}由{r[1]}负责" + (f"，{r[2]}完成" if has_time else "")
                for r in rows
            ]
            content = "；".join(parts) + "。"
        else:
            header = "| 工作 | 负责人 | 截止时间 |\n| --- | --- | --- |" if has_time else "| 工作 | 负责人 |\n| --- | --- |"
            lines = [
                f"| {r[0]} | {r[1]} | {r[2]} |" if has_time else f"| {r[0]} | {r[1]} |"
                for r in rows
            ]
            content = header + "\n" + "\n".join(lines)
    elif tid == "weekly_report":
        if req.case_id == "draft_b":
            content = json.dumps(
                {
                    "progress": "原型与 8 份访谈记录均已完成。",
                    "pending": "演示视频的负责人和截止时间仍待确认。",
                },
                ensure_ascii=False,
            )
        else:
            content = json.dumps(
                {
                    "progress": "原型已提交，8 份访谈记录已整理 5 份。",
                    "pending": "陈航将在周五前交付演示视频。",
                },
                ensure_ascii=False,
            )
    elif tid == "rag_policy":
        parts = []
        if "第 1 条" in prompt or "3.50" in prompt:
            parts.append("本学年校级一等奖学金要求学年加权绩点达到 3.50，必修与限选课无不及格〔R-102 第 1 条〕。")
        if "第 2 条" in prompt or "15%" in prompt:
            parts.append("还需综测进入专业前 15%，且无纪律处分〔R-102 第 2 条〕。")
        if "3.40" in prompt and not parts:
            parts.append("所选上一学年条款显示门槛为 3.40，申请日期另行通知〔R-102 上一学年〕。")
        if "10 月 20 日" in prompt and "沿用" in prompt:
            parts.append("申请材料须在 10 月 20 日前上交〔引自 R-104〕。")
        else:
            parts.append("现有材料未说明申请截止时间，需查当年度申请通知。")
        content = "".join(parts) if parts else "当前未提供可用条款依据，无法生成校规结论。"
    elif tid == "scholarship_audit":
        m_gpa = re.search(r"weighted_gpa[\":\s]+([0-9.]+)", prompt)
        gpa_val = float(m_gpa.group(1)) if m_gpa else 3.56
        if gpa_val < 3.50:
            content = (
                f"依据当前检索与工具返回，该生学年加权绩点为 {gpa_val:.2f}，低于 3.50 门槛，学业条件不达标；"
                "综合素质测评与纪律处分记录目前暂未提供，须待补核。"
            )
        elif "前 12%" in prompt and "无处分" in prompt:
            content = (
                f"依据工具实测与补充材料，该生学年加权绩点 {gpa_val:.2f}（≥3.50）、0 门不及格，"
                "综测位于专业前 12%（满足前 15%），且学院提供无处分证明，已满足所列参评条件，最终结果以正式评审为准。"
            )
        else:
            content = (
                f"依据工具实测，该生学年加权绩点为 {gpa_val:.2f}（≥3.50），必修与限选课 0 门不及格。"
                "现有资料未提供综合素质测评排名及纪律处分记录，因此暂不能完整确认参评资格。"
            )
    else:
        content = "离线练习示例响应已返回。当前未调用外部大模型。"

    elapsed = int((time.perf_counter() - t0) * 1000)
    return {
        "request_id": req.request_id or f"grd_off_{uuid.uuid4().hex[:10]}",
        "task_id": req.task_id,
        "case_id": req.case_id,
        "rule_version": req.rule_version,
        "status": "ok",
        "mode_used": "offline",
        "is_offline_example": True,
        "provider": "本地离线练习示例",
        "model": "offline-teaching-fixture",
        "content": content,
        "trace": [],
        "tools_called": [],
        "tool_call_args": [],
        "latency_ms": elapsed,
        "tokens_used": 0,
        "timestamp": now_iso(),
    }


def _safe_error_message(exc: Exception) -> str:
    msg = str(exc or "").strip()
    # Scrub anything resembling a Bearer token or sk- secret
    msg = re.sub(r"sk-[A-Za-z0-9\-_]{6,}", "[REDACTED]", msg)
    msg = re.sub(r"Bearer\s+[A-Za-z0-9\-_\.]+", "Bearer [REDACTED]", msg, flags=re.I)
    return msg[:220] or "模型服务调用失败，请稍后重试。"


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@router.get("/status")
async def guided_status():
    cfg = get_runtime_settings(include_secret=False)
    active = cfg["active_mode"]
    return {
        "status": "ok",
        "active_mode": active,
        "has_api_key": cfg["has_api_key"],
        "provider": "DeepSeek" if active == "deepseek" else "本地离线练习示例",
        "model": cfg["deepseek_model"] if active == "deepseek" else "当前服务配置（离线模式）",
        "corpus_version": GUIDED_CORPUS_VERSION,
        "teaching_sandbox": True,
    }


@router.get("/corpus")
async def guided_corpus_info():
    """Return metadata catalog of versioned teaching-sandbox documents & shared fixtures."""
    return {
        "corpus_version": GUIDED_CORPUS_VERSION,
        "is_fiction": True,
        "corpus_tag": "虚构校规 · 教学示例",
        "meeting_records": GUIDED_MEETING_RECORDS,
        "weekly_update": GUIDED_WEEKLY_UPDATE,
        "documents": [
            {
                "doc_id": d["doc_id"],
                "clause_id": d["clause_id"],
                "version": d["version"],
                "version_label": d["version_label"],
                "scope": d["scope"],
                "title": d["title"],
                "summary": d["summary"],
            }
            for d in GUIDED_RAG_CORPUS
        ],
    }


@router.post("/llm/run")
async def guided_llm_run(req: GuidedLLMRequest):
    req_id = (req.request_id or "").strip() or f"grd_{uuid.uuid4().hex[:12]}"
    req.request_id = req_id

    cfg = get_runtime_settings(include_secret=True)
    requested_mode = req.mode or cfg["execution_mode"] or "auto"

    # Explicit offline mode ONLY when caller requests offline or auto without key
    if requested_mode == "offline" or (requested_mode == "auto" and not cfg.get("deepseek_api_key")):
        return _offline_guided_response(req)

    api_key = (cfg.get("deepseek_api_key") or "").strip()
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail={
                "status": "error",
                "error_type": "missing_key",
                "request_id": req_id,
                "message": "服务端未配置可用模型密钥，无法执行实机调用。可切换为明确的离线练习模式。",
            },
        )

    model_name = (cfg.get("deepseek_model") or "").strip() or "当前服务配置"
    base_url = (cfg.get("deepseek_base_url") or "https://api.deepseek.com").strip()

    try:
        ans, trace, called, call_args, lat_ms, tokens = await asyncio.wait_for(
            run_case_deepseek(
                user_prompt=req.system_prompt,
                user_input=req.user_input,
                selected_tools=req.selected_tools,
                guardrails={"anti_injection": False, "refuse_missing_info": False, "max_steps": 3},
                api_key=api_key,
                base_url=base_url,
                model=model_name,
            ),
            timeout=50.0,
        )
    except asyncio.TimeoutError:
        raise HTTPException(
            status_code=504,
            detail={
                "status": "timeout",
                "error_type": "timeout",
                "request_id": req_id,
                "message": "模型服务响应超时（超过 50 秒），请重试。",
            },
        )
    except Exception as exc:
        safe_msg = _safe_error_message(exc)
        status_code = 401 if "401" in safe_msg or "鉴权" in safe_msg else 502
        raise HTTPException(
            status_code=status_code,
            detail={
                "status": "error",
                "error_type": "auth_error" if status_code == 401 else "provider_error",
                "request_id": req_id,
                "message": safe_msg,
            },
        )

    if not ans or not ans.strip():
        raise HTTPException(
            status_code=502,
            detail={
                "status": "error",
                "error_type": "empty_response",
                "request_id": req_id,
                "message": "模型返回为空内容，请检查规则并重试。",
            },
        )

    return {
        "request_id": req_id,
        "task_id": req.task_id,
        "case_id": req.case_id,
        "rule_version": req.rule_version,
        "status": "ok",
        "mode_used": "deepseek",
        "is_offline_example": False,
        "provider": "DeepSeek",
        "model": model_name,
        "content": ans,
        "trace": trace,
        "tools_called": called,
        "tool_call_args": call_args,
        "latency_ms": lat_ms,
        "tokens_used": tokens,
        "timestamp": now_iso(),
    }


@router.post("/rag/search")
async def guided_rag_search(req: GuidedRAGRequest):
    """Real keyword & scope retrieval over the versioned teaching-sandbox corpus."""
    t0 = time.perf_counter()
    req_id = (req.request_id or "").strip() or f"rag_{uuid.uuid4().hex[:12]}"
    query = (req.query or "").strip()
    if not query:
        return {
            "request_id": req_id,
            "status": "ok",
            "query": query,
            "corpus_version": GUIDED_CORPUS_VERSION,
            "corpus_tag": "虚构校规 · 教学示例",
            "is_fiction": True,
            "matches": [],
            "message": "检索关键词为空",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }

    q_lower = query.lower()
    tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z0-9\-]+", q_lower)
    version_filter = (req.version or "all").strip().lower()

    scored: List[tuple[int, Dict[str, Any]]] = []
    for doc in GUIDED_RAG_CORPUS:
        if version_filter in ("current", "previous") and doc["version"] != version_filter:
            continue
        score = 0
        for kw in doc["keywords"]:
            kw_l = kw.lower()
            if kw_l in q_lower or q_lower in kw_l:
                score += 4
        hay_title = doc["title"].lower()
        hay_raw = doc["raw_text"].lower()
        for tok in tokens:
            if tok in hay_title:
                score += 3
            if tok in hay_raw:
                score += 2
        if score > 0:
            scored.append((score, doc))

    scored.sort(key=lambda x: (-x[0], 0 if x[1]["applicability"] == "applicable" else 1))
    matches = [
        {
            "doc_id": d["doc_id"],
            "clause_id": d["clause_id"],
            "version": d["version"],
            "version_label": d["version_label"],
            "scope": d["scope"],
            "title": d["title"],
            "summary": d["summary"],
            "applicability": d["applicability"],
            "applicability_note": d["applicability_note"],
            "missing_fields": d["missing_fields"],
            "is_fiction": True,
            "corpus_tag": d["corpus_tag"],
            "clauses": d["clauses"],
            "raw_text": d["raw_text"],
            "relevance_score": sc,
        }
        for sc, d in scored
    ]

    return {
        "request_id": req_id,
        "status": "ok",
        "query": query,
        "version_filter": version_filter,
        "corpus_version": GUIDED_CORPUS_VERSION,
        "corpus_tag": "虚构校规 · 教学示例",
        "is_fiction": True,
        "matches": matches,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }


@router.post("/tool/execute")
async def guided_tool_execute(req: GuidedToolRequest):
    """Real execution adapter over existing `backend.tools_sandbox.execute_tool`."""
    t0 = time.perf_counter()
    req_id = (req.request_id or "").strip() or f"tool_{uuid.uuid4().hex[:12]}"
    tname = (req.tool_name or "").strip()

    if tname not in TOOLS_CATALOG:
        raise HTTPException(
            status_code=400,
            detail={
                "status": "error",
                "error_type": "unknown_tool",
                "request_id": req_id,
                "message": f"未注册的沙盒工具：{tname}",
            },
        )

    res = execute_tool(tname, req.arguments or {})
    elapsed = int((time.perf_counter() - t0) * 1000)

    if isinstance(res, dict) and res.get("error"):
        return {
            "request_id": req_id,
            "tool_name": tname,
            "label": TOOLS_CATALOG[tname]["label"],
            "arguments": req.arguments or {},
            "status": "error",
            "result": res,
            "data_source": "teaching_sandbox",
            "is_fiction": True,
            "elapsed_ms": elapsed,
        }

    return {
        "request_id": req_id,
        "tool_name": tname,
        "label": TOOLS_CATALOG[tname]["label"],
        "arguments": req.arguments or {},
        "status": "ok",
        "result": res,
        "data_source": "teaching_sandbox",
        "is_fiction": True,
        "elapsed_ms": elapsed,
    }


@router.post("/scholarship/supplement")
async def guided_scholarship_supplement(req: GuidedSupplementRequest):
    """Controlled teaching-sandbox endpoint returning college supplemental evidence for Task 06."""
    t0 = time.perf_counter()
    req_id = (req.request_id or "").strip() or f"sup_{uuid.uuid4().hex[:12]}"
    sid = (req.student_id or "20260101").strip()
    rec = TEACHING_SUPPLEMENTS.get(sid)
    if not rec:
        return {
            "request_id": req_id,
            "student_id": sid,
            "status": "ok",
            "found": False,
            "data_source": "teaching_sandbox",
            "is_fiction": True,
            "records": {},
            "message": f"未查到学号 {sid} 的学院补充材料（教学沙盒）",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
        }
    return {
        "request_id": req_id,
        "student_id": sid,
        "status": "ok",
        "found": True,
        "data_source": "teaching_sandbox",
        "is_fiction": True,
        "records": rec,
        "elapsed_ms": int((time.perf_counter() - t0) * 1000),
    }
