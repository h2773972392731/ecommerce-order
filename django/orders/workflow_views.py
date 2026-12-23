from datetime import timedelta
from uuid import uuid4

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.conf import settings
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from . import workflow_services as services
from . import workflow_investigation_service as investigations
from .models import ExceptionCase
from .workflow_analysis import ACTIONS, ERRORS
from .workflow_forms import CaseForm, ReviewForm

Status = ExceptionCase.Status


def _case(request, case_id):
    case = get_object_or_404(
        ExceptionCase.objects.select_related("operator", "reviewer"),
        pk=case_id,
    )
    reviewer = services.has_role(request.user, services.REVIEWER)
    operator = case.operator_id == request.user.pk and services.has_role(
        request.user, services.OPERATOR
    )
    if not reviewer and not operator:
        raise PermissionDenied
    return case, operator, reviewer


@login_required
@require_http_methods(["GET", "POST"])
def case_list(request):
    operator = services.has_role(request.user, services.OPERATOR)
    reviewer = services.has_role(request.user, services.REVIEWER)
    if not operator and not reviewer:
        raise PermissionDenied
    if request.method == "POST":
        services.require_role(request.user, services.OPERATOR)
        form = CaseForm(request.POST)
        if form.is_valid():
            fields = form.cleaned_data.copy()
            case_id = fields.pop("case_id")
            case, created = ExceptionCase.objects.get_or_create(
                pk=case_id,
                defaults={"operator": request.user, **fields},
            )
            if case.operator_id != request.user.pk:
                raise PermissionDenied
            if created or case.status == Status.NEW:
                services.run_analysis(
                    case.pk, request.user, request.request_id
                )
            return redirect("workflow_detail", case_id=case.pk)
    else:
        initial = {"case_id": uuid4(), "source": ExceptionCase.Source.HISTORY}
        if number := request.GET.get("development_order"):
            initial.update(
                source=ExceptionCase.Source.DEVELOPMENT,
                order_no=number,
                category=ExceptionCase.Category.CANCEL,
            )
        form = CaseForm(initial=initial)
    cases = ExceptionCase.objects.all()
    if not reviewer:
        cases = cases.filter(operator=request.user)
    return render(
        request,
        "workflow/list.html",
        {"form": form, "operator": operator, "cases": cases[:100]},
        status=400 if request.method == "POST" else 200,
    )


def _detail_response(request, case, error=None, form=None, status=200):
    case, operator, reviewer = _case(request, case.pk)
    recommendation = case.analysis.get("recommendation", {})
    investigation_context = (
        investigations.detail_context(case, operator)
        if settings.ORDER_AI_WORKFLOW_V2 else {}
    )
    return render(
        request,
        "workflow/detail.html",
        {
            "case": case,
            "action": ACTIONS.get(recommendation.get("action")),
            "recommendation": recommendation,
            "rules": case.analysis.get("rules", []),
            "facts": case.analysis.get("facts"),
            "error": error or ERRORS.get(case.error),
            "retry": operator
            and (
                case.status in (Status.FAILED, Status.NEW)
                or (
                    case.status == Status.ANALYZING
                    and case.analysis_started_at
                    < timezone.now() - timedelta(seconds=40)
                )
            ),
            "can_submit": operator and services.can_submit(case),
            "can_review": (
                reviewer
                and case.operator_id != request.user.pk
                and case.status == Status.AWAITING
            ),
            "review_form": form or ReviewForm(),
            **investigation_context,
        },
        status=status,
    )


@login_required
@require_http_methods(["GET", "HEAD"])
def case_detail(request, case_id):
    case = get_object_or_404(ExceptionCase, pk=case_id)
    return _detail_response(request, case)


@login_required
@require_POST
def retry_analysis(request, case_id):
    case, _, _ = _case(request, case_id)
    services.run_analysis(case.pk, request.user, request.request_id)
    return redirect("workflow_detail", case_id=case_id)


@login_required
@require_POST
def investigate(request, case_id):
    if not settings.ORDER_AI_WORKFLOW_V2:
        raise Http404
    case, operator, _ = _case(request, case_id)
    if not operator:
        raise PermissionDenied
    try:
        investigations.run_investigation(
            case.id, request.user, request.request_id
        )
    except services.WorkflowConflict as error:
        return _detail_response(request, case, error=str(error), status=409)
    return redirect("workflow_detail", case_id=case_id)


@login_required
@require_POST
def submit_review(request, case_id):
    case, _, _ = _case(request, case_id)
    try:
        services.request_review(case.pk, request.user)
    except services.WorkflowConflict as error:
        return _detail_response(request, case, error=str(error), status=409)
    return redirect("workflow_detail", case_id=case_id)


@login_required
@require_POST
def decide_review(request, case_id):
    case, _, reviewer = _case(request, case_id)
    if not reviewer or case.operator_id == request.user.pk:
        raise PermissionDenied
    form = ReviewForm(request.POST)
    if not form.is_valid():
        return _detail_response(request, case, form=form, status=400)
    try:
        result = services.review(case.pk, request.user, **form.cleaned_data)
    except services.WorkflowConflict as error:
        return _detail_response(request, case, error=str(error), status=409)
    services.logger.info(
        "event=workflow_review request_id=%s result=%s",
        request.request_id,
        result.status,
    )
    return redirect("workflow_detail", case_id=case_id)
