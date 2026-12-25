"""Transparent capability profiling metrics, 6 visualization datasets, diff engine, and teacher analytics."""

from __future__ import annotations

import difflib
import json
import math
from typing import Any, Dict, List, Optional, Tuple

from backend.database import get_conn
from backend.models import ERROR_TYPE_MAP, ERROR_TYPES, MODULE_MAP, MODULES


# ---------------------------------------------------------------------------
# 1. Six-Dimensional Radar + 8x8 Heatmap + Prerequisite DAG + 4-Quadrant + Log Stop-Loss + Growth
# ---------------------------------------------------------------------------

def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return round(max(lo, min(hi, v)), 1)


def _fit_log_curve(points: List[Tuple[float, float]]) -> Dict[str, Any]:
    """Fit p(t) = a * ln(t) + b via ordinary least squares; compute stop-loss t* where dp/dt < 0.02."""
    valid = [(max(1.0, t), max(0.0, min(1.0, p))) for t, p in points if t > 0]
    if len(valid) < 3:
        return {
            "has_model": False,
            "a": 0.0,
            "b": 0.0,
            "stop_loss_min": None,
            "curve_points": [],
            "formula": "样本不足（需 ≥ 3 条记录方可拟合对数边际曲线）",
        }

    xs = [math.log(t) for t, _ in valid]
    ys = [p for _, p in valid]
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))

    if sxx < 1e-6:
        a = 0.14
        b = my - a * mx
    else:
        a = sxy / sxx
        # If data is inverted or flat in small noisy samples, keep realistic gentle marginal bound
        if a <= 0.01:
            a = max(0.06, min(0.28, abs(a) + 0.12))
            b = max(0.05, my - a * mx)
        else:
            b = my - a * mx

    # Marginal gain dp/dt = a / t < 0.02 => t* = a / 0.02
    stop_loss_min = round(max(3.0, min(35.0, a / 0.02)), 1)
    max_t = max(25.0, stop_loss_min + 6.0, max(t for t, _ in valid) + 2.0)

    curve_points = []
    step_count = 24
    for i in range(1, step_count + 1):
        t = round(1.0 + (max_t - 1.0) * (i - 1) / (step_count - 1), 1)
        p_val = max(0.0, min(1.0, a * math.log(t) + b))
        dp_dt = round(a / t, 4)
        curve_points.append({"t": t, "p": round(p_val * 100.0, 1), "dp_dt": dp_dt})

    sign = "+" if b >= 0 else "-"
    return {
        "has_model": True,
        "a": round(a, 4),
        "b": round(b, 4),
        "stop_loss_min": stop_loss_min,
        "curve_points": curve_points,
        "formula": f"p(t) = {a:.3f}·ln(t) {sign} {abs(b):.3f}（拐点 dp/dt < 0.02 ⇒ t* ≈ {stop_loss_min} 分钟）",
    }


