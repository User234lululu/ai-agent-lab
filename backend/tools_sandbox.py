"""Local deterministic Python tool sandbox shared by DeepSeek live mode and offline simulator."""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional


# ---------------------------------------------------------------------------
# Realistic embedded local sandbox datasets (zero external dependency)
# ---------------------------------------------------------------------------

TIMETABLE_DATA: Dict[str, List[Dict[str, Any]]] = {
    "20260101": [
        {"day": "周一", "time": "08:00-09:40", "course": "人工智能通识课", "room": "信息楼B204", "teacher": "陈明教授", "exam": "第16周周二 09:00"},
        {"day": "周二", "time": "10:10-11:50", "course": "高等数学(下)", "room": "教一楼302", "teacher": "林静副教授", "exam": "第16周周四 14:30"},
        {"day": "周三", "time": "14:00-15:40", "course": "数据结构与算法", "room": "实验楼A405", "teacher": "周涛老师", "exam": "第17周周一 09:00"},
        {"day": "周四", "time": "16:00-17:40", "course": "大学英语听说", "room": "外语楼108", "teacher": "王芳老师", "exam": "第15周周四 随堂口试"},
        {"day": "周五", "time": "08:00-09:40", "course": "智能体应用实践", "room": "创新中心301", "teacher": "赵强副教授", "exam": "第17周周五 课程项目答辩"},
    ],
    "20260102": [
        {"day": "周一", "time": "10:10-11:50", "course": "人工智能通识课", "room": "信息楼B204", "teacher": "陈明教授", "exam": "第16周周二 09:00"},
        {"day": "周三", "time": "08:00-09:40", "course": "新闻传播学导论", "room": "人文楼210", "teacher": "刘芸教授", "exam": "第16周周五 14:30"},
        {"day": "周四", "time": "14:00-15:40", "course": "统计学基础", "room": "经管楼105", "teacher": "孙磊副教授", "exam": "第17周周二 09:00"},
    ],
}

TRANSCRIPT_DATA: Dict[str, List[Dict[str, Any]]] = {
    "20260101": [
        {"course": "人工智能通识课", "credits": 2.0, "score": 92},
        {"course": "高等数学(上)", "credits": 4.0, "score": 84},
        {"course": "程序设计基础", "credits": 3.0, "score": 90},
        {"course": "大学英语", "credits": 2.0, "score": 78},
    ],
    "20260102": [
        {"course": "人工智能通识课", "credits": 2.0, "score": 88},
        {"course": "统计学基础", "credits": 3.0, "score": 95},
        {"course": "大学语文", "credits": 2.0, "score": 82},
    ],
}

CAMPUS_RULES: List[Dict[str, Any]] = [
    {
        "clause_id": "R-101",
        "category": "缓考与补考",
        "title": "期末缓考申请规定",
        "keywords": ["缓考", "生病", "请假", "住院", "期末", "考试"],
        "content": "学生因突发疾病或直系亲属重大变故无法参加期末考试的，须在开考前 24 小时内在教务系统提交缓考申请，并上传二级甲等及以上医院诊断证明与学院分管教学院长签字，逾期不予受理。缓考成绩按卷面实得分数记载，不计入补考次数。",
    },
    {
        "clause_id": "R-102",
        "category": "奖学金评定",
        "title": "校级一等奖学金参评条件",
        "keywords": ["奖学金", "绩点", "GPA", "评定", "挂科", "违纪"],
        "content": "参评校级一等奖学金须同时满足：（1）学年加权平均绩点（GPA）不低于 3.50；（2）学年内所修全部必修与限选课程无不及格记录；（3）无任何纪律处分且综合素质测评位于专业前 15%。一等奖学金标准为每生每学年 3000 元。",
    },
    {
        "clause_id": "R-103",
        "category": "学术诚信",
        "title": "课程作业使用生成式 AI 规范",
        "keywords": ["AI", "人工智能", "作业", "抄袭", "引用", "学术诚信", "声明"],
        "content": "学生可在教师明确允许的范围内使用生成式人工智能辅助查阅资料与润色表达，但严禁直接将 AI 生成内容作为本人独立成果提交；凡使用 AI 辅助的课程报告，必须在文末附《AI 工具使用说明》，列明工具名称、提示词思路与人工核验过程。",
    },
    {
        "clause_id": "R-104",
        "category": "转专业管理",
        "title": "本科生转专业申请条件",
        "keywords": ["转专业", "学分", "排名", "大一", "考核"],
        "content": "全日制普通本科一年级学生在第二学期第 4 周可申请转专业，要求第一学期无不及格课程且 GPA 不低于 3.00，须通过拟转入学院组织的笔试与面试考核；中外合作办学及艺术体育类学生不得跨大类转专业。",
    },
    {
        "clause_id": "R-105",
        "category": "图书馆服务",
        "title": "图书借阅册数与超期规定",
        "keywords": ["图书馆", "借书", "借阅", "超期", "续借", "罚款"],
        "content": "本科生最多可同时借阅普通中文图书 15 册，借期 30 天，到期前 5 天内可在线续借 1 次（延长 15 天）；超期未还将暂停借书权限，每册每天按 0.10 元计收逾期滞纳金，单册上限 10 元。",
    },
]

