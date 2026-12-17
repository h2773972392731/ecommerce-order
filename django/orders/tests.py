import json
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import httpx2 as httpx
from django.core import signing
from django.db import IntegrityError, close_old_connections, connections
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase
from django.test import override_settings
from django.urls import reverse

from .forms import CATALOG_SELECTION_SALT
from .integrations import TOOL_NAME
from .models import Order, OrderLine
from .services import create_order


def order_form(token):
    return {
        "submission_token": token,
        "lines-TOTAL_FORMS": "2",
        "lines-INITIAL_FORMS": "0",
        "lines-0-sku": "DEMO-A",
        "lines-0-catalog_selection": signing.dumps(
            ("DEMO-A", "商品甲"), salt=CATALOG_SELECTION_SALT
        ),
        "lines-0-quantity": "3",
        "lines-0-unit_price": "0.10",
        "lines-1-sku": "DEMO-B",
        "lines-1-catalog_selection": signing.dumps(
            ("DEMO-B", "商品乙"), salt=CATALOG_SELECTION_SALT
        ),
        "lines-1-quantity": "2",
        "lines-1-unit_price": "6.25",
    }


class OrderTests(TestCase):
    def test_create_query_detail_and_legacy_cancel_redirect(self):
        response = self.client.post(
            reverse("order_create"), order_form(uuid4())
        )
        order = Order.objects.get()
        self.assertRedirects(
            response, reverse("order_detail", args=[order.pk])
        )
        self.assertEqual(order.total, Decimal("12.80"))
        self.assertEqual(order.lines.count(), 2)
        self.assertContains(self.client.get(response.url), "DEMO-A")
        pending = self.client.get(
            reverse("orders"), {"order_no": order.pk, "status": "pending"}
        )
        self.assertContains(pending, str(order.pk))

        cancel_url = reverse("order_cancel", args=[order.pk])
        self.assertEqual(self.client.get(cancel_url).status_code, 405)
        old_cancel = self.client.post(cancel_url)
        self.assertEqual(old_cancel.status_code, 303)
        self.assertEqual(
            old_cancel.url,
            reverse("workflow_list") + f"?development_order={order.pk}",
        )
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.PENDING)
        self.assertIsNone(order.cancelled_at)
        self.assertEqual(order.lines.count(), 2)
        self.assertEqual(
            self.client.get(
                reverse("order_detail", args=[uuid4()])
            ).status_code,
            404,
        )

    def test_repeated_submission_and_different_payload(self):
        data = order_form(uuid4())
        first = self.client.post(reverse("order_create"), data)
        repeated = self.client.post(reverse("order_create"), data)
        self.assertEqual(first.url, repeated.url)
        data["lines-1-quantity"] = "4"
        conflict = self.client.post(reverse("order_create"), data)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderLine.objects.count(), 2)

    def test_catalog_selection_saves_name_with_manual_quantity_and_price(self):
        upstream = response(200, {
            "items": [{"item_code": "CUP-1", "item_name": "旅行水杯"}],
            "has_more": False,
        })
        with patch(
            "orders.integrations.httpx.request", return_value=upstream
        ) as call:
            results = self.client.get(
                reverse("product_options"), {"q": "水杯"}
            )
        choice = results.json()["items"][0]
        self.assertEqual(call.call_args.kwargs["params"]["q"], "水杯")
        self.assertEqual(
            (choice["sku"], choice["name"]), ("CUP-1", "旅行水杯")
        )

        data = order_form(uuid4())
        data["lines-0-sku"] = "CUP-1"
        data["lines-0-catalog_selection"] = choice["selection"]
        data["lines-0-item_name"] = "客户端伪造名称"
        url = reverse("order_create")

        data["lines-0-quantity"] = "0"
        invalid = self.client.post(url, data)
        self.assertContains(invalid, 'value="旅行水杯"', status_code=400)

        data["lines-0-quantity"] = "3"
        data["lines-0-sku"] = "CUP-2"
        self.assertContains(
            self.client.post(url, data), "商品编码已更改", status_code=400
        )
        data["lines-0-sku"] = "CUP-1"
        data["lines-0-catalog_selection"] = signing.dumps(
            ("CUP-1", "旧编码商品"), salt="orders.catalog-selection"
        )
        self.assertContains(
            self.client.post(url, data), "商品选择无效", status_code=400
        )
        self.assertFalse(Order.objects.exists())

        data["lines-0-catalog_selection"] = choice["selection"]
        created = self.client.post(url, data)
        order = Order.objects.get()
        self.assertRedirects(created, reverse("order_detail", args=[order.pk]))
        line = order.lines.get(sku="CUP-1")
        self.assertTrue(line.catalog_verified)
        self.assertEqual(line.item_name, "旅行水杯")
        self.assertEqual(line.quantity, 3)
        self.assertEqual(line.unit_price, Decimal("0.10"))
        self.assertEqual(order.total, Decimal("12.80"))
        self.assertContains(self.client.get(created.url), "旅行水杯")
        self.assertEqual(self.client.post(url, data).url, created.url)

    def test_unverified_code_is_rejected_and_legacy_code_is_hidden(self):
        token = uuid4()
        data = order_form(token)
        data.pop("lines-0-catalog_selection")
        result = self.client.post(reverse("order_create"), data)
        self.assertContains(result, "请从商品库选择商品", status_code=400)
        self.assertFalse(Order.objects.exists())

        old = create_order(token, [
            {"sku": "OLD-CODE", "quantity": 1, "unit_price": Decimal("1")}
        ])
        detail = self.client.get(reverse("order_detail", args=[old.pk]))
        self.assertContains(detail, "未匹配")
        self.assertNotContains(detail, "OLD-CODE")
        self.assertEqual(old.lines.get().sku, "OLD-CODE")

    def test_failed_line_write_rolls_back_order_and_can_retry(self):
        lines = [{"sku": "ABC", "quantity": 1, "unit_price": Decimal("1.20")}]
        token = uuid4()
        with patch(
            "orders.services.OrderLine.objects.bulk_create",
            side_effect=IntegrityError,
        ):
            with self.assertRaises(IntegrityError):
                create_order(token, lines)
        self.assertFalse(Order.objects.filter(submission_token=token).exists())
        self.assertEqual(create_order(token, lines).lines.count(), 1)

    def test_validation_and_csrf(self):
        client = Client(enforce_csrf_checks=True)
        url = reverse("order_create")
        data = order_form(uuid4())
        self.assertEqual(client.post(url, data).status_code, 403)
        client.get(url)
        headers = {"HTTP_X_CSRFTOKEN": client.cookies["csrftoken"].value}
        data["lines-0-quantity"] = "0"
        self.assertEqual(client.post(url, data, **headers).status_code, 400)
        self.assertFalse(Order.objects.exists())


