import argparse
import json
from decimal import Decimal
from http.client import HTTPException
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import urlopen


def get(base_url, path, status=200):
    try:
        response = urlopen(base_url + path, timeout=8)
    except HTTPError as error:
        response = error
    with response:
        assert response.status == status, (path.split("?")[0], response.status)
        request_id = response.headers.get("X-Request-ID")
        assert request_id, "响应缺少请求 ID"
        body = response.read()
        if response.headers.get_content_type() == "application/json":
            body = json.loads(body)
        return body, request_id


def wait_for_live(base_url):
    deadline = monotonic() + 12
    while True:
        try:
            payload, _ = get(base_url, "/health/live")
            assert payload == {"status": "alive"}
            return
        except (URLError, OSError, HTTPException):
            if monotonic() >= deadline:
                raise
            sleep(0.25)


def check_available(base_url, state_code, expected):
    assert get(base_url, "/health/ready")[0] == {"status": "ready"}
    spec, _ = get(base_url, "/openapi.json")
    documented_paths = {"/orders", "/orders/{order_no}", "/orders/summary"}
    assert documented_paths <= spec["paths"].keys()
    assert b"SwaggerUIBundle" in get(base_url, "/docs")[0]

    query = urlencode({"limit": 1, "state_code": state_code})
    page, _ = get(base_url, f"/orders?{query}")
    assert len(page["items"]) == 1
    first = page["items"][0]
    assert state_code in first["state_codes"]
    path = "/orders/" + quote(first["order_no"], safe="")
    detail, _ = get(base_url, path)
    assert all(detail[key] == value for key, value in first.items())
    assert len(detail["lines"]) == first["detail_count"]
    if detail["total_amount"] is not None:
        line_total = sum(Decimal(line["amount"]) for line in detail["lines"])
        assert line_total == Decimal(detail["total_amount"])

    summary, _ = get(base_url, "/orders/summary")
    if expected:
        orders, lines, amount = expected
        assert summary["order_count"] == int(orders)
        assert summary["detail_count"] == int(lines)
        assert Decimal(summary["total_amount"]) == Decimal(amount)
    print(json.dumps(summary, ensure_ascii=False))
    print("存活、就绪、Swagger 文档、订单列表、详情和汇总检查通过")


def main():
    parser = argparse.ArgumentParser(description="验证已启动的订单 API")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--state-code", default="20")
    parser.add_argument("--db-down", action="store_true")
    parser.add_argument(
        "--expected", nargs=3, metavar=("订单数", "明细数", "总金额")
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    wait_for_live(base_url)
    if args.db_down:
        readiness, request_id = get(base_url, "/health/ready", 503)
        assert readiness == {"detail": "数据库暂不可用"}
        get(base_url, "/orders/summary", 503)
        print(f"数据库故障检查通过，readiness request_id={request_id}")
    else:
        check_available(base_url, args.state_code, args.expected)


if __name__ == "__main__":
    main()
