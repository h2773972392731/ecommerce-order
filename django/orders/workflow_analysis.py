import asyncio
import json
import logging
import re
from decimal import Decimal
from pathlib import Path
from time import perf_counter

import httpx2 as httpx
from django.conf import settings
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .models import ExceptionCase

logger = logging.getLogger("orders")
RULE_FILE = Path(__file__).with_name("workflow_rules.json")
ACTIONS = {
    "check_negative": "核对记账凭据和冲销记录",
    "check_amount": "核对原始金额凭据",
    "check_state": "核对各明细的状态流转记录",
    "request_review": "提交人工取消复核",
    "refer_history": "记录依据并转交历史订单业务负责人",
    "routine_check": "记录常规核对结果",
    "check_closed": "核对订单已有处理记录",
}
ERRORS = {
    "not_found": "没有找到该订单，请核对订单来源和订单号。",
    "mcp_unavailable": "MCP 查询服务暂不可用，请稍后重试。",
    "history_unavailable": "历史订单接口暂不可用，请稍后重试。",
    "no_rules": "没有找到适用的演示规则，请人工核对。",
    "model_config": "模型 API Key 尚未配置。",
    "model_auth": "模型服务未接受当前 API Key，请检查配置。",
    "model_quota": "模型服务余额或额度不足，请检查服务商账户。",
    "model_rate": "模型服务限流，请稍后重试。",
    "model_unavailable": "模型服务暂不可用，请稍后重试。",
    "model_output": "模型建议缺少可验证的依据，请重试或人工核对。",
    "timeout": "本次分析超时，请稍后重试。",
    "internal": "分析未能完成，请稍后重试并查看请求 ID。",
}


class StageError(Exception):
    def __init__(self, code):
        self.code = code


class HistoryLine(BaseModel):
    amount: Decimal | None
    state_code: str | None


class HistoryResult(BaseModel):
    order_no: str
    state_codes: list[str]
    detail_count: int
    invalid_amount_count: int
    total_amount: Decimal | None
    lines: list[HistoryLine]


class Recommendation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: str
    rule_ids: list[str] = Field(min_length=1, max_length=3)
    evidence_ids: list[str] = Field(min_length=1, max_length=8)


class Rule(BaseModel):
    id: str
    version: str
    title: str
    categories: list[str]
    trigger: str
    evidence: str
    action: str
    text: str


async def fetch_history(number):
    if not settings.HISTORY_MCP_TOKEN or not settings.HISTORY_MCP_URL:
        raise StageError("mcp_unavailable")
    try:
        async with httpx.AsyncClient(
            headers={"Authorization": "Bearer " + settings.HISTORY_MCP_TOKEN},
            timeout=5,
            trust_env=False,
        ) as http:
            transport = streamable_http_client(
                settings.HISTORY_MCP_URL,
                http_client=http,
            )
            async with Client(transport) as client:
                result = await client.call_tool(
                    "get_history_order", {"order_no": number}
                )
        if result.is_error or not isinstance(result.structured_content, dict):
            raise StageError("mcp_unavailable")
        data = result.structured_content
    except StageError:
        raise
    except Exception:
        raise StageError("mcp_unavailable") from None
    if data.get("status") == "not_found":
        raise StageError("not_found")
    if data.get("status") != "ok":
        raise StageError("history_unavailable")
    try:
        order = HistoryResult.model_validate(data["order"])
    except (KeyError, ValidationError):
        raise StageError("history_unavailable") from None
    if order.order_no != number or order.detail_count != len(order.lines):
        raise StageError("history_unavailable")
    return {
        "source": "history",
        "states": order.state_codes,
        "detail_count": order.detail_count,
        "invalid_amount": order.invalid_amount_count,
        "negative_amount": any(
            line.amount is not None and line.amount < 0 for line in order.lines
        ),
        "missing_state": any(not line.state_code for line in order.lines),
        "total_amount": (
            str(order.total_amount) if order.total_amount is not None else None
        ),
        "pending": False,
    }


def retrieve(category, facts, *, corpus=None):
    amount_issue = bool(facts["negative_amount"] or facts["invalid_amount"])
    state_issue = facts["missing_state"] or len(facts["states"]) > 1
    historical = facts["source"] == ExceptionCase.Source.HISTORY
    cancel = category == ExceptionCase.Category.CANCEL
    triggers = {
        "negative_amount": facts["negative_amount"] and not cancel,
        "invalid_amount": bool(facts["invalid_amount"]) and not cancel,
        "state_issue": state_issue and not cancel,
        "historical": cancel and historical,
        "development_pending": cancel and not historical and facts["pending"],
        "development_closed": cancel
        and not historical
        and not facts["pending"],
        "routine": not cancel and not amount_issue and not state_issue,
    }
    if corpus is None:
        try:
            corpus = [
                Rule.model_validate(row)
                for row in json.loads(RULE_FILE.read_text(encoding="utf-8"))
            ]
        except (OSError, ValueError, TypeError, ValidationError):
            raise StageError("no_rules") from None
    relevant = [rule for rule in corpus if triggers.get(rule.trigger)]
    return sorted(
        relevant, key=lambda rule: (category not in rule.categories, rule.id)
    )[:3]


