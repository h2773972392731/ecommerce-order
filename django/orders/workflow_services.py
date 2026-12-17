import logging
from datetime import timedelta

from asgiref.sync import async_to_sync
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import connection, transaction
from django.utils import timezone

from .models import ExceptionCase, Order
from .workflow_analysis import analyze

logger = logging.getLogger("orders")
OPERATOR = "order_operator"
REVIEWER = "order_reviewer"
Status = ExceptionCase.Status


class WorkflowConflict(Exception):
    pass


def has_role(user, role):
    return (
        user.is_authenticated
        and user.is_active
        and user.groups.filter(name=role).exists()
    )


def require_role(user, role):
    if not has_role(user, role):
        raise PermissionDenied


@transaction.atomic
def begin_analysis(case_id, operator):
    require_role(operator, OPERATOR)
    case = ExceptionCase.objects.select_for_update().get(pk=case_id)
    if case.operator_id != operator.pk:
        raise PermissionDenied
    # 进程中断后可以重试，旧请求只能更新自己的尝试。
    expired = (
        case.status == Status.ANALYZING
        and case.analysis_started_at < timezone.now() - timedelta(seconds=40)
    )
    if case.status not in (Status.NEW, Status.FAILED) and not expired:
        return None
    case.status = Status.ANALYZING
    case.analysis_started_at = timezone.now()
    case.attempt += 1
    case.save(update_fields=["status", "analysis_started_at", "attempt"])
    return case


def run_analysis(case_id, operator, request_id):
    case = begin_analysis(case_id, operator)
    if case is None:
        return
    order = None
    facts = None
    try:
        if case.source == ExceptionCase.Source.DEVELOPMENT:
            order = Order.objects.filter(pk=case.order_no).first()
            if order:
                facts = {
                    "source": "development",
                    "states": [order.status],
                    "detail_count": order.lines.count(),
                    "invalid_amount": 0,
                    "negative_amount": order.lines.filter(
                        unit_price__lt=0
                    ).exists(),
                    "missing_state": False,
                    "total_amount": str(order.total),
                    "pending": order.status == Order.Status.PENDING,
                }
        if case.source == ExceptionCase.Source.DEVELOPMENT and order is None:
            snapshot, timings, error = {}, {}, "not_found"
        else:
            snapshot, timings, error = async_to_sync(analyze)(
                case, facts, request_id
            )
    except Exception as failure:
        logger.error(
            "event=workflow_error request_id=%s type=%s",
            request_id,
            type(failure).__name__,
        )
        snapshot, timings, error = {}, {}, "internal"
    ExceptionCase.objects.filter(
        pk=case.pk, attempt=case.attempt, status=Status.ANALYZING
    ).update(
        status=Status.FAILED if error else Status.SUGGESTED,
        error=error,
        analysis=snapshot,
        timings=timings,
        development_order=order,
    )


def can_submit(case):
    return (
        case.source == ExceptionCase.Source.DEVELOPMENT
        and case.category == ExceptionCase.Category.CANCEL
        and case.status == Status.SUGGESTED
        and case.development_order_id is not None
        and case.analysis.get("recommendation", {}).get("action")
        == "request_review"
    )


@transaction.atomic
def request_review(case_id, operator):
    require_role(operator, OPERATOR)
    case = ExceptionCase.objects.select_for_update().get(pk=case_id)
    if case.operator_id != operator.pk:
        raise PermissionDenied
    if case.status == Status.AWAITING:
        return case
    if not can_submit(case):
        raise WorkflowConflict("当前工单不能提交取消复核。")
    order = Order.objects.select_for_update().get(pk=case.development_order_id)
    if order.status != Order.Status.PENDING:
        raise WorkflowConflict("订单状态已变化，请重新核对。")
    if ExceptionCase.objects.filter(
        development_order=order, status=Status.AWAITING
    ).exists():
        raise WorkflowConflict("该订单已有待复核的取消申请。")
    case.status = Status.AWAITING
    case.submitted_at = timezone.now()
    case.save(update_fields=["status", "submitted_at"])
    return case


def ensure_development_database():
    expected = ("ecommerce_order_dev", "ecommerce_order_app")
    if settings.WORKFLOW_TEST_DATABASE:
        expected = ("ecommerce_django_test", "ecommerce_django_test_user")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT DATABASE(), SUBSTRING_INDEX(CURRENT_USER(), '@', 1)"
        )
        database, account = cursor.fetchone()
    if (database, account) != expected or connection.settings_dict[
        "HOST"
    ] != "192.168.0.110":
        raise PermissionDenied("取消操作只能在已授权的开发环境执行。")


@transaction.atomic
def review(case_id, reviewer, decision, note):
    require_role(reviewer, REVIEWER)
    case = ExceptionCase.objects.select_for_update().get(pk=case_id)
    if (
        case.operator_id == reviewer.pk
        or case.source != ExceptionCase.Source.DEVELOPMENT
    ):
        raise PermissionDenied
    if case.status in (Status.REJECTED, Status.EXECUTED, Status.STALE):
        return case
    if case.status != Status.AWAITING or not case.development_order_id:
        raise WorkflowConflict("工单尚未进入人工复核。")
    if decision not in {"approve", "reject"} or not note.strip():
        raise WorkflowConflict("请选择复核结论并填写复核意见。")

    ensure_development_database()
    order = Order.objects.select_for_update().get(pk=case.development_order_id)
    when = timezone.now()
    if decision == "reject":
        case.status = Status.REJECTED
    elif order.status != Order.Status.PENDING:
        case.status = Status.STALE
    else:
        order.status = Order.Status.CANCELLED
        order.cancelled_at = when
        order.save(update_fields=["status", "cancelled_at"])
        case.status = Status.EXECUTED
    case.reviewer = reviewer
    case.review_note = note
    case.reviewed_at = when
    case.save(
        update_fields=["status", "reviewer", "review_note", "reviewed_at"]
    )
    return case
