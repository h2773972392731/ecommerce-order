import asyncio
import json
import re
import sys
from math import ceil
from types import SimpleNamespace
from uuid import uuid4

import httpx2 as httpx
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError

from orders.workflow_analysis import HistoryResult, analyze


async def verify_tool_access():
    async with httpx.AsyncClient(timeout=5, trust_env=False) as http:
        reply = await http.post(settings.HISTORY_MCP_URL)
        if reply.status_code != 401:
            raise CommandError("MCP 未拒绝匿名调用")
        http.headers["Authorization"] = "Bearer " + settings.HISTORY_MCP_TOKEN
        transport = streamable_http_client(
            settings.HISTORY_MCP_URL, http_client=http
        )
        async with Client(transport) as client:
            inventory = await client.list_tools()
            if [tool.name for tool in inventory.tools] != [
                "get_history_order"
            ]:
                raise CommandError("MCP 工具清单与只读约定不符")
            try:
                result = await client.call_tool("cancel_order", {})
            except MCPError:
                return
            if not result.is_error:
                raise CommandError("MCP 意外接受了取消操作")


def percentiles(values):
    ordered = sorted(values)
    if not ordered:
        return {}
    return {
        name: ordered[ceil(len(ordered) * ratio) - 1]
        for name, ratio in (("p50", 0.5), ("p95", 0.95))
    }


async def benchmark(samples):
    await verify_tool_access()
    durations = {
        "mcp": [], "retrieval": [], "model": [], "validation": [], "total": [],
    }
    cases = {}
    async with httpx.AsyncClient(timeout=5, trust_env=False) as http:
        for index, sample in enumerate(samples, start=1):
            key = f"H{index:02}"
            number = sample["number"]
            expected_negative = sample["negative"]
            reference = await http.get(
                settings.LEGACY_API_BASE_URL.rstrip("/") + "/orders/" + number
            )
            reference.raise_for_status()
            expected = HistoryResult.model_validate(reference.json())
            found_negative = any(
                line.amount is not None and line.amount < 0
                for line in expected.lines
            )
            if (
                found_negative != expected_negative
                or expected.invalid_amount_count
            ):
                raise CommandError(f"{key} 的历史样本已变化")
            expected_action, rule_id = (
                ("check_negative", "DEMO-01")
                if expected_negative
                else ("routine_check", "DEMO-06")
            )
            failures = []
            for _ in range(5):
                case = SimpleNamespace(
                    order_no=number,
                    category="amount" if expected_negative else "routine",
                )
                snapshot, timing, error = await analyze(
                    case, None, uuid4().hex
                )
                for stage in durations:
                    if stage in timing:
                        durations[stage].append(timing[stage])
                facts = snapshot.get("facts", {})
                suggestion = snapshot.get("recommendation", {})
                if error:
                    failures.append(error)
                elif (
                    facts.get("states") != expected.state_codes
                    or facts.get("detail_count") != expected.detail_count
                    or facts.get("total_amount") != str(expected.total_amount)
                    or facts.get("negative_amount") != expected_negative
                    or facts.get("invalid_amount")
                    != expected.invalid_amount_count
                    or facts.get("missing_state")
                    != any(not line.state_code for line in expected.lines)
                    or suggestion.get("action") != expected_action
                    or rule_id not in suggestion.get("rule_ids", [])
                ):
                    failures.append("grounding_or_recommendation")
            cases[key] = {
                "scenario": "negative" if expected_negative else "routine",
                "passed": 5 - len(failures),
                "failures": failures,
            }
    return {
        "mcp_access": "anonymous_rejected_read_tool_only",
        "samples": cases,
        "latency_ms": {
            stage: percentiles(times) for stage, times in durations.items()
        },
    }


class Command(BaseCommand):
    help = "通过已部署的 MCP 和模型分析脱敏历史样本并测量时延"

    def handle(self, *args, **options):
        samples = json.load(sys.stdin)
        if (
            not isinstance(samples, list)
            or len(samples) != 4
            or any(
                not isinstance(sample, dict)
                or not re.fullmatch(
                    r"[A-Za-z0-9_-]{1,14}", sample.get("number", "")
                )
                or type(sample.get("negative")) is not bool
                for sample in samples
            )
            or len({sample["number"] for sample in samples}) != 4
            or sum(sample["negative"] for sample in samples) != 2
        ):
            raise CommandError("需要两笔负金额和两笔常规历史订单样本")
        result = asyncio.run(benchmark(samples))
        self.stdout.write("WORKFLOW_BENCHMARK " + json.dumps(result))
