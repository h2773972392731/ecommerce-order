import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("orders", "0004_exceptioncase"),
    ]

    operations = [
        migrations.CreateModel(
            name="ExceptionInvestigation",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("analysis_attempt", models.PositiveIntegerField()),
                ("generation", models.PositiveIntegerField(default=1)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("running", "调查中"),
                            ("failed", "调查失败"),
                            ("succeeded", "调查完成"),
                        ],
                        default="running",
                        max_length=9,
                    ),
                ),
                ("started_at", models.DateTimeField()),
                ("result", models.JSONField(default=dict)),
                ("error", models.CharField(blank=True, max_length=32)),
                ("elapsed_ms", models.PositiveIntegerField(default=0)),
                (
                    "case",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        to="orders.exceptioncase",
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(
                        fields=("case", "analysis_attempt"),
                        name="unique_case_investigation_attempt",
                    ),
                ],
            },
        ),
    ]
