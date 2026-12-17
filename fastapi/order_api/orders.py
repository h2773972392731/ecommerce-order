import json

from pymysql.cursors import DictCursor

from .models import Order, OrderDetail, OrderLine, OrderPage, OrderTotals

# 字符型金额最多 7 位，保留全部可能的小数位，只转换合法数值。
MONEY_PATTERN = r"^-?[0-9]+([.][0-9]+)?$"
ORDER_SOURCE = """
    SELECT ORDER_NO AS order_no,
           NULLIF(TRIM(ORDER_DATE), '') AS ordered_at,
           NULLIF(TRIM(PROC_STATE), '') AS state_code,
           CASE WHEN REGEXP_LIKE(TRIM(ORDER_AMT), %s, 'c')
                THEN CAST(TRIM(ORDER_AMT) AS DECIMAL(16, 6)) END AS amount
    FROM torderdetail
    WHERE NULLIF(TRIM(ORDER_NO), '') IS NOT NULL
"""
ORDER_ROLLUP = """
    SELECT order_no, MIN(ordered_at) AS ordered_at, COUNT(*) AS detail_count,
           JSON_ARRAYAGG(state_code) AS state_codes,
           COUNT(*) - COUNT(amount) AS invalid_amount_count,
           CASE WHEN COUNT(*) = COUNT(amount)
                THEN SUM(amount) END AS total_amount
    FROM source_rows
    GROUP BY order_no
"""
LINE_QUERY = """
    SELECT ORDER_G_SEQ AS group_sequence, ORDER_D_SEQ AS detail_sequence,
           ORDER_W_SEQ AS warehouse_sequence,
           TRIM(catalog.SITEM_CODE) AS item_code,
           TRIM(catalog.SITEM_CODE) AS subitem_code,
           CASE WHEN REGEXP_LIKE(TRIM(ORDER_QTY), '^-?[0-9]+$', 'c')
                THEN CAST(TRIM(ORDER_QTY) AS SIGNED) END AS quantity,
           CASE WHEN REGEXP_LIKE(TRIM(SALE_PRICE), %s, 'c')
                THEN CAST(TRIM(SALE_PRICE) AS DECIMAL(16, 6))
           END AS unit_price,
           CASE WHEN REGEXP_LIKE(TRIM(ORDER_AMT), %s, 'c')
                THEN CAST(TRIM(ORDER_AMT) AS DECIMAL(16, 6)) END AS amount,
           NULLIF(TRIM(PROC_STATE), '') AS state_code
    FROM torderdetail AS detail
    LEFT JOIN (
        SELECT DISTINCT TRIM(SITEM_CODE) AS SITEM_CODE
        FROM vitem
        WHERE NULLIF(TRIM(SITEM_CODE), '') IS NOT NULL
    ) AS catalog ON catalog.SITEM_CODE = TRIM(detail.SITEM_CODE)
    WHERE ORDER_NO = %s
    ORDER BY ORDER_G_SEQ, ORDER_D_SEQ, ORDER_W_SEQ, detail.SITEM_CODE
"""
REQUIRED_COLUMNS = """
    SELECT ORDER_NO, ORDER_DATE, PROC_STATE, ORDER_G_SEQ, ORDER_D_SEQ,
           ORDER_W_SEQ, SITEM_CODE, ORDER_QTY, SALE_PRICE, ORDER_AMT
    FROM torderdetail
    LIMIT 0
"""


def _rollup_query(
    order_no: str | None, state_code: str | None
) -> tuple[str, list[str]]:
    source = ORDER_SOURCE
    rollup = ORDER_ROLLUP
    parameters = [MONEY_PATTERN]
    if order_no is not None:
        source += " AND ORDER_NO = %s"
        parameters.append(order_no)
    if state_code is not None:
        # 聚合后筛选订单，让匹配订单的所有明细都参与汇总。
        rollup += (
            " HAVING MAX(CASE WHEN state_code = %s THEN 1 ELSE 0 END) = 1"
        )
        parameters.append(state_code)
    query = f"WITH source_rows AS ({source}), order_groups AS ({rollup})"
    return query, parameters


def _order_from_row(row: dict) -> Order:
    state_codes = json.loads(row["state_codes"])
    row["state_codes"] = sorted(
        {code for code in state_codes if code is not None}
    )
    return Order.model_validate(row)


def list_orders(
    cursor: DictCursor,
    order_no: str | None,
    state_code: str | None,
    limit: int,
    offset: int,
) -> OrderPage:
    rollup, parameters = _rollup_query(order_no, state_code)
    cursor.execute(
        rollup + """
        SELECT order_no, ordered_at, state_codes, detail_count,
               total_amount, invalid_amount_count
        FROM order_groups
        ORDER BY ordered_at DESC, order_no DESC
        LIMIT %s OFFSET %s
        """,
        (*parameters, limit + 1, offset),
    )
    rows = cursor.fetchall()
    return OrderPage(
        items=[_order_from_row(row) for row in rows[:limit]],
        limit=limit,
        offset=offset,
        has_more=len(rows) > limit,
    )


def summarize_orders(
    cursor: DictCursor, order_no: str | None, state_code: str | None
) -> OrderTotals:
    rollup, parameters = _rollup_query(order_no, state_code)
    cursor.execute(
        rollup + """
        SELECT COUNT(*) AS order_count,
               COALESCE(SUM(detail_count), 0) AS detail_count,
               COALESCE(SUM(invalid_amount_count), 0) AS invalid_amount_count,
               CASE WHEN COALESCE(SUM(invalid_amount_count), 0) = 0
                    THEN COALESCE(SUM(total_amount), 0) END AS total_amount
        FROM order_groups
        """,
        parameters,
    )
    return OrderTotals.model_validate(cursor.fetchone())


def get_order(cursor: DictCursor, order_no: str) -> OrderDetail | None:
    rollup, parameters = _rollup_query(order_no, None)
    cursor.execute(
        rollup + """
        SELECT order_no, ordered_at, state_codes, detail_count,
               total_amount, invalid_amount_count
        FROM order_groups
        """,
        parameters,
    )
    row = cursor.fetchone()
    if row is None:
        return None
    order = _order_from_row(row)
    cursor.execute(LINE_QUERY, (MONEY_PATTERN, MONEY_PATTERN, order_no))
    return OrderDetail(
        **order.model_dump(mode="python"),
        lines=[OrderLine.model_validate(line) for line in cursor.fetchall()],
    )
