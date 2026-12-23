from uuid import uuid4

from django.conf import settings
from django.db import models


class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "待处理"
        CANCELLED = "cancelled", "已取消"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    submission_token = models.UUIDField(unique=True, editable=False)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.PENDING
    )
    total = models.DecimalField(max_digits=16, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at", "-id")
        indexes = [
            models.Index(
                fields=["status", "created_at"], name="ord_status_date"
            )
        ]


class OrderLine(models.Model):
    order = models.ForeignKey(
        Order, related_name="lines", on_delete=models.CASCADE
    )
    sku = models.CharField(max_length=40)
    catalog_verified = models.BooleanField(default=False)
    item_name = models.CharField(max_length=68, blank=True, default="")
    quantity = models.PositiveIntegerField()
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)

    class Meta:
        ordering = ("id",)

    @property
    def subtotal(self):
        return self.quantity * self.unit_price


class ExceptionCase(models.Model):
    class Source(models.TextChoices):
        HISTORY = "history", "历史订单"
        DEVELOPMENT = "development", "开发库订单"

    class Category(models.TextChoices):
        ROUTINE = "routine", "常规核对"
        AMOUNT = "amount", "金额异常"
        STATE = "state", "明细状态异常"
        CANCEL = "cancel", "取消申请"

    class Status(models.TextChoices):
        NEW = "new", "待分析"
        ANALYZING = "analyzing", "分析中"
        FAILED = "failed", "分析失败"
        SUGGESTED = "suggested", "已生成建议"
        AWAITING = "awaiting", "待人工复核"
        REJECTED = "rejected", "已驳回"
        EXECUTED = "executed", "已取消"
        STALE = "stale", "订单状态已变化"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    operator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
        related_name="submitted_exception_cases",
    )
    reviewer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True,
        related_name="reviewed_exception_cases",
    )
    source = models.CharField(max_length=12, choices=Source.choices)
    category = models.CharField(max_length=10, choices=Category.choices)
    order_no = models.CharField(max_length=36)
    development_order = models.ForeignKey(
        Order, on_delete=models.PROTECT, null=True, blank=True,
    )
    note = models.TextField(blank=True)
    status = models.CharField(
        max_length=12, choices=Status.choices, default=Status.NEW,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    analysis_started_at = models.DateTimeField(null=True)
    attempt = models.PositiveIntegerField(default=0)
    analysis = models.JSONField(default=dict)
    error = models.CharField(max_length=32, blank=True)
    timings = models.JSONField(default=dict)
    submitted_at = models.DateTimeField(null=True)
    reviewed_at = models.DateTimeField(null=True)
    review_note = models.TextField(blank=True)

    class Meta:
        ordering = ("-created_at",)
        indexes = [
            models.Index(
                fields=["status", "created_at"], name="case_status_date"
            )
        ]


class ExceptionInvestigation(models.Model):
    class Status(models.TextChoices):
        RUNNING = "running", "调查中"
        FAILED = "failed", "调查失败"
        SUCCEEDED = "succeeded", "调查完成"

    case = models.ForeignKey(ExceptionCase, on_delete=models.CASCADE)
    analysis_attempt = models.PositiveIntegerField()
    generation = models.PositiveIntegerField(default=1)
    status = models.CharField(
        max_length=9, choices=Status.choices, default=Status.RUNNING
    )
    started_at = models.DateTimeField()
    result = models.JSONField(default=dict)
    error = models.CharField(max_length=32, blank=True)
    elapsed_ms = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["case", "analysis_attempt"],
                name="unique_case_investigation_attempt",
            )
        ]