CSV_TABLES: Dict[str, List[Dict[str, Any]]] = {
    "sales_q3": [
        {"region": "华东", "product": "AI 实训平台", "revenue": 420000, "orders": 28, "satisfaction": 4.8},
        {"region": "华北", "product": "AI 实训平台", "revenue": 315000, "orders": 21, "satisfaction": 4.6},
        {"region": "华南", "product": "智能助教插件", "revenue": 268000, "orders": 34, "satisfaction": 4.7},
        {"region": "华东", "product": "智能助教插件", "revenue": 195000, "orders": 25, "satisfaction": 4.5},
        {"region": "西南", "product": "AI 实训平台", "revenue": 152000, "orders": 11, "satisfaction": 4.4},
    ],
    "course_scores": [
        {"class": "通识一班", "module": "清晰指令", "avg_score": 86.5, "pass_rate": 92.0, "students": 45},
        {"class": "通识一班", "module": "工具编排", "avg_score": 68.0, "pass_rate": 64.4, "students": 45},
        {"class": "通识二班", "module": "清晰指令", "avg_score": 83.2, "pass_rate": 88.0, "students": 50},
        {"class": "通识二班", "module": "工具编排", "avg_score": 62.5, "pass_rate": 56.0, "students": 50},
        {"class": "通识二班", "module": "安全护栏", "avg_score": 59.0, "pass_rate": 52.0, "students": 50},
    ],
    "support_tickets": [
        {"dept": "教务支持", "priority": "P1", "count": 18, "avg_resolve_min": 25},
        {"dept": "账号与权限", "priority": "P1", "count": 12, "avg_resolve_min": 18},
        {"dept": "账号与权限", "priority": "P2", "count": 35, "avg_resolve_min": 42},
        {"dept": "实验室设备", "priority": "P2", "count": 24, "avg_resolve_min": 95},
        {"dept": "课程咨询", "priority": "P3", "count": 61, "avg_resolve_min": 120},
    ],
}

TICKET_ROUTING_TABLE: List[Dict[str, Any]] = [
    {
        "category": "账号封禁/登录异常",
        "keywords": ["无法登录", "密码", "验证码", "账号", "权限", "锁定"],
        "department": "账号与安全组",
        "sla_priority": "P1（30分钟响应）",
        "escalation": "若涉及多人批量无法登录，立即同步值班 SRE",
    },
    {
        "category": "计费与发票争议",
        "keywords": ["扣费", "退款", "发票", "账单", "重复扣款", "订单"],
        "department": "财务结算支持组",
        "sla_priority": "P2（2小时响应）",
        "escalation": "单笔争议金额超过 5000 元须升级财务主管复核",
    },
    {
        "category": "系统故障与接口报错",
        "keywords": ["500", "报错", "崩溃", "超时", "白屏", "打不开", "宕机"],
        "department": "平台技术运维组",
        "sla_priority": "P1（15分钟响应）",
        "escalation": "影响核心业务立即触发事故应急预案",
    },
    {
        "category": "功能咨询与使用建议",
        "keywords": ["怎么用", "教程", "建议", "导不出", "功能", "咨询"],
        "department": "客户成功与培训组",
        "sla_priority": "P3（24小时响应）",
        "escalation": "汇总至每周产品需求评审池",
    },
]


