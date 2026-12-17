from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, PlainSerializer


def format_money(amount: Decimal) -> str:
    return format(amount.normalize(), "f") if amount else "0"


Money = Annotated[
    Decimal, PlainSerializer(format_money, return_type=str, when_used="json")
]


class Order(BaseModel):
    order_no: str
    ordered_at: str | None
    state_codes: list[str]
    detail_count: int
    total_amount: Money | None
    invalid_amount_count: int


class OrderLine(BaseModel):
    group_sequence: str | None
    detail_sequence: str | None
    warehouse_sequence: str | None
    item_code: str | None
    subitem_code: str | None
    quantity: int | None
    unit_price: Money | None
    amount: Money | None
    state_code: str | None


class OrderDetail(Order):
    lines: list[OrderLine]


class OrderPage(BaseModel):
    items: list[Order]
    limit: int
    offset: int
    has_more: bool


class OrderTotals(BaseModel):
    order_count: int
    detail_count: int
    total_amount: Money | None
    invalid_amount_count: int


class Product(BaseModel):
    item_code: str | None
    item_name: str | None
    subitem_code: str | None
    model_code: str | None
    model_name: str | None
    brand: str | None
    supplier: str | None
    manufacturer: str | None
    origin: str | None
    item_year: str | None


class ProductPage(BaseModel):
    items: list[Product]
    limit: int
    offset: int
    has_more: bool
