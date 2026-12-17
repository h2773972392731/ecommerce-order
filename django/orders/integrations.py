import json
import logging
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import quote

import httpx2 as httpx
from django.conf import settings

logger = logging.getLogger("orders")
TOOL_NAME = "summarize_historical_orders"
FILTERS = {
    "order_no": r"[A-Za-z0-9_-]{1,14}",
    "state_code": r"[0-9]{2}",
}
UNSUPPORTED_TERMS = re.compile(
    r"昨天|前天|今天|上周|本周|这周|过去|最近|上月|本月|这个月|"
    r"今年|去年|[0-9]+月[0-9]*日?|[0-9]{4}[-/][0-9]{1,2}|"
    r"已支付|待支付|已付款|已发货|已完成|已取消|待处理|收货|退款|"
    r"下单时间|客户|商品|排除|不含|不是|以外|大于|小于|"
    r"创建订单|取消订单"
)
EXPLICIT_FILTERS = {
    "order_no": re.compile(
        r"订单号\s*(?:为|是|等于|[：:])?\s*([A-Za-z0-9_-]+)"
    ),
    "state_code": re.compile(
        r"状态(?:码)?\s*(?:为|是|等于|[：:])?\s*([0-9]+)"
    ),
}
TOOL = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": "按明确提供的历史订单号和状态码汇总订单。",
        "parameters": {
            "type": "object",
            "properties": {
                "order_no": {
                    "type": "string",
                    "description": "问题中的原始订单号",
                },
                "state_code": {
                    "type": "string",
                    "description": "问题中的两位原始状态码",
                },
            },
            "additionalProperties": False,
        },
    },
}
SYSTEM_INSTRUCTIONS = (
    "只分析历史订单统计问题。只支持按订单号和明确写出的两位状态码筛选，"
    "可以汇总全部历史订单。仅在能应用问题中的所有筛选时调用工具一次，"
    "并原样引用问题里的订单号、状态码；没有筛选条件时传空对象。"
    "日期、状态中文名、商品、客户及其他条件超出能力，"
    "要求修改条件，因为无权执行此类工具调用。"
    "创建、取消或更改订单请求也不能调用工具。"
)


class ServiceUnavailable(Exception):
    def __init__(self, component, status=None):
        self.component = component
        self.status = status


class ClarifyQuestion(Exception):
    """当前问题不能用历史汇总接口准确执行。"""


def _request_json(component, request_id, method, url, **kwargs):
    try:
        response = httpx.request(method, url, **kwargs)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        logger.info(
            "event=upstream_ok component=%s request_id=%s "
            "upstream_request_id=%s",
            component,
            request_id,
            response.headers.get("X-Request-ID", "-"),
        )
        return data
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        logger.warning(
            "event=upstream_error component=%s request_id=%s "
            "upstream_status=%s upstream_request_id=%s",
            component,
            request_id,
            status,
            error.response.headers.get("X-Request-ID", "-"),
        )
        raise ServiceUnavailable(component, status) from None
    except (httpx.RequestError, ValueError) as error:
        logger.warning(
            "event=upstream_error component=%s request_id=%s reason=%s",
            component,
            request_id,
            type(error).__name__,
        )
        raise ServiceUnavailable(component) from None


def _legacy(path, request_id, params=None):
    return _request_json(
        "legacy_api",
        request_id,
        "GET",
        settings.LEGACY_API_BASE_URL.rstrip("/") + path,
        params=params,
        timeout=4,
        headers={"X-Request-ID": request_id},
    )


def _legacy_page(path, request_id, filters, offset):
    params = {**filters, "limit": 20, "offset": offset}
    data = _legacy(path, request_id, params)
    if (
        not isinstance(data.get("items"), list)
        or type(data.get("has_more")) is not bool
    ):
        raise ServiceUnavailable("legacy_api")
    return data


def historical_orders(request_id, filters, offset):
    return _legacy_page("/orders", request_id, filters, offset)


def products(request_id, filters, offset):
    return _legacy_page("/products", request_id, filters, offset)


def historical_order(request_id, order_no):
    return _legacy("/orders/" + quote(order_no, safe=""), request_id)


def _model_filters(question, request_id):
    if UNSUPPORTED_TERMS.search(question):
        raise ClarifyQuestion
    if not settings.AI_API_KEY:
        raise ServiceUnavailable("model_config")
    payload = {
        "model": settings.AI_MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTIONS},
            {"role": "user", "content": question},
        ],
        "tools": [TOOL],
        "tool_choice": "auto",
    }
    if settings.AI_PROVIDER == "deepseek":
        payload.update(thinking={"type": "disabled"}, max_tokens=300)
    else:
        payload.update(
            parallel_tool_calls=False, max_completion_tokens=300, store=False
        )
    response = _request_json(
        settings.AI_PROVIDER,
        request_id,
        "POST",
        settings.AI_BASE_URL.rstrip("/") + "/chat/completions",
        headers={"Authorization": "Bearer " + settings.AI_API_KEY},
        json=payload,
        timeout=20,
    )
    try:
        tools = response["choices"][0]["message"].get("tool_calls") or []
        if len(tools) != 1:
            raise ClarifyQuestion
        function = tools[0]["function"]
        if function["name"] != TOOL_NAME:
            raise ClarifyQuestion
        arguments = json.loads(function["arguments"])
    except (ValueError, TypeError, IndexError, KeyError, AttributeError):
        raise ClarifyQuestion from None
    if not isinstance(arguments, dict):
        raise ClarifyQuestion
    for key, value in arguments.items():
        pattern = FILTERS.get(key)
        if (
            not pattern
            or not isinstance(value, str)
            or not re.fullmatch(pattern, value)
        ):
            raise ClarifyQuestion
        if not re.search(
            rf"(?<![A-Za-z0-9_-]){re.escape(value)}(?![A-Za-z0-9_-])", question
        ):
            raise ClarifyQuestion
    for key, pattern in EXPLICIT_FILTERS.items():
        supplied = set(pattern.findall(question))
        if supplied and supplied != {arguments.get(key)}:
            raise ClarifyQuestion
    if not arguments and re.search(r"订单号|状态|[0-9]", question):
        raise ClarifyQuestion
    return arguments


def ask_history(question, request_id):
    filters = _model_filters(question, request_id)
    summary = _legacy("/orders/summary", request_id, filters)
    counts = ("order_count", "detail_count", "invalid_amount_count")
    if any(
        type(summary.get(key)) is not int or summary[key] < 0 for key in counts
    ):
        raise ServiceUnavailable("legacy_api")
    try:
        amount = summary["total_amount"]
        if amount is not None and (
            not isinstance(amount, str) or not Decimal(amount).is_finite()
        ):
            raise ValueError
    except (KeyError, InvalidOperation, ValueError):
        raise ServiceUnavailable("legacy_api") from None
    logger.info(
        "event=history_summary request_id=%s filter_fields=%s order_count=%s",
        request_id,
        ",".join(sorted(filters)) or "-",
        summary["order_count"],
    )
    return filters, summary