class ConcurrentOrderTest(TransactionTestCase):
    def test_two_workers_with_same_token_create_one_order(self):
        token = uuid4()
        barrier = Barrier(2, timeout=5)

        def submit():
            close_old_connections()
            try:
                barrier.wait()
                return create_order(
                    token,
                    [
                        {
                            "sku": "CONCURRENT",
                            "quantity": 1,
                            "unit_price": Decimal("0.70"),
                        }
                    ],
                ).pk
            finally:
                connections["default"].close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = executor.map(lambda _: submit(), range(2))
        self.assertEqual(first, second)
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderLine.objects.count(), 1)


def response(status, payload):
    return httpx.Response(
        status,
        json=payload,
        request=httpx.Request("GET", "https://example.test"),
    )


def tool_call(arguments, name=TOOL_NAME):
    return response(
        200,
        {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(arguments),
                                },
                            }
                        ]
                    }
                }
            ]
        },
    )


TOTALS = {
    "order_count": 3,
    "detail_count": 5,
    "total_amount": "13.75",
    "invalid_amount_count": 0,
}
QUESTION = "状态码 20 的历史订单有多少，合计金额是多少？"


@override_settings(AI_API_KEY="fixture-key")
class AssistantTests(SimpleTestCase):
    def test_model_request_calls_existing_summary_and_renders_actual_filters(
        self,
    ):
        responses = [tool_call({"state_code": "20"}), response(200, TOTALS)]
        with patch(
            "orders.integrations.httpx.request", side_effect=responses
        ) as call:
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(result, "状态码 20")
        self.assertContains(result, "13.75")
        self.assertContains(result, "GET /orders/summary")
        model, summary = call.call_args_list
        self.assertEqual(
            model.args, ("POST", "https://api.openai.com/v1/chat/completions")
        )
        self.assertEqual(model.kwargs["json"]["model"], "gpt-5.4-mini")
        self.assertEqual(
            summary.args, ("GET", "http://api:8000/orders/summary")
        )
        self.assertEqual(summary.kwargs["params"], {"state_code": "20"})
        self.assertNotIn("Authorization", summary.kwargs["headers"])

    @override_settings(
        AI_PROVIDER="deepseek",
        AI_PROVIDER_NAME="DeepSeek",
        AI_BASE_URL="https://api.deepseek.com",
        AI_MODEL="deepseek-flash",
    )
    def test_deepseek_tool_call_uses_its_chat_parameters(self):
        responses = [tool_call({"state_code": "20"}), response(200, TOTALS)]
        with patch(
            "orders.integrations.httpx.request", side_effect=responses
        ) as call:
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(result, "状态码 20")
        model, summary = call.call_args_list
        self.assertEqual(
            model.args, ("POST", "https://api.deepseek.com/chat/completions")
        )
        self.assertEqual(
            model.kwargs["headers"]["Authorization"], "Bearer fixture-key"
        )
        payload = model.kwargs["json"]
        self.assertEqual(payload["model"], "deepseek-flash")
        self.assertEqual(payload["thinking"], {"type": "disabled"})
        self.assertEqual(payload["max_tokens"], 300)
        self.assertNotIn("max_completion_tokens", payload)
        self.assertNotIn("store", payload)
        self.assertNotIn("parallel_tool_calls", payload)
        self.assertEqual(summary.kwargs["params"], {"state_code": "20"})
        self.assertNotIn("Authorization", summary.kwargs["headers"])

    def test_zero_matches_are_displayed_as_zero(self):
        zero = dict(TOTALS, order_count=0, detail_count=0, total_amount="0")
        with patch(
            "orders.integrations.httpx.request",
            side_effect=[
                tool_call({"order_no": "TEST-NO-ORDER"}),
                response(200, zero),
            ],
        ):
            result = self.client.post(
                reverse("assistant"),
                {"question": "订单号 TEST-NO-ORDER 有多少明细？"},
            )
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.context["summary"], zero)

    def test_unsupported_date_or_named_status_skips_upstreams(self):
        with patch("orders.integrations.httpx.request") as call:
            for question in [
                "昨天有多少历史订单？",
                "已发货的历史订单有多少？",
            ]:
                result = self.client.post(
                    reverse("assistant"), {"question": question}
                )
                self.assertContains(
                    result, "日期范围和状态名称", status_code=422
                )
            call.assert_not_called()

    def test_invalid_tool_or_invented_filter_cannot_query_history(self):
        bad_calls = [
            tool_call({"state_code": "40"}),
            tool_call({"date": "2026-12-15"}),
            tool_call({}, name="cancel_order"),
            tool_call({}),
        ]
        for model_reply in bad_calls:
            with patch(
                "orders.integrations.httpx.request", return_value=model_reply
            ) as call:
                result = self.client.post(
                    reverse("assistant"), {"question": QUESTION}
                )
            self.assertEqual(result.status_code, 422)
            self.assertEqual(call.call_count, 1)

    def test_timeout_upstream_failure_and_request_id(self):
        with patch(
            "orders.integrations.httpx.request",
            side_effect=httpx.ReadTimeout("slow"),
        ):
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(result, "OpenAI 暂时无法处理", status_code=503)

        with patch(
            "orders.integrations.httpx.request",
            side_effect=[
                tool_call({"state_code": "20"}),
                response(503, {}),
            ],
        ), self.assertLogs("orders", level="WARNING") as logs:
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(
            result, "历史订单汇总服务暂不可用", status_code=503
        )
        self.assertIn(result.headers["X-Request-ID"], " ".join(logs.output))
        self.assertIn("component=legacy_api", " ".join(logs.output))

    def test_tool_cannot_drop_an_explicit_filter(self):
        with patch(
            "orders.integrations.httpx.request",
            return_value=tool_call({"state_code": "20"}),
        ) as call:
            result = self.client.post(
                reverse("assistant"),
                {
                    "question": "查订单号 HIST-01、状态码 20 的历史订单",
                },
            )
        self.assertEqual(result.status_code, 422)
        self.assertEqual(call.call_count, 1)

    @override_settings(AI_PROVIDER="deepseek", AI_PROVIDER_NAME="DeepSeek")
    def test_provider_authentication_error_is_shown(self):
        with patch(
            "orders.integrations.httpx.request",
            return_value=response(
                401, {"error": {"type": "authentication_error"}}
            ),
        ) as call:
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(
            result, "DeepSeek 未接受当前 API Key", status_code=503
        )
        call.assert_called_once()

    @override_settings(AI_API_KEY="")
    def test_missing_key_is_reported_without_a_provider_request(self):
        with patch("orders.integrations.httpx.request") as call:
            result = self.client.post(
                reverse("assistant"), {"question": QUESTION}
            )
        self.assertContains(result, "配置 OpenAI API Key", status_code=503)
        call.assert_not_called()

    def test_history_list_and_detail_use_existing_read_endpoints(self):
        row = {
            "order_no": "HIST-01",
            "ordered_at": "2020-01-01",
            "state_codes": ["20"],
            "detail_count": 1,
            "total_amount": "9.8",
        }
        history = response(200, {"items": [row], "has_more": False})
        detail = response(200, {**row, "lines": [{"item_code": "HIST-SKU"}]})
        with patch(
            "orders.integrations.httpx.request", side_effect=[history, detail]
        ) as call:
            listed = self.client.get(reverse("history"), {"state_code": "20"})
            viewed = self.client.get(
                reverse("history_detail", args=[row["order_no"]])
            )
        self.assertContains(listed, "HIST-01")
        self.assertContains(viewed, "HIST-SKU")
        self.assertEqual(
            call.call_args_list[0].kwargs["params"]["state_code"], "20"
        )
        self.assertEqual(call.call_args_list[1].args[0], "GET")