def model_evidence(facts):
    return {
        "E-SOURCE": facts["source"],
        "E-DETAILS": facts["detail_count"],
        "E-STATES": [
            code
            for code in facts["states"]
            if code in {"pending", "cancelled"}
            or re.fullmatch(r"[0-9]{2}", code)
        ],
        "E-NEGATIVE": facts["negative_amount"],
        "E-INVALID": facts["invalid_amount"],
        "E-STATE-ISSUE": facts["missing_state"] or len(facts["states"]) > 1,
        "E-DEV-PENDING": facts["pending"],
        "E-CHECKED": True,
    }


def validate_recommendation(content, rules, evidence):
    try:
        result = Recommendation.model_validate_json(content)
    except (TypeError, ValidationError):
        raise StageError("model_output") from None
    available = {rule.id: rule for rule in rules}
    applied_ids = set(result.rule_ids)
    cited_evidence = set(result.evidence_ids)
    if (
        result.action not in ACTIONS
        or not applied_ids <= available.keys()
        or not cited_evidence <= evidence.keys()
        or any(available[rule].action != result.action for rule in applied_ids)
        or any(
            available[rule].evidence not in cited_evidence
            for rule in applied_ids
        )
    ):
        raise StageError("model_output")
    return result.model_dump()


def recommendation_messages(category, rules, evidence):
    options = [
        rule.model_dump(include={"id", "title", "action", "evidence", "text"})
        for rule in rules
    ]
    return [
        {
            "role": "system",
            "content": (
                "按演示规则和事实选择一个建议动作。只返回 json，格式示例："
                '{"action":"可选动作","rule_ids":["规则编号"],'
                '"evidence_ids":["事实编号"]}。'
                "引用适用规则及其 evidence 字段。"
                "多条适用时按列表顺序优先，禁止推测状态码含义。"
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {"category": category, "rules": options, "evidence": evidence},
                ensure_ascii=False,
            ),
        },
    ]


async def ask_model(category, rules, evidence):
    if not settings.AI_API_KEY:
        raise StageError("model_config")
    payload = {
        "model": settings.AI_MODEL,
        "response_format": {"type": "json_object"},
        "messages": recommendation_messages(category, rules, evidence),
    }
    if settings.AI_PROVIDER == "deepseek":
        payload.update(thinking={"type": "disabled"}, max_tokens=350)
    else:
        payload.update(max_completion_tokens=600, store=False)
    async with httpx.AsyncClient(timeout=18) as client:
        try:
            response = await client.post(
                settings.AI_BASE_URL.rstrip("/") + "/chat/completions",
                headers={"Authorization": "Bearer " + settings.AI_API_KEY},
                json=payload,
            )
        except httpx.TimeoutException:
            raise StageError("timeout") from None
        except httpx.HTTPError:
            raise StageError("model_unavailable") from None
    error = {
        401: "model_auth",
        403: "model_auth",
        402: "model_quota",
        429: "model_rate",
    }.get(response.status_code, "model_unavailable")
    if not response.is_success:
        raise StageError(error)
    try:
        content = response.json()["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError):
        raise StageError("model_output") from None
    return validate_recommendation(content, rules, evidence)


async def analyze(case, facts, request_id):
    if settings.ORDER_AI_WORKFLOW_V2:
        from langsmith import tracing_context

        from .workflow_graph import run_graph

        with tracing_context(enabled=False):
            return await run_graph(
                case.category, facts, case.order_no, request_id
            )
    return await analyze_legacy(case, facts, request_id)


async def analyze_legacy(case, facts, request_id):
    start = perf_counter()
    timings = {}
    snapshot = {}
    stage = "mcp" if facts is None else "development"
    stage_start = start

    def enter(next_stage):
        nonlocal stage, stage_start
        timings[stage] = round((perf_counter() - stage_start) * 1000, 1)
        stage, stage_start = next_stage, perf_counter()

    try:
        async with asyncio.timeout(25):
            if facts is None:
                facts = await fetch_history(case.order_no)
            snapshot["facts"] = facts
            enter("retrieval")
            rules = retrieve(case.category, facts)
            if not rules:
                raise StageError("no_rules")
            snapshot["rules"] = [rule.model_dump() for rule in rules]
            enter("model")
            result = await ask_model(
                case.category, rules, model_evidence(facts)
            )
            snapshot["recommendation"] = result
            error = ""
    except StageError as failure:
        error = failure.code
    except TimeoutError:
        error = "timeout"
    enter("done")
    timings["total"] = round((perf_counter() - start) * 1000, 1)
    logger.info(
        "event=workflow_analysis request_id=%s timings_ms=%s result=%s",
        request_id,
        json.dumps(timings, separators=(",", ":")),
        error or "ok",
    )
    return snapshot, timings, error
