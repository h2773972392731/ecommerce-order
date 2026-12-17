import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx2 as httpx
from asgiref.sync import async_to_sync
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import close_old_connections, connections
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase
from django.test import override_settings
from django.urls import reverse

from . import workflow_analysis as analysis
from . import workflow_services as workflow
from .models import ExceptionCase, Order


def actor(username, role):
    user = get_user_model().objects.create_user(username)
    group, _ = Group.objects.get_or_create(name=role)
    user.groups.add(group)
    return user


def recommendation(rule, evidence):
    return {
        "action": rule.action,
        "rule_ids": [rule.id],
        "evidence_ids": [evidence],
    }


class WorkflowTests(TestCase):
    def setUp(self):
        self.operator = actor("operator", workflow.OPERATOR)
        self.reviewer = actor("reviewer", workflow.REVIEWER)
        self.order = Order.objects.create(
            submission_token=uuid4(), total=Decimal("20.00")
        )

    def create_case(self, source="development", order_no=None):
        data = {
            "case_id": uuid4(),
            "source": source,
            "order_no": order_no or str(self.order.pk),
            "category": "cancel",
            "note": "本机验收私密备注",
        }

        async def use_first_rule(category, rules, evidence):
            return recommendation(rules[0], rules[0].evidence)

        self.client.force_login(self.operator)
        with patch.object(analysis, "ask_model", side_effect=use_first_rule):
            reply = self.client.post(reverse("workflow_list"), data)
        self.assertEqual(reply.status_code, 302)
        case = ExceptionCase.objects.get(pk=data["case_id"])
        return case, reply

    def test_two_people_and_dev_only_approval(self):
        self.assertRedirects(
            self.client.get(reverse("workflow_list")),
            reverse("workflow_login") + "?next=/exceptions/",
            fetch_redirect_response=False,
        )
        case, reply = self.create_case()
        self.assertContains(self.client.get(reply.url), "DEMO-04")
        url = reverse("workflow_review", args=[case.pk])
        submit = reverse("workflow_submit", args=[case.pk])
        self.assertEqual(self.client.post(submit).status_code, 302)
        self.assertEqual(self.client.post(submit).status_code, 302)
        intruder = actor("other-operator", workflow.OPERATOR)
        self.client.force_login(intruder)
        self.assertEqual(self.client.get(reply.url).status_code, 403)
        self.operator.groups.add(self.reviewer.groups.get())
        self.client.force_login(self.operator)
        data = {"decision": "approve", "note": "验收批准"}
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, Order.Status.PENDING)

        self.client.force_login(self.reviewer)
        with override_settings(WORKFLOW_TEST_DATABASE=False):
            self.assertEqual(self.client.post(url, data).status_code, 403)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.order.refresh_from_db()
        cancelled_at = self.order.cancelled_at
        self.assertIsNotNone(cancelled_at)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.order.refresh_from_db()
        self.assertEqual(self.order.cancelled_at, cancelled_at)
        case.refresh_from_db()
        self.assertEqual(case.status, ExceptionCase.Status.EXECUTED)
        self.assertEqual(case.reviewer, self.reviewer)
        self.assertEqual(case.review_note, "验收批准")

    def test_rejection_preserves_order(self):
        case, _ = self.create_case()
        workflow.request_review(case.pk, self.operator)
        workflow.review(case.pk, self.reviewer, "reject", "待查凭据")
        self.order.refresh_from_db()
        case.refresh_from_db()
        self.assertEqual(case.status, ExceptionCase.Status.REJECTED)
        self.assertEqual(self.order.status, Order.Status.PENDING)

    def test_stale_order_leaves_original_cancellation_timestamp(self):
        case, _ = self.create_case()
        workflow.request_review(case.pk, self.operator)
        Order.objects.filter(pk=self.order.pk).update(
            status=Order.Status.CANCELLED
        )
        result = workflow.review(
            case.pk, self.reviewer, "approve", "状态已变更"
        )
        self.assertEqual(result.status, ExceptionCase.Status.STALE)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.cancelled_at)

    def test_history_has_recommendation_and_no_review_path(self):
        with patch.object(
            analysis,
            "fetch_history",
            return_value={
                "source": "history",
                "states": ["20"],
                "invalid_amount": 0,
                "negative_amount": False,
                "missing_state": False,
                "detail_count": 1,
                "total_amount": "20.00",
                "pending": False,
            },
        ):
            case, reply = self.create_case("history", "HIST-1")
        self.assertContains(self.client.get(reply.url), "DEMO-05")
        url = reverse("workflow_submit", args=[case.pk])
        self.assertEqual(self.client.post(url).status_code, 409)
        self.client.force_login(self.reviewer)
        review = reverse("workflow_review", args=[case.pk])
        reply = self.client.post(
            review, {"decision": "approve", "note": "验收"}
        )
        self.assertEqual(reply.status_code, 403)

    def test_failure_keeps_case_and_can_retry(self):
        case = ExceptionCase.objects.create(
            source="history",
            category="amount",
            order_no="HIST-2",
            operator=self.operator,
        )
        with patch.object(
            analysis,
            "fetch_history",
            side_effect=analysis.StageError("mcp_unavailable"),
        ):
            workflow.run_analysis(case.pk, self.operator, "request-test")
        case.refresh_from_db()
        self.assertEqual(case.error, "mcp_unavailable")
        self.assertEqual(case.attempt, 1)
        self.client.force_login(self.operator)
        self.assertContains(
            self.client.get(reverse("workflow_detail", args=[case.pk])),
            "重试分析",
        )
        with patch.object(
            analysis,
            "fetch_history",
            side_effect=analysis.StageError("not_found"),
        ):
            self.client.post(reverse("workflow_retry", args=[case.pk]))
        case.refresh_from_db()
        self.assertEqual(case.error, "not_found")
        self.assertEqual(case.attempt, 2)

    def test_review_requires_csrf(self):
        case, _ = self.create_case()
        workflow.request_review(case.pk, self.operator)
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.reviewer)
        reply = client.post(
            reverse("workflow_review", args=[case.pk]),
            {
                "decision": "approve",
                "note": "没有 CSRF",
            },
        )
        self.assertEqual(reply.status_code, 403)


