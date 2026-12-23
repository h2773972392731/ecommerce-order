from datetime import timedelta
from time import perf_counter

from asgiref.sync import async_to_sync
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from . import workflow_analysis as analysis
from . import workflow_services as workflow
from .models import ExceptionCase, ExceptionInvestigation

Status = ExceptionInvestigation.Status
STALE_AFTER = timedelta(seconds=40)


def has_suggestion(case):
    return all(
        case.analysis.get(key) for key in ("facts", "rules", "recommendation")
    )


def available(record, now):
    return (
        record is None
        or record.status == Status.FAILED
        or (
            record.status == Status.RUNNING
            and record.started_at <= now - STALE_AFTER
        )
    )


def detail_context(case, operator):
    if not has_suggestion(case):
        return {}
    record = ExceptionInvestigation.objects.filter(
        case=case, analysis_attempt=case.attempt
    ).first()
    error = ""
    if record and record.error:
        error = analysis.ERRORS.get(
            record.error, "读取补充调查工具失败，请重试。"
        )
    return {
        "investigation_available": operator
        and available(record, timezone.now()),
        "investigation": record,
        "investigation_error": error,
    }


@transaction.atomic
def begin_investigation(case_id, operator):
    workflow.require_role(operator, workflow.OPERATOR)
    case = ExceptionCase.objects.select_for_update().get(pk=case_id)
    if case.operator_id != operator.pk:
        raise PermissionDenied
    if not has_suggestion(case):
        raise workflow.WorkflowConflict("生成有效建议后才能补充调查。")
    now = timezone.now()
    record, created = ExceptionInvestigation.objects.get_or_create(
        case=case,
        analysis_attempt=case.attempt,
        defaults={"started_at": now},
    )
    if not created:
        if not available(record, now):
            return None
        record.generation += 1
        record.status = Status.RUNNING
        record.started_at = now
        record.error = ""
        record.save(
            update_fields=[
                "generation",
                "status",
                "started_at",
                "error",
            ]
        )
    return record, case.analysis


def run_investigation(case_id, operator, request_id):
    started = begin_investigation(case_id, operator)
    if started is None:
        return
    record, snapshot = started

    from langsmith import tracing_context

    from .workflow_investigation import investigate

    start = perf_counter()
    result = {}
    error = ""
    try:
        with tracing_context(enabled=False):
            result = async_to_sync(investigate)(snapshot)
    except analysis.StageError as failure:
        error = failure.code
    except Exception as failure:
        analysis.logger.error(
            "event=workflow_investigation_error request_id=%s type=%s",
            request_id,
            type(failure).__name__,
        )
        error = "internal"
    elapsed = round((perf_counter() - start) * 1000)
    ExceptionInvestigation.objects.filter(
        pk=record.pk,
        generation=record.generation,
        status=Status.RUNNING,
    ).update(
        status=Status.FAILED if error else Status.SUCCEEDED,
        result=result,
        error=error,
        elapsed_ms=elapsed,
    )
    analysis.logger.info(
        "event=workflow_investigation request_id=%s elapsed_ms=%s result=%s",
        request_id,
        elapsed,
        error or "ok",
    )
