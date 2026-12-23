import asyncio
import json
from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from time import perf_counter
from typing import NotRequired, TypedDict

from django.conf import settings
from langchain_deepseek import ChatDeepSeek
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from openai import APIConnectionError, APIStatusError, APITimeoutError

from . import workflow_analysis as analysis

ERROR_CODES = {
    401: "model_auth",
    402: "model_quota",
    403: "model_auth",
    429: "model_rate",
}


def build_chat_model():
    if not settings.AI_API_KEY:
        raise analysis.StageError("model_config")
    options = {
        "model": settings.AI_MODEL,
        "api_key": settings.AI_API_KEY,
        "base_url": settings.AI_BASE_URL,
        "timeout": 18,
        "max_retries": 0,
    }
    if settings.AI_PROVIDER == "deepseek":
        return ChatDeepSeek(
            **options,
            max_tokens=350,
            extra_body={"thinking": {"type": "disabled"}},
        )
    return ChatOpenAI(
        **options,
        max_completion_tokens=600,
        store=False,
        use_responses_api=False,
    )


async def invoke_chat(runnable, value, **kwargs):
    try:
        return await runnable.ainvoke(value, **kwargs)
    except APITimeoutError:
        raise analysis.StageError("timeout") from None
    except APIStatusError as error:
        code = ERROR_CODES.get(error.status_code, "model_unavailable")
        raise analysis.StageError(code) from None
    except APIConnectionError:
        raise analysis.StageError("model_unavailable") from None


async def generate(category, rules, evidence):
    model = build_chat_model().bind(
        response_format={"type": "json_object"},
    )
    message = await invoke_chat(
        model, analysis.recommendation_messages(category, rules, evidence)
    )
    return message.content


ModelOutput = str | list[str | dict]


class AnalysisInput(TypedDict):
    category: str
    facts: NotRequired[dict | None]


class RuleInput(TypedDict):
    category: str
    facts: dict


class MatchedRules(TypedDict):
    matched_rules: list[dict]
    evidence: dict


class ModelInput(MatchedRules):
    category: str


class CitationInput(MatchedRules):
    model_output: ModelOutput


# 整张图的状态逐步填充，每个节点的输入类型声明上游已提供的字段。
class AnalysisState(AnalysisInput, total=False):
    matched_rules: list[dict]
    evidence: dict
    model_output: ModelOutput
    recommendation: dict


@dataclass
class AnalysisRun:
    order_no: str
    load_history: Callable[[str], Awaitable[dict]]
    generate: Callable
    select_rules: Callable
    snapshot: dict = field(default_factory=dict)
    timings: dict = field(default_factory=dict)

    @contextmanager
    def measure(self, name):
        start = perf_counter()
        try:
            yield
        finally:
            self.timings[name] = round((perf_counter() - start) * 1000, 1)


async def read_order(state: AnalysisInput, runtime: Runtime[AnalysisRun]):
    run = runtime.context
    facts = state.get("facts")
    with run.measure("mcp" if facts is None else "development"):
        if facts is None:
            facts = await run.load_history(run.order_no)
    run.snapshot["facts"] = facts
    return {"facts": facts}


def retrieve_rules(
    state: RuleInput, runtime: Runtime[AnalysisRun]
) -> MatchedRules:
    run = runtime.context
    with run.measure("retrieval"):
        rules = run.select_rules(state["category"], state["facts"])
        if not rules:
            raise analysis.StageError("no_rules")
        run.snapshot["rules"] = [rule.model_dump() for rule in rules]
        evidence = analysis.model_evidence(state["facts"])
    return {"matched_rules": run.snapshot["rules"], "evidence": evidence}


async def generate_suggestion(
    state: ModelInput, runtime: Runtime[AnalysisRun]
):
    run = runtime.context
    with run.measure("model"):
        rules = [
            analysis.Rule.model_validate(row) for row in state["matched_rules"]
        ]
        content = await run.generate(
            state["category"], rules, state["evidence"]
        )
    return {"model_output": content}


def validate_citations(state: CitationInput, runtime: Runtime[AnalysisRun]):
    with runtime.context.measure("validation"):
        rules = [
            analysis.Rule.model_validate(row) for row in state["matched_rules"]
        ]
        recommendation = analysis.validate_recommendation(
            state["model_output"], rules, state["evidence"]
        )
    return {"recommendation": recommendation}


def _build_graph():
    graph = StateGraph(AnalysisState, context_schema=AnalysisRun)
    nodes = [
        read_order,
        retrieve_rules,
        generate_suggestion,
        validate_citations,
    ]
    for node in nodes:
        graph.add_node(node)
    graph.add_edge(START, nodes[0].__name__)
    for previous, following in zip(nodes, nodes[1:]):
        graph.add_edge(previous.__name__, following.__name__)
    graph.add_edge(nodes[-1].__name__, END)
    return graph.compile(name="order_exception_analysis")


ORDER_ANALYSIS = _build_graph()


async def run_graph(
    category,
    facts,
    order_no,
    request_id,
    *,
    load_history=None,
    generate_model=None,
    select_rules=None,
):
    run = AnalysisRun(
        order_no,
        load_history or analysis.fetch_history,
        generate_model or generate,
        select_rules or analysis.retrieve,
    )
    start = perf_counter()
    error = ""
    try:
        async with asyncio.timeout(25):
            result = await ORDER_ANALYSIS.ainvoke(
                {"category": category, "facts": facts}, context=run
            )
            run.snapshot["recommendation"] = result["recommendation"]
    except analysis.StageError as failure:
        error = failure.code
    except TimeoutError:
        error = "timeout"
    run.timings["total"] = round((perf_counter() - start) * 1000, 1)
    analysis.logger.info(
        "event=workflow_analysis request_id=%s engine=langgraph "
        "timings_ms=%s result=%s",
        request_id,
        json.dumps(run.timings, separators=(",", ":")),
        error or "ok",
    )
    return run.snapshot, run.timings, error
