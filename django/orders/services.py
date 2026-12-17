from decimal import Decimal

from django.db import transaction

from .models import Order, OrderLine


class SubmissionConflict(Exception):
    """当前提交标记已经用于不同明细。"""


@transaction.atomic
def create_order(submission_token, lines):
    lines = [
        {"item_name": "", "catalog_verified": False, **line} for line in lines
    ]
    total = sum(
        (line["unit_price"] * line["quantity"] for line in lines),
        Decimal("0"),
    )
    order, created = Order.objects.get_or_create(
        submission_token=submission_token, defaults={"total": total}
    )
    if created:
        OrderLine.objects.bulk_create(
            [OrderLine(order=order, **line) for line in lines]
        )
    else:
        saved = order.lines.values(
            "sku", "item_name", "quantity", "unit_price", "catalog_verified"
        )
        if list(saved) != lines:
            raise SubmissionConflict
    return order