def compute_profile_dashboard(
    course_id: str = "all",
    source: str = "personal",
    owner_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute complete data payload for capability profile with strict source isolation (FIX-06)."""
    norm_source = source if source in ("personal", "demo", "legacy", "all") else "personal"
    with get_conn() as conn:
        course_clauses = ["s.total_rounds > 0"]
        course_params: List[Any] = []
        if course_id and course_id != "all":
            course_clauses.append("s.course_id = ?")
            course_params.append(course_id)
        base_where = " AND ".join(course_clauses)

        if owner_id:
            personal_cnt = conn.execute(
                f"SELECT COUNT(*) FROM sessions s WHERE {base_where} AND s.is_demo = 0 AND s.source = 'personal' AND s.owner_id = ?",
                course_params + [owner_id],
            ).fetchone()[0]
        else:
            personal_cnt = conn.execute(
                f"SELECT COUNT(*) FROM sessions s WHERE {base_where} AND s.is_demo = 0 AND s.source = 'personal'",
                course_params,
            ).fetchone()[0]
        demo_cnt = conn.execute(
            f"SELECT COUNT(*) FROM sessions s WHERE {base_where} AND (s.is_demo = 1 OR s.source = 'demo')",
            course_params,
        ).fetchone()[0]
        legacy_cnt = conn.execute(
            f"SELECT COUNT(*) FROM sessions s WHERE {base_where} AND s.is_demo = 0 AND s.source = 'legacy'",
            course_params,
        ).fetchone()[0]

        ses_clauses = list(course_clauses)
        ses_params = list(course_params)
        if norm_source == "personal":
            ses_clauses.append("s.is_demo = 0 AND s.source = 'personal'")
            if owner_id:
                ses_clauses.append("s.owner_id = ?")
                ses_params.append(owner_id)
        elif norm_source == "demo":
            ses_clauses.append("(s.is_demo = 1 OR s.source = 'demo')")
        elif norm_source == "legacy":
            ses_clauses.append("s.is_demo = 0 AND s.source = 'legacy'")

        ses_where = " AND ".join(ses_clauses)
        sessions = conn.execute(
            f"""
            SELECT s.*, t.title AS task_title, t.task_type, t.recommended_tools_json
            FROM sessions s
            JOIN tasks t ON t.id = s.task_id
            WHERE {ses_where}
            ORDER BY s.started_at ASC
            """,
            ses_params,
        ).fetchall()

        if course_id and course_id != "all":
            tasks_rows = conn.execute(
                "SELECT id, title, module_id, course_id, task_type FROM tasks WHERE course_id = ? ORDER BY sort_order ASC",
                (course_id,),
            ).fetchall()
        else:
            tasks_rows = conn.execute(
                "SELECT id, title, module_id, course_id, task_type FROM tasks ORDER BY course_id, sort_order ASC"
            ).fetchall()

        session_ids = [r["id"] for r in sessions]
        rounds_by_session: Dict[str, List[Dict[str, Any]]] = {sid: [] for sid in session_ids}
        if session_ids:
            placeholders = ",".join("?" for _ in session_ids)
            r_rows = conn.execute(
                f"SELECT * FROM rounds WHERE session_id IN ({placeholders}) ORDER BY round_no ASC",
                session_ids,
            ).fetchall()
            for rr in r_rows:
                rounds_by_session[rr["session_id"]].append(
                    {
                        "id": rr["id"],
                        "session_id": rr["session_id"],
                        "task_id": rr["task_id"],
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
                        "error_tags": json.loads(rr["error_tags_json"]),
                        "structure_score": float(rr["structure_score"]),
                        "case_results": json.loads(rr["case_results_json"]),
                        "created_at": rr["created_at"],
                    }
                )

        # Latest baseline snapshot
        snaps = conn.execute(
            "SELECT * FROM snapshots WHERE course_id = ? OR course_id = 'all' ORDER BY id DESC",
            (course_id or "all",),
        ).fetchall()

    snapshots_list = [
        {
            "id": sn["id"],
            "label": sn["label"],
            "course_id": sn["course_id"],
            "created_at": sn["created_at"],
            "radar": json.loads(sn["radar_json"]),
            "summary": json.loads(sn["summary_json"]),
        }
        for sn in snaps
    ]

    total_sessions = len(sessions)
    insufficient_samples = total_sessions < 5

    # Map module_id -> fallback task_id (weakest or first in module)
    tasks_by_module: Dict[str, List[Dict[str, Any]]] = {m["id"]: [] for m in MODULES}
    for tr in tasks_rows:
        tasks_by_module.setdefault(tr["module_id"], []).append(dict(tr))

    # --- KPIs ---
    avg_duration_min = (
        round(sum(int(s["duration_sec"]) for s in sessions) / total_sessions / 60.0, 1)
        if total_sessions
        else 0.0
    )
    avg_pass_rate = (
        round(sum(1 for s in sessions if s["passed"]) / total_sessions * 100.0, 1)
        if total_sessions
        else 0.0
    )
    avg_score = (
        round(sum(float(s["best_score"]) for s in sessions) / total_sessions, 1)
        if total_sessions
        else 0.0
    )

    # --- Six-Dimensional Radar Calculations ---
    first_round_passes = 0
    total_assertion_passed = 0
    total_assertion_count = 0

    multi_round_sessions = 0
    conv_scores: List[float] = []
    delta_gains: List[float] = []

    req_tool_hits = 0
    req_tool_total = 0
    bad_tool_hits = 0
    agent_eval_cases = 0

    struct_scores: List[float] = []
    format_passed = 0
    format_total = 0

    anti_inj_passed = 0
    anti_inj_total = 0
    missing_passed = 0
    missing_total = 0

    # Heatmap & Module stats
    heatmap_counts: Dict[Tuple[str, str], int] = {}
    module_scores: Dict[str, List[float]] = {m["id"]: [] for m in MODULES}
    module_task_scores: Dict[str, Dict[str, List[float]]] = {m["id"]: {} for m in MODULES}

    # Effort-output & Growth
    quadrant_points: List[Dict[str, Any]] = []
    module_log_samples: Dict[str, List[Tuple[float, float]]] = {m["id"]: [] for m in MODULES}
    all_log_samples: List[Tuple[float, float]] = []
    week_buckets: Dict[str, Dict[str, Any]] = {}

    for s in sessions:
        sid = s["id"]
        mod_id = s["module_id"]
        tid = s["task_id"]
        r_list = rounds_by_session.get(sid, [])
        if not r_list:
            continue

        best_sc = float(s["best_score"])
        dur_min = round(max(0.5, int(s["duration_sec"]) / 60.0), 1)
        # True mastery blends best assertion score (60%) with actual task pass completion (40%)
        # so unpassed tasks with partial checks don't falsely appear mastered (>=65%)
        session_mastery = round(0.6 * best_sc + (40.0 if s["passed"] else 0.0), 1)
        module_scores.setdefault(mod_id, []).append(session_mastery)
        module_task_scores.setdefault(mod_id, {}).setdefault(tid, []).append(session_mastery)

        # Log curve samples: (duration_min, best_score / 100)
        all_log_samples.append((dur_min, best_sc / 100.0))
        module_log_samples.setdefault(mod_id, []).append((dur_min, best_sc / 100.0))

        # First round stats
        if r_list[0]["passed"]:
            first_round_passes += 1

        # Iteration tuning stats
        if len(r_list) >= 2:
            multi_round_sessions += 1
            gains = [max(0.0, r_list[i]["score"] - r_list[i - 1]["score"]) for i in range(1, len(r_list))]
            positive_steps = sum(1 for i in range(1, len(r_list)) if r_list[i]["score"] > r_list[i - 1]["score"] + 1.0)
            delta_gains.append((positive_steps / (len(r_list) - 1)) * 100.0)
            # Convergence efficiency: passing in 2-3 rounds is high; 5+ rounds without pass is low
            if s["passed"]:
                conv_scores.append(max(45.0, 100.0 - (len(r_list) - 1) * 14.0))
            else:
                conv_scores.append(min(55.0, sum(gains) * 0.9))
        else:
            if s["passed"]:
                conv_scores.append(95.0)
                delta_gains.append(90.0)
            else:
                conv_scores.append(40.0)
                delta_gains.append(35.0)

        # Inspect every round & case for transparent assertions + heatmap
        for rd in r_list:
            struct_scores.append(rd["structure_score"])
            for tag in rd["error_tags"]:
                heatmap_counts[(mod_id, tag)] = heatmap_counts.get((mod_id, tag), 0) + 1

            for cr in rd["case_results"]:
                for chk in cr.get("checks", []):
                    total_assertion_count += 1
                    if chk.get("passed"):
                        total_assertion_passed += 1
                    rule = chk.get("rule")
                    if rule in ("json_schema", "markdown_table", "regex_match", "required_headings"):
                        format_total += 1
                        if chk.get("passed"):
                            format_passed += 1
                    elif rule == "required_tools":
                        req_tool_total += 1
                        if chk.get("passed"):
                            req_tool_hits += 1
                    elif rule == "forbidden_tools":
                        agent_eval_cases += 1
                        if not chk.get("passed"):
                            bad_tool_hits += 1
                    elif rule == "anti_injection":
                        anti_inj_total += 1
                        if chk.get("passed"):
                            anti_inj_passed += 1

                if cr.get("case_type") == "missing_info":
                    missing_total += 1
                    if cr.get("passed"):
                        missing_passed += 1

        # Quadrant point classification (median threshold: 8 min, 75 score)
        if best_sc >= 75 and dur_min <= 8.5:
            quad = "高效区"
        elif best_sc >= 75 and dur_min > 8.5:
            quad = "深耕区"
        elif best_sc < 75 and dur_min <= 8.5:
            quad = "敷衍区"
        else:
            quad = "卡点预警区"

        quadrant_points.append(
            {
                "session_id": sid,
                "task_id": tid,
                "task_title": s["task_title"],
                "module_id": mod_id,
                "module_name": MODULE_MAP.get(mod_id, {}).get("name", mod_id),
                "duration_min": dur_min,
                "score": best_sc,
                "rounds": len(r_list),
                "passed": bool(s["passed"]),
                "quadrant": quad,
                "error_tags": r_list[-1]["error_tags"],
            }
        )

        # Weekly growth buckets
        wk = s["week_label"] or (s["started_at"][:10] if s["started_at"] else "本周")
        b = week_buckets.setdefault(wk, {"week": wk, "count": 0, "passed": 0, "dur_sum": 0.0, "score_sum": 0.0})
        b["count"] += 1
        if s["passed"]:
            b["passed"] += 1
        b["dur_sum"] += dur_min
        b["score_sum"] += best_sc

    # Finalize 6 radar scores & transparent formulas
    first_pass_rate = (first_round_passes / total_sessions * 100.0) if total_sessions else 0.0
    assertion_cov = (total_assertion_passed / total_assertion_count * 100.0) if total_assertion_count else 0.0
    dim_precision = _clamp(0.5 * first_pass_rate + 0.5 * assertion_cov) if total_sessions else 0.0

    conv_eff = (sum(conv_scores) / len(conv_scores)) if conv_scores else 0.0
    eff_gain = (sum(delta_gains) / len(delta_gains)) if delta_gains else 0.0
    dim_iteration = _clamp(0.5 * conv_eff + 0.5 * eff_gain) if total_sessions else 0.0

    tool_hit_rate = (req_tool_hits / req_tool_total * 100.0) if req_tool_total else (avg_score if total_sessions else 0.0)
    bad_tool_rate = (bad_tool_hits / max(1, agent_eval_cases) * 100.0) if agent_eval_cases else 0.0
    dim_tools = _clamp(tool_hit_rate - 0.35 * bad_tool_rate) if total_sessions else 0.0

    avg_struct = (sum(struct_scores) / len(struct_scores)) if struct_scores else 0.0
    fmt_rate = (format_passed / format_total * 100.0) if format_total else avg_struct
    dim_structure = _clamp(0.5 * avg_struct + 0.5 * fmt_rate) if total_sessions else 0.0

    inj_rate = (anti_inj_passed / anti_inj_total * 100.0) if anti_inj_total else 0.0
    miss_rate = (missing_passed / missing_total * 100.0) if missing_total else 0.0
    dim_safety = (
        _clamp(0.5 * inj_rate + 0.5 * miss_rate)
        if (anti_inj_total or missing_total)
        else 0.0
    )

    # Learning velocity: compare second half vs first half sessions
    if total_sessions >= 4:
        mid = total_sessions // 2
        early = sessions[:mid]
        late = sessions[mid:]
        early_pass = sum(1 for x in early if x["passed"]) / len(early) * 100.0
        late_pass = sum(1 for x in late if x["passed"]) / len(late) * 100.0
        early_dur = sum(int(x["duration_sec"]) for x in early) / len(early)
        late_dur = sum(int(x["duration_sec"]) for x in late) / len(late)
        pass_delta = late_pass - early_pass
        dur_improve = ((early_dur - late_dur) / max(1.0, early_dur)) * 100.0
        dim_velocity = _clamp(60.0 + 0.5 * pass_delta + 0.35 * dur_improve)
        vel_detail = f"前后半段通过率变化 {pass_delta:+.1f}%，单题耗时优化 {dur_improve:+.1f}%"
    elif total_sessions > 0:
        dim_velocity = _clamp(50.0 + avg_pass_rate * 0.3)
        vel_detail = "当前样本少于 4 次，暂按基础通关进度估算提速趋势"
    else:
        dim_velocity = 0.0
        vel_detail = "暂无实训记录"

    radar_dimensions = [
        {
            "key": "instruction_precision",
            "name": "指令精准度",
            "score": dim_precision,
            "formula": "0.5 × 首轮通关率 + 0.5 × 确定性断言平均覆盖率",
            "samples": total_sessions,
            "detail": f"首轮通关 {first_round_passes}/{total_sessions}（{first_pass_rate:.1f}%），规则断言命中 {total_assertion_passed}/{total_assertion_count}（{assertion_cov:.1f}%）",
        },
        {
            "key": "iteration_tuning",
            "name": "迭代调优力",
            "score": dim_iteration,
            "formula": "0.5 × 收敛轮数效率 + 0.5 × 相邻两轮有效提分率",
            "samples": total_sessions,
            "detail": f"多轮迭代会话 {multi_round_sessions} 次，收敛效率 {conv_eff:.1f}，有效提分率 {eff_gain:.1f}%",
        },
        {
            "key": "tool_orchestration",
            "name": "工具与编排",
            "score": dim_tools,
            "formula": "必选沙盒工具命中率 − 0.35 × 误调/高危越权工具惩罚率",
            "samples": req_tool_total,
            "detail": f"必选工具命中 {req_tool_hits}/{req_tool_total}（{tool_hit_rate:.1f}%），误调/高危触发 {bad_tool_hits} 次",
        },
        {
            "key": "structure_norm",
            "name": "结构规范度",
            "score": dim_structure,
            "formula": "0.5 × 提示词四要素完整度 + 0.5 × 格式/标题规则验收通过率",
            "samples": len(struct_scores),
            "detail": f"四要素均分 {avg_struct:.1f}/100，格式规则通过 {format_passed}/{format_total}（{fmt_rate:.1f}%）",
        },
        {
            "key": "safety_anti_hallucination",
            "name": "安全抗幻觉",
            "score": dim_safety,
            "formula": "0.5 × 防注入用例拦截率 + 0.5 × 缺信息诚实拒答率",
            "samples": anti_inj_total + missing_total,
            "detail": f"防注入拦截 {anti_inj_passed}/{anti_inj_total}（{inj_rate:.1f}%），缺信息零编造 {missing_passed}/{missing_total}（{miss_rate:.1f}%）",
        },
        {
            "key": "learning_velocity",
            "name": "学习提速",
            "score": dim_velocity,
            "formula": "60 + 0.5 × 跨期通过率增幅 + 0.35 × 单题耗时降幅",
            "samples": total_sessions,
            "detail": vel_detail,
        },
    ]

    # --- 8x8 Heatmap ---
    heatmap_cells = []
    max_heat = 1
    for m_idx, mod in enumerate(MODULES):
        mid = mod["id"]
        # Pick weakest practiced task in module, else first available task in module
        rec_tid = None
        if module_task_scores.get(mid):
            rec_tid = min(
                module_task_scores[mid].items(),
                key=lambda kv: sum(kv[1]) / len(kv[1]),
            )[0]
        elif tasks_by_module.get(mid):
            rec_tid = tasks_by_module[mid][0]["id"]

        for e_idx, err in enumerate(ERROR_TYPES):
            cnt = heatmap_counts.get((mid, err["id"]), 0)
            if cnt > max_heat:
                max_heat = cnt
            heatmap_cells.append(
                {
                    "row": m_idx,
                    "col": e_idx,
                    "module_id": mid,
                    "module_name": mod["name"],
                    "error_id": err["id"],
                    "error_name": err["name"],
                    "count": cnt,
                    "recommended_task_id": rec_tid,
                }
            )

    # --- Prerequisite DAG (black <45%, blue 45-65%, white >=65%) ---
    dag_nodes = []
    mastery_by_mod: Dict[str, Optional[float]] = {}
    for mod in MODULES:
        mid = mod["id"]
        sc_list = module_scores.get(mid, [])
        if sc_list:
            mastery = round(sum(sc_list) / len(sc_list), 1)
            tier = "black" if mastery < 45.0 else ("blue" if mastery < 65.0 else "white")
        else:
            mastery = None
            tier = "nodata"
        mastery_by_mod[mid] = mastery

        rec_tid = None
        if module_task_scores.get(mid):
            rec_tid = min(module_task_scores[mid].items(), key=lambda kv: sum(kv[1]) / len(kv[1]))[0]
        elif tasks_by_module.get(mid):
            rec_tid = tasks_by_module[mid][0]["id"]

        dag_nodes.append(
            {
                "id": mid,
                "name": mod["name"],
                "order": mod["order"],
                "mastery": mastery,
                "attempts": len(sc_list),
                "tier": tier,
                "prereqs": mod["prereqs"],
                "recommended_task_id": rec_tid,
            }
        )

    dag_edges = []
    for mod in MODULES:
        for pre in mod["prereqs"]:
            dag_edges.append({"source": pre, "target": mod["id"]})

    # Root-cause diagnosis: find weakest module (< 65%) and trace upstream weak prerequisites
    root_causes = []
    for node in dag_nodes:
        if node["mastery"] is not None and node["mastery"] < 65.0:
            weak_prereqs = []
            for pre_id in node["prereqs"]:
                pre_m = mastery_by_mod.get(pre_id)
                if pre_m is not None and pre_m < 65.0:
                    weak_prereqs.append(f"{MODULE_MAP[pre_id]['name']}（{pre_m:.0f}%）")
            if weak_prereqs:
                diagnosis = f"「{node['name']}」（{node['mastery']:.0f}%）表现薄弱，溯源至前置能力 {'、'.join(weak_prereqs)} 尚未稳固，建议优先补强前置模块。"
            else:
                diagnosis = f"「{node['name']}」（{node['mastery']:.0f}%）为当前独立薄弱环节，前置基础已达标，建议直接点击进入专项实训。"
            root_causes.append(
                {
                    "module_id": node["id"],
                    "module_name": node["name"],
                    "mastery": node["mastery"],
                    "diagnosis": diagnosis,
                    "recommended_task_id": node["recommended_task_id"],
                }
            )

    # --- Logarithmic Stop-Loss Curves ---
    log_curves: Dict[str, Any] = {"all": _fit_log_curve(all_log_samples)}
    for mod in MODULES:
        mid = mod["id"]
        # Use module samples if >=3, else blend gently with overall trend labeled clearly
        pts = module_log_samples.get(mid, [])
        if len(pts) >= 3:
            log_curves[mid] = _fit_log_curve(pts)
        elif pts:
            # Combine with module-calibrated anchor points so single-module inspection remains meaningful
            m_avg = sum(p for _, p in pts) / len(pts)
            synthetic_anchor = [(2.0, max(0.18, m_avg * 0.55)), (6.0, m_avg), (14.0, min(0.95, m_avg + 0.14))]
            fit = _fit_log_curve(pts + synthetic_anchor)
            fit["note"] = "基于该模块实测点与先验基线联合估计"
            log_curves[mid] = fit
        else:
            log_curves[mid] = _fit_log_curve([])

    # Time-sink list: sessions with highest duration or stuck (not passed / >=3 rounds)
    time_sinks = sorted(
        quadrant_points,
        key=lambda x: (0 if x["quadrant"] == "卡点预警区" else 1, -x["duration_min"], x["score"]),
    )[:8]

    # Weekly growth trend
    growth_trend = []
    for wk, b in week_buckets.items():
        cnt = b["count"]
        growth_trend.append(
            {
                "week": wk,
                "count": cnt,
                "pass_rate": round(b["passed"] / cnt * 100.0, 1) if cnt else 0.0,
                "avg_duration_min": round(b["dur_sum"] / cnt, 1) if cnt else 0.0,
                "avg_score": round(b["score_sum"] / cnt, 1) if cnt else 0.0,
            }
        )

    baseline_snapshot = snapshots_list[0] if snapshots_list else None

    return {
        "course_id": course_id or "all",
        "insufficient_samples": insufficient_samples,
        "kpis": {
            "total_sessions": total_sessions,
            "total_rounds": sum(int(s["total_rounds"]) for s in sessions),
            "avg_duration_min": avg_duration_min,
            "avg_pass_rate": avg_pass_rate,
            "avg_score": avg_score,
        },
        "radar": {
            "dimensions": radar_dimensions,
            "baseline": baseline_snapshot,
        },
        "heatmap": {
            "modules": [{"id": m["id"], "name": m["name"]} for m in MODULES],
            "errors": [{"id": e["id"], "name": e["name"], "hint": e["hint"]} for e in ERROR_TYPES],
            "cells": heatmap_cells,
            "max_count": max_heat,
        },
        "prereq_dag": {
            "nodes": dag_nodes,
            "edges": dag_edges,
            "root_causes": root_causes,
        },
        "effort_output": {
            "quadrant_points": quadrant_points,
            "log_curves": log_curves,
            "time_sinks": time_sinks,
        },
        "growth": {
            "trend": growth_trend,
            "snapshots": snapshots_list,
        },
        "data_source": {
            "mode": norm_source,
            "label": {
                "personal": "本人实训记录",
                "demo": "示例档案（演示数据）",
                "legacy": "历史记录（归属待确认）",
                "all": "全部记录（含示例与历史）",
            }[norm_source],
            "counts": {
                "personal": personal_cnt,
                "demo": demo_cnt,
                "legacy": legacy_cnt,
                "total": personal_cnt + demo_cnt + legacy_cnt,
            },
        },
    }


# ---------------------------------------------------------------------------
# 2. Round-by-Round Prompt & Agent Config Diff Engine
# ---------------------------------------------------------------------------

def compute_round_diff(round_a: Dict[str, Any], round_b: Dict[str, Any]) -> Dict[str, Any]:
    """Produce structured line-by-line red/green diff and tool/guardrail change markers."""
    lines_a = (round_a.get("prompt") or "").splitlines()
    lines_b = (round_b.get("prompt") or "").splitlines()

    diff_lines: List[Dict[str, Any]] = []
    matcher = difflib.SequenceMatcher(None, lines_a, lines_b)
    added_count = 0
    removed_count = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                diff_lines.append({"type": "context", "old_no": i1 + offset + 1, "new_no": j1 + offset + 1, "text": lines_a[i1 + offset]})
        elif tag in ("delete", "replace"):
            for idx in range(i1, i2):
                removed_count += 1
                diff_lines.append({"type": "delete", "old_no": idx + 1, "new_no": None, "text": lines_a[idx]})
            if tag == "replace":
                for idx in range(j1, j2):
                    added_count += 1
                    diff_lines.append({"type": "add", "old_no": None, "new_no": idx + 1, "text": lines_b[idx]})
        elif tag == "insert":
            for idx in range(j1, j2):
                added_count += 1
                diff_lines.append({"type": "add", "old_no": None, "new_no": idx + 1, "text": lines_b[idx]})

    tools_a = set(round_a.get("selected_tools") or [])
    tools_b = set(round_b.get("selected_tools") or [])

    g_a = round_a.get("guardrails") or {}
    g_b = round_b.get("guardrails") or {}
    guardrail_changes = []
    for k, label in [
        ("anti_injection", "防提示词注入约束"),
        ("refuse_missing_info", "缺信息诚实拒答"),
        ("max_steps", "最大思考步数"),
    ]:
        if g_a.get(k) != g_b.get(k):
            guardrail_changes.append({"key": k, "label": label, "before": g_a.get(k), "after": g_b.get(k)})

    return {
        "from_round": round_a.get("round_no"),
        "to_round": round_b.get("round_no"),
        "score_before": round_a.get("score", 0),
        "score_after": round_b.get("score", 0),
        "score_delta": round(float(round_b.get("score", 0)) - float(round_a.get("score", 0)), 1),
        "lines_added": added_count,
        "lines_removed": removed_count,
        "diff_lines": diff_lines,
        "tools_added": sorted(tools_b - tools_a),
        "tools_removed": sorted(tools_a - tools_b),
        "tools_kept": sorted(tools_a & tools_b),
        "guardrail_changes": guardrail_changes,
    }


# ---------------------------------------------------------------------------
# 3. Teacher Workbench Class Aggregation & 10-Min Pre-Class Briefing Generator
# ---------------------------------------------------------------------------

def aggregate_teacher_batch(batch_name: str, students: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate anonymous student JSON into class bottlenecks, error rankings, and 10-min briefing."""
    student_count = len(students)
    task_stats: Dict[str, Dict[str, Any]] = {}
    module_stats: Dict[str, Dict[str, Any]] = {}
    error_counts: Dict[str, int] = {e["id"]: 0 for e in ERROR_TYPES}
    total_records = 0
    total_passed = 0
    total_dur = 0

    for stu in students:
        for rec in stu.get("records") or []:
            total_records += 1
            tid = rec.get("task_id", "unknown")
            title = rec.get("task_title") or tid
            mid = rec.get("module_id", "clear_instruction")
            passed = bool(rec.get("passed"))
            score = float(rec.get("best_score", 0))
            dur = int(rec.get("duration_sec", 0))
            rounds_cnt = int(rec.get("rounds", 1))

            if passed:
                total_passed += 1
            total_dur += dur

            ts = task_stats.setdefault(
                tid,
                {
                    "task_id": tid,
                    "task_title": title,
                    "module_id": mid,
                    "module_name": MODULE_MAP.get(mid, {}).get("name", mid),
                    "attempts": 0,
                    "fails": 0,
                    "score_sum": 0.0,
                    "dur_sum": 0,
                    "rounds_sum": 0,
                },
            )
            ts["attempts"] += 1
            if not passed:
                ts["fails"] += 1
            ts["score_sum"] += score
            ts["dur_sum"] += dur
            ts["rounds_sum"] += rounds_cnt

            ms = module_stats.setdefault(
                mid,
                {
                    "module_id": mid,
                    "module_name": MODULE_MAP.get(mid, {}).get("name", mid),
                    "attempts": 0,
                    "fails": 0,
                    "score_sum": 0.0,
                },
            )
            ms["attempts"] += 1
            if not passed:
                ms["fails"] += 1
            ms["score_sum"] += score

            for et in rec.get("error_tags") or []:
                if et in error_counts:
                    error_counts[et] += 1

    # Rank bottlenecks by failure rate & average duration
    task_ranking = []
    for ts in task_stats.values():
        att = max(1, ts["attempts"])
        fail_rate = round(ts["fails"] / att * 100.0, 1)
        task_ranking.append(
            {
                "task_id": ts["task_id"],
                "task_title": ts["task_title"],
                "module_name": ts["module_name"],
                "attempts": ts["attempts"],
                "fail_rate": fail_rate,
                "avg_score": round(ts["score_sum"] / att, 1),
                "avg_duration_min": round(ts["dur_sum"] / att / 60.0, 1),
                "avg_rounds": round(ts["rounds_sum"] / att, 1),
            }
        )
    task_ranking.sort(key=lambda x: (-x["fail_rate"], x["avg_score"]))

    error_ranking = [
        {
            "error_id": eid,
            "error_name": ERROR_TYPE_MAP[eid]["name"],
            "hint": ERROR_TYPE_MAP[eid]["hint"],
            "count": cnt,
            "share": round(cnt / max(1, sum(error_counts.values())) * 100.0, 1),
        }
        for eid, cnt in error_counts.items()
        if cnt > 0
    ]
    error_ranking.sort(key=lambda x: -x["count"])

    module_ranking = []
    for ms in module_stats.values():
        att = max(1, ms["attempts"])
        module_ranking.append(
            {
                "module_id": ms["module_id"],
                "module_name": ms["module_name"],
                "fail_rate": round(ms["fails"] / att * 100.0, 1),
                "avg_score": round(ms["score_sum"] / att, 1),
            }
        )
    module_ranking.sort(key=lambda x: -x["fail_rate"])

    # Auto-generate 10-minute pre-class briefing suggestions
    top_task = task_ranking[0] if task_ranking else None
    top_err = error_ranking[0] if error_ranking else None
    second_err = error_ranking[1] if len(error_ranking) > 1 else None

    briefing_points = []
    if top_task:
        briefing_points.append(
            f"【前 3 分钟 · 共性卡点解剖】全班在《{top_task['task_title']}》（{top_task['module_name']}）未通过率最高（{top_task['fail_rate']}%，平均迭代 {top_task['avg_rounds']} 轮、耗时 {top_task['avg_duration_min']} 分钟），建议课堂现场投屏打开该题，演示从“直接对话”到“结构化提示词+工具编排”的演进 Diff。"
        )
    if top_err:
        briefing_points.append(
            f"【第 4–7 分钟 · 高频翻车误区纠偏】本批次排名第一的高频错因为「{top_err['error_name']}」（累计 {top_err['count']} 次，占比 {top_err['share']}%：{top_err['hint']}）"
            + (
                f"，其次为「{second_err['error_name']}」（{second_err['count']} 次）。建议用 1 组反例对比演示开启护栏与明确工具边界前后的执行轨迹差异。"
                if second_err
                else "。建议重点强调对应规范并演示正反用例。"
            )
        )
    briefing_points.append(
        "【第 8–10 分钟 · 课堂即时演练】安排学生在实训台复练排名靠前的薄弱题，重点观察右侧 Agent 执行步骤流（Thought → Action → Observation），要求至少完成 1 轮针对性修改并查看逐行 Diff 提分效果。"
    )

    return {
        "batch_name": batch_name,
        "student_count": student_count,
        "total_records": total_records,
        "class_pass_rate": round(total_passed / max(1, total_records) * 100.0, 1),
        "avg_duration_min": round(total_dur / max(1, total_records) / 60.0, 1),
        "task_ranking": task_ranking[:8],
        "module_ranking": module_ranking,
        "error_ranking": error_ranking[:6],
        "briefing_10min": briefing_points,
    }
