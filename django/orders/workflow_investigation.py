import asyncio

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from . import workflow_analysis as analysis
from .workflow_graph import build_chat_model, invoke_chat

TOOL_NAMES = frozenset({"read_case_evidence", "read_matched_rules"})
CHECKS = {
    "check_negative": ("核对记账凭据和冲销记录", "原始记账凭据及冲销记录"),
    "check_amount": ("核对原始金额凭据", "可确认金额的原始凭据"),
    "check_state": ("核对各明细状态流转", "缺失明细的状态流转记录"),
    "request_review": ("核对待处理状态与取消理由", "经办人的取消理由"),
    "refer_history": ("核对处理依据并转交历史订单负责人", "正式处理依据"),
    "routine_check": ("核对订单事实与常规记录", ""),
    "check_closed": ("核对订单已有处理记录", "既有处理记录"),
}


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rule_id: str
    evidence_id: str


class InvestigationSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    items: list[Citation] = Field(min_length=1, max_length=3)


def successful_tools(messages):
    return {
        message.name
        for message in messages
        if isinstance(message, ToolMessage) and message.status == "success"
    }


class CaseToolsOnly(AgentMiddleware):
    async def awrap_model_call(self, request, handler):
        if TOOL_NAMES <= successful_tools(request.messages):
            return await handler(
                request.override(
                    tools=[],
                    model_settings={
                        **request.model_settings,
                        "response_format": {"type": "json_object"},
                    },
                )
            )
        allowed = [
            tool
            for tool in request.tools
            if getattr(tool, "name", None) in TOOL_NAMES
        ]
        if {tool.name for tool in allowed} != TOOL_NAMES:
            raise analysis.StageError("investigation_tool_error")
        return await handler(request.override(tools=allowed))

    async def awrap_tool_call(self, request, handler):
        call = request.tool_call
        if call["name"] not in TOOL_NAMES or call.get("args"):
            raise analysis.StageError("investigation_tool_error")
        return await handler(request)


def investigation_agent(evidence, rules, *, model=None):
    @tool
    def read_case_evidence() -> dict:
        """读取当前工单的脱敏证据编号及事实。"""
        return evidence

    @tool
    def read_matched_rules() -> list:
        """读取当前工单命中的规则编号、版本、原文及证据编号。"""
        return [
            rule.model_dump(
                include={"id", "version", "title", "text", "evidence"}
            )
            for rule in rules
        ]

    return create_deep_agent(
        model=build_chat_model() if model is None else model,
        tools=[read_case_evidence, read_matched_rules],
        backend=StateBackend(),
        subagents=[],
        middleware=[CaseToolsOnly()],
        system_prompt=(
            "你负责补充核对当前工单。先调用 read_case_evidence 和 "
            "read_matched_rules。按需要先核对的顺序，为每条命中规则"
            "列出一次规则编号与该规则要求的证据编号。最终仅返回 JSON，"
            '{"items":[{"rule_id":"编号","evidence_id":"编号"}]}。'
        ),
    )


def validate_investigation(messages, evidence, rules):
    if not messages:
        raise analysis.StageError("model_output")
    used_tools = successful_tools(messages)
    if not TOOL_NAMES <= used_tools:
        raise analysis.StageError("investigation_tool_error")
    try:
        selected = InvestigationSelection.model_validate_json(
            messages[-1].content
        )
    except (AttributeError, TypeError, ValidationError):
        raise analysis.StageError("model_output") from None

    matched = {rule.id: rule for rule in rules}
    rule_ids = [item.rule_id for item in selected.items]
    if len(rule_ids) != len(matched) or set(rule_ids) != matched.keys():
        raise analysis.StageError("model_output")

    checklist = []
    missing_information = []
    for item in selected.items:
        rule = matched[item.rule_id]
        if (
            item.evidence_id != rule.evidence
            or item.evidence_id not in evidence
            or rule.action not in CHECKS
        ):
            raise analysis.StageError("model_output")
        check, missing = CHECKS[rule.action]
        checklist.append(
            {
                "check": check,
                "evidence_id": item.evidence_id,
                "rule_id": rule.id,
                "version": rule.version,
            }
        )
        if missing:
            missing_information.append(missing)
    return {
        "checklist": checklist,
        "missing_information": missing_information,
        "tools_used": sorted(used_tools),
    }


async def investigate(snapshot, *, model=None):
    evidence = analysis.model_evidence(snapshot["facts"])
    rules = [analysis.Rule.model_validate(row) for row in snapshot["rules"]]
    try:
        async with asyncio.timeout(25):
            agent = investigation_agent(evidence, rules, model=model)
            result = await invoke_chat(
                agent,
                {
                    "messages": [
                        {"role": "user", "content": "补充核对这张工单。"}
                    ]
                },
                config={"recursion_limit": 12},
            )
            return validate_investigation(result["messages"], evidence, rules)
    except (TimeoutError, GraphRecursionError):
        raise analysis.StageError("timeout") from None
