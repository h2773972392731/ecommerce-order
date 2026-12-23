import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from langchain_core.language_models.fake_chat_models import (
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage
from langsmith import traceable, tracing_context
from langsmith.utils import tracing_is_enabled
from pydantic import PrivateAttr

from . import workflow_analysis as analysis
from . import workflow_graph as graph
from . import workflow_investigation as agent
from . import workflow_services as workflow
from .models import ExceptionCase, ExceptionInvestigation
from .test_workflow import actor


def evidence_snapshot():
    facts = {
        "source": "history",
        "states": ["20"],
        "detail_count": 2,
        "invalid_amount": 0,
        "negative_amount": True,
        "missing_state": True,
        "total_amount": "-100012.34",
        "pending": False,
    }
    rules = analysis.retrieve("amount", facts)
    return {
        "facts": facts,
        "rules": [rule.model_dump() for rule in rules],
        "recommendation": {
            "action": "check_negative",
            "rule_ids": ["DEMO-01"],
            "evidence_ids": ["E-NEGATIVE"],
        },
    }


class BoundFakeModel(FakeMessagesListChatModel):
    _tool_sets = PrivateAttr(default_factory=list)
    _formats = PrivateAttr(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self._tool_sets.append({tool.name for tool in tools})
        return self

    def bind(self, **kwargs):
        self._formats.append(kwargs.get("response_format"))
        return super().bind(**kwargs)


def agent_reply(items, calls=None):
    if calls is None:
        calls = [
            {"name": name, "args": {}, "id": f"sample-{i}"}
            for i, name in enumerate(sorted(agent.TOOL_NAMES))
        ]
    return BoundFakeModel(
        responses=[
            AIMessage(content="", tool_calls=calls),
            AIMessage(content=json.dumps({"items": items})),
        ]
    )


def expected_items():
    return [
        {"rule_id": "DEMO-01", "evidence_id": "E-NEGATIVE"},
        {"rule_id": "DEMO-03", "evidence_id": "E-STATE-ISSUE"},
    ]


class GraphTests(SimpleTestCase):
    @override_settings(ORDER_AI_WORKFLOW_V2=True)
    async def test_real_graph_keeps_nested_trace_local(self):
        snapshot = evidence_snapshot()

        @traceable
        async def model(category, rules, evidence):
            self.assertFalse(tracing_is_enabled())
            self.assertNotIn("total_amount", evidence)
            return json.dumps(snapshot["recommendation"])

        case = SimpleNamespace(category="amount", order_no="LOCAL-ORDER")
        with (
            patch.object(graph, "generate", model),
            patch("langsmith.client.Client.create_run") as upload,
            tracing_context(enabled=True),
        ):
            result, timing, error = await analysis.analyze(
                case, snapshot["facts"], "local"
            )
        upload.assert_not_called()
        self.assertFalse(error)
        self.assertEqual(result, snapshot)
        self.assertEqual(
            set(timing),
            {
                "development",
                "retrieval",
                "model",
                "validation",
                "total",
            },
        )

    async def test_unknown_citations_and_tool_failure_preserve_stage_error(
        self,
    ):
        fake = AsyncMock(return_value='{"action":"invented"}')
        snapshot, _, error = await graph.run_graph(
            "amount",
            evidence_snapshot()["facts"],
            "",
            "test",
            generate_model=fake,
        )
        self.assertEqual(error, "model_output")
        self.assertNotIn("recommendation", snapshot)
        self.assertIn("rules", snapshot)
        snapshot, _, error = await graph.run_graph(
            "amount",
            None,
            "",
            "test",
            load_history=AsyncMock(
                side_effect=analysis.StageError("mcp_unavailable")
            ),
        )
        self.assertEqual(error, "mcp_unavailable")
        self.assertEqual(snapshot, {})

    async def test_agent_executes_only_its_two_evidence_tools(self):
        model = agent_reply(expected_items())
        result = await agent.investigate(evidence_snapshot(), model=model)
        self.assertEqual(set(result["tools_used"]), agent.TOOL_NAMES)
        self.assertEqual(len(result["checklist"]), 2)
        self.assertEqual(len(result["missing_information"]), 2)
        self.assertTrue(model._tool_sets)
        self.assertTrue(
            all(names == agent.TOOL_NAMES for names in model._tool_sets)
        )
        self.assertIn({"type": "json_object"}, model._formats)

    async def test_agent_rejects_wrong_evidence_or_file_access(self):
        wrong = agent_reply(
            [{"rule_id": "DEMO-01", "evidence_id": "E-STATES"}]
        )
        with self.assertRaisesRegex(analysis.StageError, "model_output"):
            await agent.investigate(evidence_snapshot(), model=wrong)
        command = agent_reply(
            expected_items(),
            [
                {
                    "name": "read_file",
                    "args": {"file_path": "/secret"},
                    "id": "bad",
                }
            ],
        )
        with self.assertRaises(analysis.StageError):
            await agent.investigate(evidence_snapshot(), model=command)


@override_settings(ORDER_AI_WORKFLOW_V2=True)
class InvestigationViewTests(TestCase):
    def setUp(self):
        self.operator = actor("operator-v2", workflow.OPERATOR)
        self.reviewer = actor("reviewer-v2", workflow.REVIEWER)
        self.case = ExceptionCase.objects.create(
            operator=self.operator,
            source=ExceptionCase.Source.HISTORY,
            category=ExceptionCase.Category.AMOUNT,
            order_no="LOCAL-ONLY",
            status=ExceptionCase.Status.SUGGESTED,
            attempt=1,
            analysis=evidence_snapshot(),
        )
        self.url = reverse("workflow_investigate", args=[self.case.pk])

    def test_repeat_and_retry_only_change_investigation(self):
        self.client.force_login(self.operator)

        @traceable
        async def model(snapshot):
            self.assertFalse(tracing_is_enabled())
            return {"checklist": [{"check": "核对凭据"}]}

        with patch.object(
            agent, "investigate", side_effect=analysis.StageError("timeout")
        ):
            self.assertEqual(self.client.post(self.url).status_code, 302)
        failed = ExceptionInvestigation.objects.get(case=self.case)
        self.assertEqual(failed.error, "timeout")
        with (
            patch.object(agent, "investigate", wraps=model) as called,
            patch("langsmith.client.Client.create_run") as upload,
            tracing_context(enabled=True),
        ):
            self.assertEqual(self.client.post(self.url).status_code, 302)
            self.assertEqual(self.client.post(self.url).status_code, 302)
        upload.assert_not_called()
        called.assert_called_once()
        failed.refresh_from_db()
        self.case.refresh_from_db()
        self.assertEqual(failed.generation, 2)
        self.assertEqual(
            failed.status, ExceptionInvestigation.Status.SUCCEEDED
        )
        self.assertEqual(self.case.status, ExceptionCase.Status.SUGGESTED)
        self.assertEqual(self.case.analysis, evidence_snapshot())

    def test_reviewers_and_other_operators_cannot_start_investigation(self):
        self.assertEqual(self.client.post(self.url).status_code, 302)
        for user in (self.reviewer, actor("other-v2", workflow.OPERATOR)):
            self.client.force_login(user)
            self.assertEqual(self.client.post(self.url).status_code, 403)
        self.assertFalse(ExceptionInvestigation.objects.exists())