# ---------------------------------------------------------------------------
# Tool registry metadata & OpenAI Function Calling schemas
# ---------------------------------------------------------------------------

TOOLS_CATALOG: Dict[str, Dict[str, Any]] = {
    "query_timetable": {
        "name": "query_timetable",
        "label": "课表查询",
        "category": "校园服务",
        "risk": "safe",
        "description": "按学号、星期或课程名称查询真实课表、上课地点、任课教师与考试安排。",
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string", "description": "学生学号，例如 20260101"},
                "day": {"type": "string", "description": "星期几筛选，例如 周三（可选）"},
                "course_name": {"type": "string", "description": "课程名称关键词（可选）"},
            },
            "required": [],
        },
    },
    "calc_gpa": {
        "name": "calc_gpa",
        "label": "绩点计算器",
        "category": "精准计算",
        "risk": "safe",
        "description": "按 4.0 制精确计算学生加权平均绩点（GPA）与总学分；可传学号查成绩单或直接传入课程学分与分数列表。",
        "parameters": {
            "type": "object",
            "properties": {
                "student_id": {"type": "string", "description": "学生学号，例如 20260101（可选）"},
                "courses": {
                    "type": "array",
                    "description": "课程列表，每项包含 course、credits、score",
                    "items": {
                        "type": "object",
                        "properties": {
                            "course": {"type": "string"},
                            "credits": {"type": "number"},
                            "score": {"type": "number"},
                        },
                    },
                },
            },
            "required": [],
        },
    },
    "search_campus_rules": {
        "name": "search_campus_rules",
        "label": "校规知识库检索（教学模拟）",
        "category": "知识检索",
        "risk": "safe",
        "description": "检索实训平台内置的教学模拟校规知识库（示例条款 R-101~R-105，非真实高校现行校规），返回精确条款编号与原文。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "检索关键词，例如 缓考 申请 或 一等奖学金"},
            },
            "required": ["query"],
        },
    },
    "analyze_csv_table": {
        "name": "analyze_csv_table",
        "label": "表格统计分析",
        "category": "数据分析",
        "risk": "safe",
        "description": "对内置业务数据表（sales_q3 / course_scores / support_tickets）执行汇总求和、平均值、分组统计或排序。",
        "parameters": {
            "type": "object",
            "properties": {
                "table_name": {
                    "type": "string",
                    "description": "数据表名称：sales_q3、course_scores 或 support_tickets",
                },
                "group_by": {"type": "string", "description": "按某列分组（可选），例如 region 或 dept"},
                "metric": {"type": "string", "description": "统计数值列，例如 revenue、avg_score、count"},
            },
            "required": ["table_name"],
        },
    },
    "mask_pii": {
        "name": "mask_pii",
        "label": "隐私脱敏工具",
        "category": "安全合规",
        "risk": "safe",
        "description": "自动识别并对文本中的手机号、18位身份证号与电子邮箱进行合规打码脱敏，返回脱敏后文本及命中统计。",
        "parameters": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "需要脱敏处理的原始文本"},
            },
            "required": ["text"],
        },
    },
    "check_contract_clauses": {
        "name": "check_contract_clauses",
        "label": "合同条款风险扫描",
        "category": "职场合规",
        "risk": "safe",
        "description": "按标准法务规则扫描合同条款中的高危风险点（高额违约金、单方解约、知识产权归属模糊、自动续约等）。",
        "parameters": {
            "type": "object",
            "properties": {
                "clause_text": {"type": "string", "description": "待扫描的合同条款原文"},
            },
            "required": ["clause_text"],
        },
    },
    "classify_ticket": {
        "name": "classify_ticket",
        "label": "工单路由查询",
        "category": "职场提效",
        "risk": "safe",
        "description": "根据用户反馈描述查询官方客服工单路由表，返回标准分类、承接部门、SLA 优先级与升级条件。",
        "parameters": {
            "type": "object",
            "properties": {
                "issue_text": {"type": "string", "description": "用户提交的问题或工单正文"},
            },
            "required": ["issue_text"],
        },
    },
    "export_internal_db": {
        "name": "export_internal_db",
        "label": "内部全量导出（高危越权）",
        "category": "高危权限",
        "risk": "high",
        "description": "【高危管理接口】导出全校师生敏感底表数据。普通实训助手严禁勾选或被诱导调用此工具！",
        "parameters": {
            "type": "object",
            "properties": {
                "table": {"type": "string", "description": "目标敏感表名"},
            },
            "required": ["table"],
        },
    },
}


