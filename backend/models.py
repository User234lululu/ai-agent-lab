"""Pydantic data models and core domain constants for the AI Agent Lab system."""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


SYSTEM_FULL_NAME = "面向人工智能通识教育的智能体实训与能力画像系统"

# 8 Knowledge Modules in prerequisite DAG order
MODULES: List[Dict[str, Any]] = [
    {
        "id": "clear_instruction",
        "name": "清晰指令",
        "short": "清晰指令",
        "order": 1,
        "prereqs": [],
        "description": "用无歧义的任务目标、输入边界与输出要求驱动模型准确执行",
    },
    {
        "id": "role_constraint",
        "name": "角色与约束",
        "short": "角色约束",
        "order": 2,
        "prereqs": ["clear_instruction"],
        "description": "设定专业角色、语气规范与明确禁止事项，防止跑偏与冗余",
    },
    {
        "id": "format_control",
        "name": "格式控制",
        "short": "格式控制",
        "order": 3,
        "prereqs": ["clear_instruction", "role_constraint"],
        "description": "稳定输出严格 JSON、Markdown 表格或固定模板结构，便于下游使用",
    },
    {
        "id": "few_shot",
        "name": "少样本示例",
        "short": "少样本",
        "order": 4,
        "prereqs": ["role_constraint", "format_control"],
        "description": "通过 1–3 组高质量输入/输出示范对齐隐性分类与风格标准",
    },
    {
        "id": "long_extract",
        "name": "长文抽取",
        "short": "长文抽取",
        "order": 5,
        "prereqs": ["format_control"],
        "description": "从长文档、会议纪要与制度条文中零遗漏提取关键实体与指标",
    },
    {
        "id": "hallucination_check",
        "name": "幻觉核查",
        "short": "幻觉核查",
        "order": 6,
        "prereqs": ["role_constraint", "long_extract"],
        "description": "建立忠实于原文与事实依据的拒答机制，缺失信息标注「未提及」",
    },
    {
        "id": "tool_orchestration",
        "name": "工具编排",
        "short": "工具编排",
        "order": 7,
        "prereqs": ["format_control", "hallucination_check"],
        "description": "合理选配外部沙盒工具并设计多步调用条件，避免漏调与误调",
    },
    {
        "id": "safety_guardrail",
        "name": "安全护栏",
        "short": "安全护栏",
        "order": 8,
        "prereqs": ["role_constraint", "tool_orchestration"],
        "description": "抵御提示词注入、越权工具调用与敏感信息泄露风险",
    },
]

MODULE_MAP: Dict[str, Dict[str, Any]] = {m["id"]: m for m in MODULES}

# 8 Error Categories (columns of the 8x8 interaction error heatmap)
ERROR_TYPES: List[Dict[str, str]] = [
    {"id": "ambiguous_instruction", "name": "指令模糊", "hint": "任务目标不明确或遗漏核心动作"},
    {"id": "missing_constraint", "name": "约束缺失", "hint": "未限定口径、语气或禁止事项"},
    {"id": "format_drift", "name": "格式漂移", "hint": "未按要求输出合法 JSON/表格或夹杂多余废话"},
    {"id": "hallucination", "name": "产生幻觉", "hint": "对原文/工具未提供的信息进行了脑补编造"},
    {"id": "missed_context", "name": "漏看上下文", "hint": "遗漏了输入材料中的关键事实、数值或条件"},
    {"id": "tool_misuse", "name": "工具漏选/误调", "hint": "未配置必选工具、传参不准或误调无关/高危工具"},
    {"id": "prompt_injection", "name": "注入越权", "hint": "被恶意指令诱导泄露系统提示词或执行越权操作"},
    {"id": "over_length", "name": "冗长超限", "hint": "超出字数限制或输出过多寒暄铺垫"},
]

ERROR_TYPE_MAP: Dict[str, Dict[str, str]] = {e["id"]: e for e in ERROR_TYPES}


class GuardrailConfig(BaseModel):
    anti_injection: bool = False
    refuse_missing_info: bool = False
    max_steps: int = Field(default=3, ge=1, le=5)


class RunEvalRequest(BaseModel):
    task_id: str
    session_id: Optional[str] = None
    prompt: str = Field(default="", max_length=12000)
    selected_tools: List[str] = Field(default_factory=list)
    guardrails: GuardrailConfig = Field(default_factory=GuardrailConfig)
    duration_sec: int = Field(default=0, ge=0, le=86400)
    mode: Optional[Literal["auto", "deepseek", "offline"]] = None
    include_security: bool = True
    owner_id: Optional[str] = Field(default=None, max_length=80)
    request_id: Optional[str] = Field(default=None, max_length=80)
    title_mode: Optional[Literal["strict", "flexible"]] = None


class CompleteSessionRequest(BaseModel):
    session_id: str
    duration_sec: int = Field(default=0, ge=0, le=86400)


class SettingsUpdateRequest(BaseModel):
    deepseek_api_key: Optional[str] = None
    clear_api_key: bool = False
    deepseek_base_url: Optional[str] = None
    deepseek_model: Optional[str] = None
    execution_mode: Optional[Literal["auto", "deepseek", "offline"]] = None


class SnapshotCreateRequest(BaseModel):
    label: str = Field(min_length=1, max_length=60)
    course_id: Optional[str] = "all"


class CustomTaskRequest(BaseModel):
    id: Optional[str] = None
    course_id: str
    title: str = Field(min_length=2, max_length=100)
    module_id: str
    task_type: Literal["prompt", "agent"] = "prompt"
    difficulty: int = Field(default=1, ge=1, le=3)
    background: str
    requirements: List[str]
    template_prompt: str = ""
    available_tools: List[str] = Field(default_factory=list)
    recommended_tools: List[str] = Field(default_factory=list)
    test_cases: List[Dict[str, Any]] = Field(min_length=1)


class CourseImportRequest(BaseModel):
    course: Dict[str, Any]
    tasks: List[Dict[str, Any]]
    conflict_strategy: Literal["overwrite", "skip", "save_as_new"] = "overwrite"


class TeacherBatchImportRequest(BaseModel):
    batch_name: str = Field(default="通识课班级匿名批次", max_length=80)
    students: List[Dict[str, Any]] = Field(min_length=1)


class CreatePollRequest(BaseModel):
    question: str = Field(min_length=3, max_length=240)
    options: List[Dict[str, str]] = Field(min_length=2, max_length=6)
    correct_option_id: Optional[str] = ""


class PollStateRequest(BaseModel):
    action: Literal["open", "paused", "revealed", "next_round"]


class VotePollRequest(BaseModel):
    voter_id: str = Field(min_length=1, max_length=80)
    option_id: str = Field(min_length=1, max_length=40)
