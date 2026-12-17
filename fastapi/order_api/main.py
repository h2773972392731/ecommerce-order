import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter
from typing import Annotated
from uuid import uuid4

import pymysql
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.responses import JSONResponse

from . import orders, products
from .db import Settings, read_transaction
from .models import OrderDetail, OrderPage, OrderTotals, ProductPage

LOGGER = logging.getLogger("uvicorn.error.orders")
DB_FAILURES = {
    1040: "db_capacity",
    1044: "db_auth",
    1045: "db_auth",
    1049: "db_schema",
    1054: "db_schema",
    1142: "db_auth",
    1143: "db_auth",
    1146: "db_schema",
    1205: "db_timeout",
    1226: "db_capacity",
    2002: "db_connection",
    2003: "db_connection",
    2006: "db_connection",
    2013: "db_connection",
    2055: "db_connection",
}


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


Database = Annotated[Settings, Depends(get_settings)]
OrderFilter = Annotated[str | None, Query(min_length=1, max_length=14)]
StateFilter = Annotated[str | None, Query(min_length=1, max_length=2)]


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.settings = settings or Settings.from_environment()
        yield

    application = FastAPI(
        title="电商订单查询 API", version="1.0.0", lifespan=lifespan
    )

    @application.middleware("http")
    async def request_log(request: Request, call_next):
        request_id = uuid4().hex
        request.state.request_id = request_id
        started = perf_counter()
        try:
            response = await call_next(request)
        except Exception as error:
            LOGGER.error(
                "event=internal_error request_id=%s type=%s",
                request_id,
                type(error).__name__,
            )
            response = JSONResponse(
                {"detail": "服务内部错误"}, status_code=500
            )
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        LOGGER.info(
            "event=http_request request_id=%s method=%s path=%s status=%s "
            "elapsed_ms=%.2f",
            request_id,
            request.method,
            getattr(route, "path", "<unmatched>"),
            response.status_code,
            (perf_counter() - started) * 1000,
        )
        return response

    @application.exception_handler(pymysql.Error)
    async def database_error(
        request: Request, error: pymysql.Error
    ) -> JSONResponse:
        first_arg = error.args[0] if error.args else None
        code = first_arg if isinstance(first_arg, int) else None
        category = DB_FAILURES.get(code, "db_query_error")
        LOGGER.error(
            "event=%s request_id=%s mysql_errno=%s",
            category,
            request.state.request_id,
            code,
        )
        if code in DB_FAILURES or request.url.path == "/health/ready":
            return JSONResponse({"detail": "数据库暂不可用"}, status_code=503)
        return JSONResponse({"detail": "数据库查询失败"}, status_code=500)

    @application.get("/health/live", tags=["健康检查"])
    def live() -> dict[str, str]:
        return {"status": "alive"}

    @application.get("/health/ready", tags=["健康检查"])
    def ready(database: Database) -> dict[str, str]:
        with read_transaction(database) as cursor:
            cursor.execute(orders.REQUIRED_COLUMNS)
            cursor.execute("SELECT SITEM_CODE FROM vitem LIMIT 0")
        return {"status": "ready"}

    @application.get("/products", tags=["商品"])
    def list_products(
        database: Database,
        q: Annotated[str | None, Query(max_length=68)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    ) -> ProductPage:
        with read_transaction(database) as cursor:
            return products.list_products(
                cursor, q.strip() if q else None, limit, offset
            )

    @application.get("/orders", tags=["订单"])
    def list_orders(
        database: Database,
        order_no: OrderFilter = None,
        state_code: StateFilter = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    ) -> OrderPage:
        with read_transaction(database) as cursor:
            return orders.list_orders(
                cursor, order_no, state_code, limit, offset
            )

    @application.get("/orders/summary", tags=["订单"])
    def summarize_orders(
        database: Database,
        order_no: OrderFilter = None,
        state_code: StateFilter = None,
    ) -> OrderTotals:
        with read_transaction(database) as cursor:
            return orders.summarize_orders(cursor, order_no, state_code)

    @application.get("/orders/{order_no}", tags=["订单"])
    def get_order(
        database: Database,
        order_no: Annotated[str, Path(min_length=1, max_length=14)],
    ) -> OrderDetail:
        with read_transaction(database) as cursor:
            order = orders.get_order(cursor, order_no)
        if order is None:
            raise HTTPException(status_code=404, detail="订单不存在")
        return order

    return application


app = create_app()
