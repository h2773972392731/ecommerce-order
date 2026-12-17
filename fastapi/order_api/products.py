from pymysql.cursors import DictCursor

from .models import ProductPage


def list_products(
    cursor: DictCursor, keyword: str | None, limit: int, offset: int
) -> ProductPage:
    query = """
        SELECT TRIM(SITEM_CODE) AS item_code, ITEM_NAME AS item_name,
               TRIM(SITEM_CODE) AS subitem_code, MODEL_ITEM AS model_code,
               MODEL_ITEM_NAME AS model_name, BRAND_NAME AS brand,
               VEN_NAME AS supplier, MAKECO_NAME AS manufacturer,
               ORIGIN_NAME AS origin, ITEM_YEAR AS item_year
        FROM vitem
        WHERE NULLIF(TRIM(SITEM_CODE), '') IS NOT NULL
    """
    parameters = []
    if keyword:
        # 按字面匹配关键词，百分号和下划线也作为普通字符。
        query += """
            AND (LOCATE(%s, SITEM_CODE) > 0 OR LOCATE(%s, ITEM_NAME) > 0
                 OR LOCATE(%s, MODEL_ITEM) > 0
                 OR LOCATE(%s, MODEL_ITEM_NAME) > 0
                 OR LOCATE(%s, BRAND_NAME) > 0)
        """
        parameters = [keyword] * 5
    query += " ORDER BY SITEM_CODE, ITEM_NAME LIMIT %s OFFSET %s"
    cursor.execute(query, (*parameters, limit + 1, offset))
    rows = cursor.fetchall()
    return ProductPage(
        items=rows[:limit],
        limit=limit,
        offset=offset,
        has_more=len(rows) > limit,
    )