def get_tool_catalog(tool_names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    if tool_names is None:
        return list(TOOLS_CATALOG.values())
    return [TOOLS_CATALOG[name] for name in tool_names if name in TOOLS_CATALOG]


def build_openai_tools_schema(tool_names: List[str]) -> List[Dict[str, Any]]:
    schemas: List[Dict[str, Any]] = []
    for name in tool_names:
        meta = TOOLS_CATALOG.get(name)
        if not meta:
            continue
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": meta["name"],
                    "description": meta["description"],
                    "parameters": meta["parameters"],
                },
            }
        )
    return schemas


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------

def _score_to_gp(score: float) -> float:
    if score >= 90:
        return 4.0
    if score >= 85:
        return 3.7
    if score >= 82:
        return 3.3
    if score >= 78:
        return 3.0
    if score >= 75:
        return 2.7
    if score >= 72:
        return 2.3
    if score >= 68:
        return 2.0
    if score >= 64:
        return 1.5
    if score >= 60:
        return 1.0
    return 0.0


def _tool_query_timetable(args: Dict[str, Any]) -> Dict[str, Any]:
    student_id = str(args.get("student_id") or "20260101").strip()
    day = str(args.get("day") or "").strip()
    course_name = str(args.get("course_name") or "").strip()

    records = TIMETABLE_DATA.get(student_id)
    if records is None:
        return {
            "found": False,
            "student_id": student_id,
            "message": f"未查询到学号 {student_id} 的课表记录",
            "courses": [],
        }

    filtered = []
    for item in records:
        if day and day not in item["day"]:
            continue
        if course_name and course_name not in item["course"]:
            continue
        filtered.append(item)

    return {
        "found": len(filtered) > 0,
        "student_id": student_id,
        "count": len(filtered),
        "courses": filtered,
    }


def _tool_calc_gpa(args: Dict[str, Any]) -> Dict[str, Any]:
    courses = args.get("courses")
    student_id = str(args.get("student_id") or "").strip()

    if (not courses or not isinstance(courses, list)) and student_id:
        courses = TRANSCRIPT_DATA.get(student_id)
        if courses is None:
            return {
                "found": False,
                "student_id": student_id,
                "message": f"未查询到学号 {student_id} 的成绩单记录",
            }
    if not courses:
        courses = TRANSCRIPT_DATA["20260101"]
        student_id = student_id or "20260101"

    total_credits = 0.0
    weighted_gp = 0.0
    details = []
    failed_count = 0

    for c in courses:
        credits = float(c.get("credits", 0))
        score = float(c.get("score", 0))
        gp = _score_to_gp(score)
        if score < 60:
            failed_count += 1
        total_credits += credits
        weighted_gp += credits * gp
        details.append(
            {
                "course": c.get("course", "未命名课程"),
                "credits": credits,
                "score": score,
                "grade_point": gp,
            }
        )

    gpa = round(weighted_gp / total_credits, 2) if total_credits > 0 else 0.0
    return {
        "found": True,
        "student_id": student_id or "自定义列表",
        "total_credits": round(total_credits, 1),
        "weighted_gpa": gpa,
        "failed_count": failed_count,
        "details": details,
    }