class WorkflowConcurrencyTest(TransactionTestCase):
    def test_concurrent_approvals_produce_one_execution(self):
        operator = actor("operator", workflow.OPERATOR)
        reviewer = actor("reviewer", workflow.REVIEWER)
        second = actor("second", workflow.REVIEWER)
        order = Order.objects.create(
            submission_token=uuid4(), total=Decimal("1")
        )
        case = ExceptionCase.objects.create(
            operator=operator,
            source="development",
            category="cancel",
            order_no=str(order.pk),
            development_order=order,
            status="awaiting",
        )
        barrier = Barrier(2)

        def approve(user):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                result = workflow.review(
                    case.pk, user, "approve", user.username
                )
                return result.reviewed_at, result.reviewer_id
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(2) as threads:
            first, repeated = threads.map(approve, [reviewer, second])
        self.assertEqual(first, repeated)
        self.assertIsNotNone(first[0])
        order.refresh_from_db()
        self.assertEqual(order.cancelled_at, first[0])


class WorkflowAnalysisTests(SimpleTestCase):
    def facts(self, **changes):
        return {
            "source": "history",
            "states": ["20"],
            "detail_count": 1,
            "invalid_amount": 0,
            "missing_state": False,
            "pending": False,
            "negative_amount": False,
            "total_amount": "12345.67",
            **changes,
        }

    def test_retrieval_covers_anomalies_and_keeps_amount_local(self):
        for change, expected in [
            ({"negative_amount": True}, "DEMO-01"),
            ({"invalid_amount": 1}, "DEMO-02"),
            ({"missing_state": True}, "DEMO-03"),
            ({"states": ["10", "20"]}, "DEMO-03"),
            ({}, "DEMO-06"),
        ]:
            with self.subTest(change=change):
                facts = self.facts(**change)
                rules = analysis.retrieve("amount", facts)
                self.assertEqual(rules[0].id, expected)
                self.assertNotIn(
                    "12345.67", json.dumps(analysis.model_evidence(facts))
                )

    def test_rule_ids_action_and_evidence_are_verified(self):
        facts = self.facts(negative_amount=True)
        rules = analysis.retrieve("amount", facts)
        evidence = analysis.model_evidence(facts)
        for bad in [
            " ",
            '{"rationale":"fake"}',
            '{"action":"request_review","rule_ids":["DEMO-01"],"evidence_ids":["E-NEGATIVE"]}',
            '{"action":"check_negative","rule_ids":["DEMO-01"],"evidence_ids":["E-DETAILS"]}',
            '{"action":"check_negative","rule_ids":["DEMO-99"],"evidence_ids":["E-NEGATIVE"]}',
        ]:
            with self.assertRaisesRegex(analysis.StageError, "model_output"):
                analysis.validate_recommendation(bad, rules, evidence)

    @override_settings(AI_API_KEY="fixture", AI_PROVIDER="deepseek")
    def test_model_unavailable_rate_limit_auth_and_timeout(self):
        options = analysis.retrieve("routine", self.facts())
        evidence = analysis.model_evidence(self.facts())
        for failure, error in [
            (httpx.Response(401), "model_auth"),
            (httpx.Response(402), "model_quota"),
            (httpx.Response(429), "model_rate"),
            (httpx.Response(503), "model_unavailable"),
            (httpx.ReadTimeout("fixture"), "timeout"),
        ]:
            upstream = AsyncMock()
            if isinstance(failure, Exception):
                upstream.post.side_effect = failure
            else:
                upstream.post.return_value = failure
            with patch.object(analysis.httpx, "AsyncClient") as client:
                client.return_value.__aenter__.return_value = upstream
                with self.assertRaisesRegex(analysis.StageError, error):
                    async_to_sync(analysis.ask_model)(
                        "routine", options, evidence
                    )
            payload = upstream.post.call_args.kwargs["json"]
            self.assertNotIn("12345.67", json.dumps(payload))

    @override_settings(
        HISTORY_MCP_TOKEN="fixture", HISTORY_MCP_URL="http://mcp/mcp"
    )
    def test_mcp_disconnect(self):
        with patch.object(analysis, "Client", side_effect=ConnectionError):
            with self.assertRaisesRegex(
                analysis.StageError, "mcp_unavailable"
            ):
                async_to_sync(analysis.fetch_history)("A1")

    def test_missing_rule_file_has_clear_error(self):
        with patch.object(analysis, "RULE_FILE", MagicMock()) as file:
            file.read_text.side_effect = OSError
            with self.assertRaisesRegex(analysis.StageError, "no_rules"):
                analysis.retrieve("routine", self.facts())
