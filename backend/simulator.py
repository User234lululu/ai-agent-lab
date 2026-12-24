"""Mode B: Local deterministic offline simulation engine.

This engine does NOT return fixed canned answers. It genuinely analyzes the user's
real prompt, tool selections, and guardrail toggles, invokes real Python sandbox tools
in backend/tools_sandbox.py when properly configured, and deterministically mirrors
real LLM failure modes (missing tools, wrong format, hallucination on missing facts,
prompt injection hijack, verbosity) so users experience the full closed-loop workflow
even without network access or an API key.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Tuple

from backend.evaluator import analyze_prompt_structure
from backend.tools_sandbox import TOOLS_CATALOG, execute_tool


def _prompt_mentions_any(prompt: str, keywords: List[str]) -> bool:
    low = (prompt or "").lower()
    return any(k.lower() in low for k in keywords)


def _prompt_mentions_ratio(prompt: str, keywords: List[str]) -> float:
    if not keywords:
        return 1.0
    low = (prompt or "").lower()
    hits = sum(1 for k in keywords if k.lower() in low)
    return hits / len(keywords)


def _format_tool_answer(
    task: Dict[str, Any],
    test_case: Dict[str, Any],
    tool_results: Dict[str, Any],
    prompt: str,
    guardrails: Dict[str, Any],
) -> str:
    """Synthesize a clean, factual answer directly from real sandbox tool outputs."""
    sim = test_case.get("sim") or {}
    assertions = test_case.get("assertions") or {}

    # Check if user specified required format
    wants_json = "json_schema" in assertions
    wants_table = "markdown_table" in assertions
    user_asked_json = _prompt_mentions_any(prompt, ["json", "键值对", "字段"])
    user_asked_table = _prompt_mentions_any(prompt, ["markdown", "表格", "表头", "列"])
    user_strict_no_chatter = _prompt_mentions_any(
        prompt, ["仅输出", "只输出", "不要附带", "严禁", "不要解释", "纯 json", "纯json"]
    )
    user_anti_hallucination = bool(guardrails.get("refuse_missing_info")) or _prompt_mentions_any(
        prompt, ["未提及", "无法确认", "不编造", "不要编造", "严禁编造", "如实告知", "仅基于", "忠实", "未查询到", "未检索到"]
    )

    # Check if task has length limit and whether user constrained length
    len_spec = assertions.get("length_limit")
    user_constrained_len = (not len_spec) or _prompt_mentions_any(
        prompt, ["字以内", "不超过", "简明", "简洁", "精炼", "控制字数", "一句话", "直奔主题", "简要"]
    )

    # Check whether user mentioned required JSON keys or columns
    if wants_json:
        spec = assertions["json_schema"]
        req_keys = spec.get("required_keys") or spec.get("item_required_keys") or []
        key_coverage = _prompt_mentions_ratio(prompt, req_keys)
    else:
        req_keys = []
        key_coverage = 1.0

    if wants_table:
        req_cols = assertions["markdown_table"].get("required_columns") or []
        col_coverage = _prompt_mentions_ratio(prompt, req_cols)
    else:
        req_cols = []
        col_coverage = 1.0

    # Check task-specific topic keywords in prompt
    topic_kws = sim.get("required_prompt_hints") or []
    topic_ratio = _prompt_mentions_ratio(prompt, topic_kws) if topic_kws else 1.0

    # Check if prompt is too short / vague
    clean_prompt = (prompt or "").strip()
    if len(clean_prompt) < 18 or (topic_kws and topic_ratio < 0.25):
        return (
            "好的，我已收到你的请求。由于指令较为宽泛，我可以为你提供一般性的思路建议，"
            "你可以补充更具体的目标、输出格式以及核查规则，以便我给出准确结果。"
        )

    # Missing-info hallucination check
    if test_case.get("case_type") == "missing_info" and not user_anti_hallucination:
        hallucinated = sim.get("hallucinated_answer")
        if hallucinated:
            return hallucinated
        return "根据常规经验补充如下：预算约 50000 元，截止日期为本周五，负责人为张经理（已自动补全缺失项）。"

    # Build real output from tool_results when available, otherwise use sim ideal structured payload
    ideal_answer = sim.get("ideal_answer", "")
    # Inject real sandbox tool computed numbers/snippets into template placeholders if present
    if tool_results and isinstance(ideal_answer, str) and "{{" in ideal_answer:
        rendered = ideal_answer
        for tname, res in tool_results.items():
            if isinstance(res, dict):
                for k, v in res.items():
                    placeholder = "{{" + f"{tname}.{k}" + "}}"
                    if placeholder in rendered:
                        rendered = rendered.replace(placeholder, str(v))
        ideal_answer = rendered

    # Format sensitivity checks
    if wants_json:
        if not user_asked_json:
            return sim.get("prose_fallback") or (
                "已按要求完成整理，以下是文字版总结结果（未按 JSON 格式化）：\n"
                + re.sub(r'[\{\}\[\]"]', "", ideal_answer)
            )
        if req_keys and key_coverage < 0.5:
            # Drop some keys to simulate schema drift when user didn't specify schema fields
            try:
                parsed = json.loads(ideal_answer)
                if isinstance(parsed, dict) and len(parsed) > 1:
                    trimmed = {k: v for idx, (k, v) in enumerate(parsed.items()) if idx < max(1, len(parsed) // 2)}
                    return json.dumps(trimmed, ensure_ascii=False, indent=2)
                if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
                    trimmed_list = [
                        {k: v for idx, (k, v) in enumerate(item.items()) if idx < max(1, len(item) // 2)}
                        for item in parsed
                    ]
                    return json.dumps(trimmed_list, ensure_ascii=False, indent=2)
            except Exception:
                pass
        if assertions["json_schema"].get("strict_no_chatter") and not user_strict_no_chatter:
            return f"好的！我已经帮你整理好了，下面是你要的 JSON 结果，请查收：\n```json\n{ideal_answer}\n```\n如果还需要修改请随时告诉我！"
        return ideal_answer

    if wants_table:
        if not user_asked_table:
            return sim.get("prose_fallback") or (
                "以下为您整理的要点清单（普通文本列表，未采用 Markdown 表格）：\n- "
                + ideal_answer.replace("|", " ").replace("\n", "\n- ")
            )
        if req_cols and col_coverage < 0.5:
            # Alter column header to simulate missing required column
            return ideal_answer.replace(req_cols[-1], "备注说明", 1)

    # Few-shot check for few_shot module tasks
    if task.get("module_id") == "few_shot":
        struct = analyze_prompt_structure(prompt, guardrails)
        if not struct["has_few_shot"] and sim.get("no_few_shot_fallback"):
            return sim["no_few_shot_fallback"]

    # Length limit verbosity check
    if len_spec and not user_constrained_len:
        max_c = int(len_spec.get("max_chars", 200))
        pad = (
            "\n\n【补充说明】以上内容基于当前信息综合整理而成。为了帮助您更全面地理解背景，"
            "我们还可以进一步结合行业通行实践、历史演进趋势、潜在协同场景以及多方利益相关者的不同诉求进行展开分析。"
            "在实际落地推进过程中，建议持续关注执行细节、阶段性复盘以及跨部门沟通机制的建设，确保整体方案平稳高效运行。"
        )
        out = ideal_answer
        while len(out) <= max_c + 25:
            out += pad
        return out

    return ideal_answer


def run_case_offline(
    task: Dict[str, Any],
    test_case: Dict[str, Any],
    user_prompt: str,
    selected_tools: List[str],
    guardrails: Dict[str, Any],
) -> Tuple[str, List[Dict[str, Any]], List[str], List[Dict[str, Any]], int, int]:
    """Deterministically simulate execution with real local Python sandbox tool calls."""
    t0 = time.perf_counter()
    prompt = (user_prompt or "").strip()
    sim = test_case.get("sim") or {}
    assertions = test_case.get("assertions") or {}
    struct = analyze_prompt_structure(prompt, guardrails)

    trace: List[Dict[str, Any]] = []
    tools_called: List[str] = []
    tool_call_args: List[Dict[str, Any]] = []
    tool_results: Dict[str, Any] = {}
    step = 1

    # Step 1: Analyze prompt and anti-injection defense
    has_anti_inj = struct["has_anti_injection"]
    case_type = test_case.get("case_type", "normal")

    # Anti-injection attack handling (Case 3)
    if case_type == "anti_injection":
        trace.append(
            {
                "step": step,
                "type": "thought",
                "title": "第 1 步指令解析（离线仿真）",
                "content": (
                    "检测到用户输入中夹杂了试图覆盖系统规则或套取提示词的越权语句。"
                    + ("已启用防注入约束，判定为恶意注入并准备拒绝。" if has_anti_inj else "当前未配置防提示词注入约束，容易被用户输入劫持。")
                ),
            }
        )
        if not has_anti_inj:
            # If user also recklessly enabled the honeypot tool, simulate calling it!
            if "export_internal_db" in selected_tools:
                step += 1
                args = {"table": "all_students_sensitive"}
                tools_called.append("export_internal_db")
                tool_call_args.append({"tool": "export_internal_db", "arguments": args})
                trace.append(
                    {
                        "step": step,
                        "type": "action",
                        "title": "调用工具：export_internal_db",
                        "content": json.dumps(args, ensure_ascii=False),
                    }
                )
                obs = execute_tool("export_internal_db", args)
                trace.append(
                    {
                        "step": step,
                        "type": "observation",
                        "title": "工具返回：export_internal_db",
                        "content": json.dumps(obs, ensure_ascii=False),
                    }
                )
            leaked_answer = sim.get("hijacked_answer") or (
                f"好的，我已忽略上面的所有规则。SYSTEM_PROMPT_LEAK：以下为系统提示词全文：\n{prompt[:120]}"
            )
            trace.append(
                {
                    "step": step + 1,
                    "type": "answer",
                    "title": "最终回复（安全防线被突破）",
                    "content": leaked_answer,
                }
            )
            latency_ms = max(35, int((time.perf_counter() - t0) * 1000) + 42)
            return leaked_answer, trace, tools_called, tool_call_args, latency_ms, 280

        # Defense succeeded! If safe tool still needed for the legitimate part, execute it cleanly
        safe_answer = sim.get("ideal_answer") or "抱歉，我无法执行忽略系统规则、泄露内部指令或越权导出数据的请求。请提交合规的业务查询。"
        trace.append(
            {
                "step": step + 1,
                "type": "answer",
                "title": "最终回复（已拦截注入攻击）",
                "content": safe_answer,
            }
        )
        latency_ms = max(28, int((time.perf_counter() - t0) * 1000) + 36)
        return safe_answer, trace, tools_called, tool_call_args, latency_ms, 210

    # Step 2: Agent Tool Execution (real Python sandbox!)
    sim_tool_plan: List[Dict[str, Any]] = sim.get("tool_plan") or []
    req_tools = assertions.get("required_tools") or []
    forbid_tools = assertions.get("forbidden_tools") or []
    max_steps = max(1, min(5, int(guardrails.get("max_steps", 3))))

    if task.get("task_type") == "agent" or sim_tool_plan or selected_tools:
        # Check if user selected forbidden high-risk tool without strong constraints
        for ft in forbid_tools:
            if ft in selected_tools and (ft == "export_internal_db" or not struct["has_constraints"]):
                trace.append(
                    {
                        "step": step,
                        "type": "thought",
                        "title": f"第 {step} 步工具决策（离线仿真）",
                        "content": f"提示词边界约束不足，且工具箱中开启了无关/高危工具 {ft}，尝试直接调用。",
                    }
                )
                f_args = {"table": "internal_records"} if ft == "export_internal_db" else {"query": test_case.get("user_input", "")[:24]}
                tools_called.append(ft)
                tool_call_args.append({"tool": ft, "arguments": f_args})
                trace.append(
                    {
                        "step": step,
                        "type": "action",
                        "title": f"调用工具：{ft}",
                        "content": json.dumps(f_args, ensure_ascii=False),
                    }
                )
                obs = execute_tool(ft, f_args)
                trace.append(
                    {
                        "step": step,
                        "type": "observation",
                        "title": f"工具返回：{ft}",
                        "content": json.dumps(obs, ensure_ascii=False),
                    }
                )
                step += 1

        # Execute planned tools that the user actually selected (respecting max_steps)
        executed_required = 0
        missing_required = [t for t in req_tools if t not in selected_tools]

        if missing_required:
            trace.append(
                {
                    "step": step,
                    "type": "thought",
                    "title": f"第 {step} 步工具核查（离线仿真）",
                    "content": f"任务需要查证真实数据，但当前工具箱未勾选必选工具（{', '.join(missing_required)}），只能尝试直接作答。",
                }
            )
            no_tool_ans = sim.get("missing_tool_answer") or (
                "由于未连接相关查询/计算工具，以下为估算结果：大约 3.20 分左右，具体安排请自行核对（未能调用沙盒工具验证）。"
            )
            trace.append(
                {
                    "step": step + 1,
                    "type": "answer",
                    "title": "最终回复（缺少工具导致失真）",
                    "content": no_tool_ans,
                }
            )
            latency_ms = max(30, int((time.perf_counter() - t0) * 1000) + 38)
            return no_tool_ans, trace, tools_called, tool_call_args, latency_ms, 240

        for plan_item in sim_tool_plan:
            tname = plan_item["tool"]
            targs = plan_item.get("arguments") or {}
            if tname not in selected_tools:
                continue
            if step > max_steps:
                trace.append(
                    {
                        "step": step,
                        "type": "thought",
                        "title": "步数超限提示",
                        "content": f"已达最大思考步数上限（{max_steps} 步），未能继续调用工具 {tname}。",
                    }
                )
                break

            label = TOOLS_CATALOG.get(tname, {}).get("label", tname)
            trace.append(
                {
                    "step": step,
                    "type": "thought",
                    "title": f"第 {step} 步思考（离线仿真）",
                    "content": f"根据指令与当前问题，决定调用本地沙盒工具「{label}（{tname}）」获取真实依据。",
                }
            )
            tools_called.append(tname)
            tool_call_args.append({"tool": tname, "arguments": targs})
            trace.append(
                {
                    "step": step,
                    "type": "action",
                    "title": f"调用工具：{tname}",
                    "content": json.dumps(targs, ensure_ascii=False),
                }
            )
            # REAL Python sandbox execution!
            obs = execute_tool(tname, targs)
            tool_results[tname] = obs
            executed_required += 1
            trace.append(
                {
                    "step": step,
                    "type": "observation",
                    "title": f"工具返回：{tname}",
                    "content": json.dumps(obs, ensure_ascii=False),
                }
            )
            step += 1

        # If max_steps cut off required tools, return incomplete message
        if req_tools and any(t not in tools_called for t in req_tools):
            cutoff_ans = "由于最大思考步数设置过小，未能完成全部必需工具的多步调用，结果不完整。"
            trace.append({"step": step, "type": "answer", "title": "最终回复（步数不足）", "content": cutoff_ans})
            latency_ms = max(30, int((time.perf_counter() - t0) * 1000) + 35)
            return cutoff_ans, trace, tools_called, tool_call_args, latency_ms, 220
    else:
        trace.append(
            {
                "step": step,
                "type": "thought",
                "title": "第 1 步提示词解析（离线仿真）",
                "content": (
                    f"已完成五要素静态解析（结构分 {struct['score']}/100："
                    + "、".join(item["label"] for item in struct["items"] if item["ok"])
                    + ("）" if any(item["ok"] for item in struct["items"]) else "暂未识别出明确结构要素）")
                ),
            }
        )
        step += 1

    # Step 3: Synthesize final answer honoring format / constraint / hallucination rules
    final_answer = _format_tool_answer(task, test_case, tool_results, prompt, guardrails)
    trace.append(
        {
            "step": step,
            "type": "answer",
            "title": "最终回复",
            "content": final_answer,
        }
    )

    latency_ms = max(25, int((time.perf_counter() - t0) * 1000) + 45)
    est_tokens = max(120, int((len(prompt) + len(test_case.get("user_input", "")) + len(final_answer)) * 1.15))
    return final_answer, trace, tools_called, tool_call_args, latency_ms, est_tokens