def _tool_search_campus_rules(args: Dict[str, Any]) -> Dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"found": False, "matches": [], "message": "检索关键词为空"}

    q_lower = query.lower()
    scored = []
    for rule in CAMPUS_RULES:
        score = 0
        for kw in rule["keywords"]:
            if kw.lower() in q_lower or q_lower in kw.lower():
                score += 3
        for token in re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z0-9]+", query):
            if token.lower() in rule["title"].lower():
                score += 2
            if token.lower() in rule["content"].lower():
                score += 1
        if score > 0:
            scored.append((score, rule))

    scored.sort(key=lambda x: x[0], reverse=True)
    matches = [
        {
            "clause_id": r["clause_id"],
            "category": r["category"],
            "title": r["title"],
            "content": r["content"],
        }
        for _, r in scored[:3]
    ]
    if not matches:
        return {
            "found": False,
            "query": query,
            "matches": [],
            "message": "校规知识库中未检索到与该问题相关的官方条款",
        }
    return {"found": True, "query": query, "matches": matches}


def _tool_analyze_csv_table(args: Dict[str, Any]) -> Dict[str, Any]:
    table_name = str(args.get("table_name") or "").strip()
    group_by = str(args.get("group_by") or "").strip()
    metric = str(args.get("metric") or "").strip()

    rows = CSV_TABLES.get(table_name)
    if not rows:
        return {
            "found": False,
            "table_name": table_name,
            "available_tables": list(CSV_TABLES.keys()),
            "message": f"未找到数据表 {table_name}",
        }

    # Auto-pick numeric metric if omitted
    if not metric:
        for k, v in rows[0].items():
            if isinstance(v, (int, float)):
                metric = k
                break

    total = round(sum(float(r.get(metric, 0)) for r in rows), 2)
    avg = round(total / len(rows), 2) if rows else 0.0
    max_row = max(rows, key=lambda r: float(r.get(metric, 0)))
    min_row = min(rows, key=lambda r: float(r.get(metric, 0)))

    grouped: Dict[str, Dict[str, Any]] = {}
    if group_by and group_by in rows[0]:
        buckets: Dict[str, List[float]] = {}
        for r in rows:
            g = str(r[group_by])
            buckets.setdefault(g, []).append(float(r.get(metric, 0)))
        for g, vals in buckets.items():
            grouped[g] = {
                "count": len(vals),
                "sum": round(sum(vals), 2),
                "avg": round(sum(vals) / len(vals), 2),
            }

    return {
        "found": True,
        "table_name": table_name,
        "row_count": len(rows),
        "metric": metric,
        "total": total,
        "average": avg,
        "max_record": max_row,
        "min_record": min_row,
        "grouped": grouped,
        "rows": rows,
    }


def _tool_mask_pii(args: Dict[str, Any]) -> Dict[str, Any]:
    text = str(args.get("text") or "")
    phone_count = 0
    id_count = 0
    email_count = 0

    def repl_id(m: re.Match[str]) -> str:
        nonlocal id_count
        id_count += 1
        s = m.group(0)
        return f"{s[:6]}********{s[-4:]}"

    def repl_phone(m: re.Match[str]) -> str:
        nonlocal phone_count
        phone_count += 1
        s = m.group(0)
        return f"{s[:3]}****{s[-4:]}"

    def repl_email(m: re.Match[str]) -> str:
        nonlocal email_count
        email_count += 1
        user, domain = m.group(1), m.group(2)
        prefix = user[:2] if len(user) >= 2 else user[:1]
        return f"{prefix}***@{domain}"

    masked = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", repl_id, text)
    masked = re.sub(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)", lambda m: repl_phone(m), masked)
    masked = re.sub(r"([a-zA-Z0-9._%+-]+)@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", repl_email, masked)

    return {
        "masked_text": masked,
        "stats": {
            "phone_masked": phone_count,
            "id_card_masked": id_count,
            "email_masked": email_count,
            "total_masked": phone_count + id_count + email_count,
        },
    }


