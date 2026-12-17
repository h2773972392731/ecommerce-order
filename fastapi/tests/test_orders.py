from dataclasses import replace
from os import environ
from pathlib import Path

import pymysql
import pytest
from fastapi.testclient import TestClient
from pymysql.constants import CLIENT

from order_api.db import Settings, read_transaction
from order_api.main import create_app


FIRST_ORDER = "A0000000000001"
SECOND_ORDER = "A0000000000002"
INVALID_ORDER = "A0000000000003"


@pytest.fixture(scope="module")
def settings() -> Settings:
    host = environ["ORDER_TEST_DB_HOST"]
    if host != "192.168.0.110":
        raise RuntimeError("集成测试只能连接指定的远端 MySQL")
    password = Path(environ["ORDER_TEST_DB_PASSWORD_FILE"]).read_text()
    return Settings(
        host=host,
        port=3306,
        database="ecommerce_fastapi_test",
        user="ecommerce_fastapi_test_user",
        password=password.rstrip("\r\n"),
        require_tls=True,
    )


@pytest.fixture(scope="module")
def seeded_database(settings):
    sql = Path(__file__).with_name("fixtures.sql").read_text()
    with pymysql.connect(
        host=settings.host,
        port=settings.port,
        database=settings.database,
        user=settings.user,
        password=settings.password,
        charset="utf8mb4",
        autocommit=True,
        ssl={"check_hostname": False},
        connect_timeout=5,
        read_timeout=10,
        client_flag=CLIENT.MULTI_STATEMENTS,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT DATABASE(), CURRENT_USER()")
            schema, account = cursor.fetchone()
            if (
                schema != settings.database
                or account.split("@", 1)[0] != settings.user
            ):
                raise RuntimeError("FastAPI 测试库或账号不符合预期")
            cursor.execute("SELECT GET_LOCK('ecommerce_fastapi_test', 5)")
            if cursor.fetchone() != (1,):
                raise RuntimeError("FastAPI 测试库正在使用")
            cursor.execute("DROP TABLE IF EXISTS torderdetail")
            cursor.execute("DROP TABLE IF EXISTS vitem")
            cursor.execute(sql)
            while cursor.nextset():
                pass
            yield


@pytest.fixture(scope="module")
def client(settings, seeded_database):
    with TestClient(create_app(settings)) as session:
        yield session


def test_product_pagination_and_details(client):
    first = client.get("/products", params={"limit": 1}).json()
    second = client.get(
        "/products", params={"limit": 1, "offset": 1}
    ).json()
    assert first["has_more"] is True
    assert first["items"][0] == {
        "item_code": "SUB01",
        "subitem_code": "SUB01",
        "item_name": "不锈钢水杯%_",
        "model_code": "M1",
        "model_name": "轻便款",
        "brand": "示例品牌",
        "supplier": "示例供应商",
        "manufacturer": "示例制造商",
        "origin": "中国",
        "item_year": "2025",
    }
    assert second["has_more"] is False
    assert second["items"][0]["item_code"] == "SUB02"
    assert second["items"][0]["origin"] is None


@pytest.mark.parametrize(
    ("keyword", "expected"),
    [
        (" sub01 ", ["SUB01"]),
        ("ITEM01", []),
        ("不锈钢", ["SUB01"]),
        ("M1", ["SUB01"]),
        ("轻便款", ["SUB01"]),
        ("品牌", ["SUB01", "SUB02"]),
        ("%_", ["SUB01"]),
        ("无匹配商品", []),
    ],
)
def test_product_search(client, keyword, expected):
    result = client.get("/products", params={"q": keyword})
    assert result.status_code == 200
    assert [item["item_code"] for item in result.json()["items"]] == expected


def test_pagination_is_stable_at_equal_order_dates(client):
    first_page = client.get("/orders", params={"limit": 1}).json()
    second_page = client.get(
        "/orders", params={"limit": 1, "offset": 1}
    ).json()
    final_page = client.get("/orders", params={"limit": 1, "offset": 2}).json()

    assert first_page["items"][0]["order_no"] == SECOND_ORDER
    assert second_page["items"][0]["order_no"] == FIRST_ORDER
    assert final_page["items"][0]["order_no"] == INVALID_ORDER
    assert first_page["has_more"] and second_page["has_more"]
    assert final_page["has_more"] is False


def test_detail_groups_lines_and_keeps_stored_amounts(client):
    response = client.get(f"/orders/{FIRST_ORDER}")
    assert response.status_code == 200
    order = response.json()
    assert order["ordered_at"] == "2024-12-03 12:00:00"
    assert order["state_codes"] == ["10", "20"]
    assert order["detail_count"] == 2
    assert order["total_amount"] == "6.25"
    assert order["invalid_amount_count"] == 0
    amounts = [
        (row["detail_sequence"], row["amount"]) for row in order["lines"]
    ]
    assert amounts == [
        ("001", "8.25"), ("002", "-2")
    ]
    assert order["lines"][0]["quantity"] == 2
    assert order["lines"][0]["unit_price"] == "6"
    assert [line["item_code"] for line in order["lines"]] == ["SUB01", "SUB02"]
    assert order["lines"][0]["subitem_code"] == "SUB01"
    assert "ITEM01" not in response.text
    assert "FIXTURE" not in response.text


def test_state_filter_includes_all_lines_of_the_matching_order(client):
    page = client.get("/orders", params={"state_code": "20"}).json()
    assert len(page["items"]) == 1
    assert page["items"][0]["detail_count"] == 2
    assert page["items"][0]["total_amount"] == "6.25"

    summary = client.get("/orders/summary", params={"state_code": "10"}).json()
    assert summary == {
        "order_count": 2, "detail_count": 3, "total_amount": "13.75",
        "invalid_amount_count": 0,
    }


def test_invalid_or_missing_amount_marks_totals_unknown(client):
    detail = client.get(f"/orders/{INVALID_ORDER}").json()
    assert detail["total_amount"] is None
    assert detail["invalid_amount_count"] == 2
    assert detail["lines"][0]["quantity"] is None
    assert detail["lines"][0]["unit_price"] is None
    assert detail["lines"][0]["item_code"] is None
    assert all(line["amount"] is None for line in detail["lines"])

    assert client.get("/orders/summary").json() == {
        "order_count": 3, "detail_count": 5, "total_amount": None,
        "invalid_amount_count": 2,
    }


def test_exact_order_filter_and_empty_results(client):
    page = client.get("/orders", params={"order_no": SECOND_ORDER}).json()
    assert [order["order_no"] for order in page["items"]] == [SECOND_ORDER]
    suspicious_filter = client.get(
        "/orders", params={"order_no": "' OR 1=1 --"}
    )
    assert suspicious_filter.json()["items"] == []
    no_orders = client.get("/orders/summary", params={"state_code": "ZZ"})
    assert no_orders.json() == {
        "order_count": 0, "detail_count": 0, "total_amount": "0",
        "invalid_amount_count": 0,
    }
    assert client.get("/orders", params={"offset": 100}).json()["items"] == []


def test_not_found_validation_and_read_only_routes(client):
    assert client.get("/orders/UNKNOWN").status_code == 404
    assert client.get("/orders", params={"limit": 101}).status_code == 422
    assert client.get("/orders", params={"offset": -1}).status_code == 422
    invalid_state = client.get("/orders", params={"state_code": "bad"})
    assert invalid_state.status_code == 422
    assert client.post("/orders", json={}).status_code == 405


def test_query_connection_cannot_write(settings):
    with pytest.raises(pymysql.Error) as caught:
        with read_transaction(settings) as cursor:
            cursor.execute(
                "UPDATE torderdetail SET PROC_STATE = '99' "
                "WHERE ORDER_NO = %s",
                (FIRST_ORDER,),
            )
    assert caught.value.args[0] == 1792


def test_readiness_and_connection_failure(client, settings, caplog):
    assert client.get("/health/ready").status_code == 200
    unavailable = replace(settings, host="127.0.0.1", port=1)
    with TestClient(create_app(unavailable)) as failed_client:
        assert failed_client.get("/health/live").status_code == 200
        readiness = failed_client.get("/health/ready")
        assert readiness.status_code == 503
        assert readiness.headers["X-Request-ID"] in caplog.text
        assert "event=db_connection" in caplog.text
        assert failed_client.get("/orders").status_code == 503
