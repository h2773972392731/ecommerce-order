"""在无订单凭据的独立进程中运行固定合成样例。"""

import argparse
import asyncio
import json
import os
import sys
from functools import partial

import django
from langsmith import Client, trace, tracing_context
from langsmith.utils import LangSmithNotFoundError

PROJECT_NAME = "order-workflow-synthetic"
TRACE_NAME = "order_workflow_synthetic"
FEEDBACK_KEY = "fixture_passed"
SCENARIOS = (
    "single_issue",
    "multiple_issues",
    "invalid_citation",
    "tool_error",
)


class CloudVerificationError(ValueError):
    pass


def evaluation_project(client):
    try:
        return client.read_project(project_name=PROJECT_NAME)
    except LangSmithNotFoundError:
        return client.create_project(PROJECT_NAME)


async def verify_cloud(client, project, expected):
    for attempt in range(10):
        runs = {
            run.id: run
            for run in client.list_runs(project_id=project.id, is_root=True)
        }
        for run in runs.values():
            scenario = (run.inputs or {}).get("scenario")
            if run.name != TRACE_NAME or scenario not in SCENARIOS or (
                run.inputs != {"scenario": scenario}
            ):
                raise CloudVerificationError("评测项目有无法确认的根追踪。")
        if expected.keys() <= runs.keys():
            scores = list(client.list_feedback(run_ids=list(expected)))
            received = {row.run_id: (row.key, row.score) for row in scores}
            if len(scores) > len(expected) or any(
                run_id not in expected or key != FEEDBACK_KEY
                or score != int(expected[run_id][1]["passed"])
                for run_id, (key, score) in received.items()
            ):
                raise CloudVerificationError("本次云端评分与合成评测不符。")
            if any(
                runs[run_id].inputs != {"scenario": scenario}
                or (
                    runs[run_id].end_time is not None
                    and runs[run_id].outputs != output
                )
                for run_id, (scenario, output) in expected.items()
            ):
                raise CloudVerificationError("本次云端追踪与合成输出不符。")
            if received.keys() == expected.keys() and all(
                runs[run_id].outputs == output
                for run_id, (_, output) in expected.items()
            ):
                print(
                    f"LangSmith 云端回读通过。本次 {len(expected)} 条追踪、"
                    f"{len(scores)} 条评分。项目内 {len(runs)} 条根追踪"
                    "均为固定合成样例。",
                    file=sys.stderr,
                )
                if project.url:
                    print(project.url, file=sys.stderr)
                return
        if attempt < 9:
            await asyncio.sleep(3)
    raise CloudVerificationError("未在轮询时间内读到本次全部追踪和评分。")


async def evaluate_fixture(name):
    from . import workflow_analysis as analysis
    from .workflow_graph import run_graph
    from .workflow_investigation import TOOL_NAMES, investigate

    if name not in SCENARIOS:
        raise ValueError("评测只接受固定合成样例。")

    facts = {
        "source": "history",
        "states": ["20"],
        "detail_count": 2,
        "invalid_amount": 0,
        "negative_amount": True,
        "missing_state": name == "multiple_issues",
        "total_amount": "-10.00",
        "pending": False,
    }
    negative = analysis.Rule(
        id="SYN-01",
        version="1",
        title="合成负金额规则",
        categories=["amount"],
        trigger="negative_amount",
        evidence="E-NEGATIVE",
        action="check_negative",
        text="合成演练中发现负金额时，核对记账凭据和冲销记录。",
    )
    state = analysis.Rule(
        id="SYN-02",
        version="1",
        title="合成状态缺失规则",
        categories=["state"],
        trigger="state_issue",
        evidence="E-STATE-ISSUE",
        action="check_state",
        text="合成演练中发现状态缺失时，核对各明细的状态流转记录。",
    )

    async def synthetic_order(number):
        if number != "SYNTHETIC" or name == "tool_error":
            raise analysis.StageError("mcp_unavailable")
        return facts

    async def invalid_citation(*args):
        return json.dumps({
            "action": "check_negative",
            "rule_ids": ["UNKNOWN"],
            "evidence_ids": ["E-NEGATIVE"],
        })

    snapshot, timings, error = await run_graph(
        "amount",
        None,
        "SYNTHETIC",
        f"synthetic-{name}",
        load_history=synthetic_order,
        generate_model=invalid_citation
        if name == "invalid_citation"
        else None,
        select_rules=partial(analysis.retrieve, corpus=[negative, state]),
    )
    expected_error = {
        "invalid_citation": "model_output",
        "tool_error": "mcp_unavailable",
    }.get(name, "")
    if expected_error or error:
        return {
            "passed": error == expected_error,
            "error": error,
            "ms": timings,
        }

    try:
        result = await investigate(snapshot)
    except analysis.StageError as failure:
        return {"passed": False, "error": failure.code, "ms": timings}
    expected = {"SYN-01", "SYN-02"} if facts["missing_state"] else {"SYN-01"}
    return {
        "passed": (
            snapshot["recommendation"]["action"] == "check_negative"
            and {row["rule_id"] for row in result["checklist"]} == expected
            and set(result["tools_used"]) == TOOL_NAMES
        ),
        "analysis": snapshot["recommendation"],
        "investigation": result,
        "ms": timings,
    }


async def evaluate_all(client=None):
    records = {}
    expected = {}
    project = evaluation_project(client) if client is not None else None
    with tracing_context(
        enabled=client is not None, client=client, project_name=PROJECT_NAME
    ):
        for name in SCENARIOS:
            if client is None:
                records[name] = await evaluate_fixture(name)
                continue
            with trace(
                TRACE_NAME,
                run_type="chain",
                inputs={"scenario": name},
                project_name=PROJECT_NAME,
                client=client,
            ) as run:
                result = await evaluate_fixture(name)
                records[name] = result
                run.end(outputs=result)
                expected[run.id] = (name, result)
    if client is not None:
        client.flush()
        for run_id, (_, result) in expected.items():
            client.create_feedback(
                run_id,
                FEEDBACK_KEY,
                score=int(result["passed"]),
                session_id=project.id,
                trace_id=run_id,
            )
        client.flush()
        await verify_cloud(client, project, expected)
    return records


def main():
    parser = argparse.ArgumentParser(description="仅评测固定合成工单")
    parser.add_argument("--langsmith", action="store_true")
    args = parser.parse_args()
    if any(
        name.startswith(("HISTORY_MCP_", "DJANGO_DB_")) for name in os.environ
    ) or os.environ.get("DJANGO_SETTINGS_MODULE") not in (
        None,
        "order_site.workflow_eval_settings",
    ):
        raise SystemExit("评测进程必须与订单系统的凭据和设置隔离。")
    if args.langsmith and not os.environ.get("LANGSMITH_API_KEY"):
        raise SystemExit("请为独立评测进程配置 LangSmith API Key。")
    os.environ["DJANGO_SETTINGS_MODULE"] = "order_site.workflow_eval_settings"
    django.setup()
    client = (
        Client(api_url="https://api.smith.langchain.com")
        if args.langsmith
        else None
    )
    try:
        results = asyncio.run(evaluate_all(client))
    except CloudVerificationError as error:
        raise SystemExit(str(error)) from None
    except Exception as error:
        raise SystemExit(f"合成评测失败（{type(error).__name__}）。") from None
    print(json.dumps(results, ensure_ascii=False, indent=2))
    raise SystemExit(
        0 if all(row["passed"] for row in results.values()) else 1
    )


if __name__ == "__main__":
    main()
