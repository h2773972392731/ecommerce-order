import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0003_orderline_catalog_verified"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="ExceptionCase",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "source",
                    models.CharField(
                        choices=[
                            ("history", "历史订单"),
                            ("development", "开发库订单"),
                        ],
                        max_length=12,
                    ),
                ),
                (
                    "category",
                    models.CharField(
                        choices=[
                            ("routine", "常规核对"),
                            ("amount", "金额异常"),
                            ("state", "明细状态异常"),
                            ("cancel", "取消申请"),
                        ],
                        max_length=10,
                    ),
                ),
                ("order_no", models.CharField(max_length=36)),
                ("note", models.TextField(blank=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("new", "待分析"),
                            ("analyzing", "分析中"),
                            ("failed", "分析失败"),
                            ("suggested", "已生成建议"),
                            ("awaiting", "待人工复核"),
                            ("rejected", "已驳回"),
                            ("executed", "已取消"),
                            ("stale", "订单状态已变化"),
                        ],
                        default="new",
                        max_length=12,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("analysis_started_at", models.DateTimeField(null=True)),
                ("attempt", models.PositiveIntegerField(default=0)),
                ("analysis", models.JSONField(default=dict)),
                ("error", models.CharField(blank=True, max_length=32)),
                ("timings", models.JSONField(default=dict)),
                ("submitted_at", models.DateTimeField(null=True)),
                ("reviewed_at", models.DateTimeField(null=True)),
                ("review_note", models.TextField(blank=True)),
                (
                    "development_order",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        to="orders.order",
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "operator",
                    models.ForeignKey(
                        related_name="submitted_exception_cases",
                        to=settings.AUTH_USER_MODEL,
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
                (
                    "reviewer",
                    models.ForeignKey(
                        null=True,
                        related_name="reviewed_exception_cases",
                        to=settings.AUTH_USER_MODEL,
                        on_delete=django.db.models.deletion.PROTECT,
                    ),
                ),
            ],
            options={
                "ordering": ("-created_at",),
                "indexes": [
                    models.Index(
                        fields=["status", "created_at"],
                        name="case_status_date",
                    ),
                ],
            },
        ),
    ]