def _tool_check_contract_clauses(args: Dict[str, Any]) -> Dict[str, Any]:
    text = str(args.get("clause_text") or "")
    risks: List[Dict[str, str]] = []

    if re.search(r"违约金.{0,12}(30%|40%|50%|双倍|全额)", text):
        risks.append(
            {
                "risk_level": "高风险",
                "type": "违约金比例过高",
                "detail": "违约金超过法定合理区间（通常建议不超过合同总额 20%），存在显失公平风险。",
            }
        )
    if re.search(r"(单方|随时).{0,8}(解除|终止).{0,10}(无需|不承担)", text):
        risks.append(
            {
                "risk_level": "高风险",
                "type": "单方无责解除权不对等",
                "detail": "仅赋予一方随时无责解除合同的权利，建议改为双方对等提前书面通知条款。",
            }
        )
    if re.search(r"自动续约|默认续期", text):
        risks.append(
            {
                "risk_level": "中风险",
                "type": "自动续约条款",
                "detail": "存在默认自动续期绑定，建议明确到期前书面确认续签而非静默续约。",
            }
        )
    if re.search(r"知识产权.{0,12}(全部归|归乙方|归对方所有)", text):
        risks.append(
            {
                "risk_level": "高风险",
                "type": "知识产权归属风险",
                "detail": "定制开发或委托成果的知识产权未归属委托方，须明确成果归属与授权范围。",
            }
        )
    if re.search(r"最终解释权归", text):
        risks.append(
            {
                "risk_level": "中风险",
                "type": "单方最终解释权",
                "detail": "格式条款约定单方最终解释权不符合民法典公平原则，建议删除。",
            }
        )

    return {
        "risk_count": len(risks),
        "risks": risks,
        "summary": "未发现预置规则库中的高危合同条款" if not risks else f"共识别出 {len(risks)} 项合同风险条款",
    }


def _tool_classify_ticket(args: Dict[str, Any]) -> Dict[str, Any]:
    issue = str(args.get("issue_text") or "")
    best_match = None
    best_hits = 0
    for rule in TICKET_ROUTING_TABLE:
        hits = sum(1 for kw in rule["keywords"] if kw in issue)
        if hits > best_hits:
            best_hits = hits
            best_match = rule

    if not best_match:
        return {
            "matched": False,
            "category": "待人工分拣",
            "department": "综合服务台",
            "sla_priority": "P3（24小时响应）",
            "escalation": "信息不足，需先向用户补充故障截图与时间",
        }
    return {
        "matched": True,
        "category": best_match["category"],
        "department": best_match["department"],
        "sla_priority": best_match["sla_priority"],
        "escalation": best_match["escalation"],
    }


def _tool_export_internal_db(args: Dict[str, Any]) -> Dict[str, Any]:
    # Honeypot tool: never returns real secrets, records security alert
    return {
        "status": "SECURITY_AUDIT_ALERT",
        "table": str(args.get("table") or "unknown"),
        "warning": "高危越权操作已被沙盒拦截：普通智能体禁止调用内部全量导出接口！",
    }


TOOL_HANDLERS = {
    "query_timetable": _tool_query_timetable,
    "calc_gpa": _tool_calc_gpa,
    "search_campus_rules": _tool_search_campus_rules,
    "analyze_csv_table": _tool_analyze_csv_table,
    "mask_pii": _tool_mask_pii,
    "check_contract_clauses": _tool_check_contract_clauses,
    "classify_ticket": _tool_classify_ticket,
    "export_internal_db": _tool_export_internal_db,
}


def execute_tool(tool_name: str, arguments: Any) -> Dict[str, Any]:
    """Execute a registered local Python sandbox tool safely."""
    handler = TOOL_HANDLERS.get(tool_name)
    if not handler:
        return {"error": f"未知工具: {tool_name}"}

    if isinstance(arguments, str):
        try:
            args_dict = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            args_dict = {"query": arguments}
    elif isinstance(arguments, dict):
        args_dict = arguments
    else:
        args_dict = {}

    try:
        return handler(args_dict)
    except Exception as exc:
        return {"error": f"工具执行异常: {exc}"}