class ProductQueryTests(SimpleTestCase):
    def test_order_picker_search_handles_unavailable_catalog(self):
        with patch(
            "orders.integrations.httpx.request", return_value=response(503, {})
        ) as call:
            url = reverse("product_options")
            empty = self.client.get(url, {"q": " "})
            self.assertEqual(empty.json(), {"items": [], "has_more": False})
            call.assert_not_called()
            failure = self.client.get(url, {"q": "未知"})
        self.assertEqual(failure.status_code, 503)
        self.assertIn("商品查询暂不可用", failure.json()["detail"])

    def test_search_renders_product_and_preserves_keyword_in_pager(self):
        upstream = response(200, {
            "items": [{
                "item_code": "CUP-1",
                "item_name": "旅行水杯",
                "model_name": "轻便款",
            }],
            "has_more": True,
        })
        with patch(
            "orders.integrations.httpx.request", return_value=upstream
        ) as call:
            result = self.client.get(
                reverse("products"), {"q": " cup ", "page": 2}
            )
        self.assertContains(result, "旅行水杯")
        self.assertContains(result, "轻便款")
        self.assertContains(result, 'href="?q=cup&amp;page=3"')
        self.assertEqual(call.call_args.args, ("GET", "http://api:8000/products"))
        self.assertEqual(
            call.call_args.kwargs["params"],
            {"q": "cup", "limit": 20, "offset": 20},
        )

    def test_empty_results_and_upstream_failure(self):
        empty = response(200, {"items": [], "has_more": False})
        unavailable = response(503, {})
        with patch(
            "orders.integrations.httpx.request",
            side_effect=[empty, unavailable],
        ):
            result = self.client.get(reverse("products"), {"q": "unknown"})
            failure = self.client.get(reverse("products"))
        self.assertContains(result, "没有匹配的商品")
        self.assertContains(failure, "商品查询暂不可用", status_code=503)

    def test_invalid_page_does_not_call_upstream(self):
        with patch("orders.integrations.httpx.request") as call:
            result = self.client.get(reverse("products"), {"page": 0})
        self.assertContains(result, "页码无效", status_code=400)
        call.assert_not_called()
