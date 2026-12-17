import logging
from urllib.parse import urlencode
from uuid import uuid4

from django.conf import settings
from django.core import signing
from django.core.paginator import Paginator
from django.db import DatabaseError, connection
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from . import forms, integrations, services
from .models import Order

logger = logging.getLogger("orders")


def _pagination(page, filters, has_next):
    def url(target):
        return "?" + urlencode({**filters, "page": target})

    return {
        "number": page,
        "previous": url(page - 1) if page > 1 else None,
        "next": url(page + 1) if has_next else None,
    }


@require_GET
def order_list(request):
    form = forms.OrderSearch(request.GET or None)
    orders = Order.objects.all()
    filters = {}
    if form.is_bound:
        if form.is_valid():
            filters = {
                key: value for key, value in form.cleaned_data.items() if value
            }
            if "order_no" in filters:
                orders = orders.filter(pk=filters["order_no"])
            if "status" in filters:
                orders = orders.filter(status=filters["status"])
        else:
            orders = orders.none()
    page = Paginator(orders, 20).get_page(request.GET.get("page"))
    return render(
        request,
        "orders.html",
        {
            "form": form,
            "orders": page,
            "count": page.paginator.count,
            "pager": _pagination(page.number, filters, page.has_next()),
        },
    )


@require_http_methods(["GET", "POST"])
def order_create(request):
    status = 200
    if request.method == "POST":
        form = forms.OrderSubmission(request.POST)
        lines = forms.OrderLines(request.POST, prefix="lines")
        if form.is_valid() and lines.is_valid():
            try:
                order = services.create_order(
                    form.cleaned_data["submission_token"],
                    [line for line in lines.cleaned_data if line],
                )
            except services.SubmissionConflict:
                form.add_error(
                    None, "这次提交已有不同明细，请重新打开新建订单。"
                )
                status = 409
            else:
                return redirect("order_detail", order_no=order.pk)
        else:
            status = 400
    else:
        form = forms.OrderSubmission(initial={"submission_token": uuid4()})
        lines = forms.OrderLines(prefix="lines")
    return render(
        request,
        "order_create.html",
        {"form": form, "lines": lines},
        status=status,
    )


@require_GET
def order_detail(request, order_no):
    orders = Order.objects.prefetch_related("lines")
    order = get_object_or_404(orders, pk=order_no)
    return render(request, "order_detail.html", {"order": order})


@require_POST
def order_cancel(request, order_no):
    get_object_or_404(Order, pk=order_no)
    target = redirect("workflow_list")
    target["Location"] += "?" + urlencode({"development_order": order_no})
    target.status_code = 303
    return target


@require_GET
def history_list(request):
    form = forms.HistorySearch(request.GET or None)
    context = {"form": form, "orders": []}
    filters = {}
    if form.is_bound:
        if not form.is_valid():
            return render(request, "history.html", context, status=400)
        filters = {
            key: value for key, value in form.cleaned_data.items() if value
        }
    try:
        page = int(request.GET.get("page", 1))
        if not 1 <= page <= 100000:
            raise ValueError
    except ValueError:
        context["error"] = "页码无效，请从第一页查询。"
        return render(request, "history.html", context, status=400)
    try:
        result = integrations.historical_orders(
            request.request_id, filters, (page - 1) * 20
        )
    except integrations.ServiceUnavailable:
        context["error"] = "历史订单服务暂不可用，请稍后重试。"
        return render(request, "history.html", context, status=503)
    context.update(
        orders=result["items"],
        pager=_pagination(page, filters, result["has_more"]),
    )
    return render(request, "history.html", context)


@require_GET
def product_list(request):
    form = forms.ProductSearch(request.GET)
    context = {"form": form}
    if not form.is_valid():
        return render(request, "products.html", context, status=400)

    page = form.cleaned_data["page"] or 1
    query = form.cleaned_data["q"]
    filters = {"q": query} if query else {}
    try:
        result = integrations.products(
            request.request_id, filters, (page - 1) * 20
        )
    except integrations.ServiceUnavailable:
        context["error"] = "商品查询暂不可用，请稍后重试。"
        return render(request, "products.html", context, status=503)
    context.update(
        products=result["items"],
        pager=_pagination(page, filters, result["has_more"]),
    )
    return render(request, "products.html", context)


@require_GET
def product_options(request):
    form = forms.ProductSearch(request.GET)
    if not form.is_valid():
        return JsonResponse({"detail": "商品关键词无效。"}, status=400)
    query = form.cleaned_data["q"]
    if not query:
        return JsonResponse({"items": [], "has_more": False})
    try:
        result = integrations.products(request.request_id, {"q": query}, 0)
    except integrations.ServiceUnavailable:
        return JsonResponse(
            {"detail": "商品查询暂不可用，请稍后重试。"}, status=503
        )
    choices = []
    for item in result["items"]:
        sku = (item["item_code"] or "").strip()
        if sku:
            name = (item["item_name"] or "").strip()
            selection = signing.dumps(
                (sku, name), salt=forms.CATALOG_SELECTION_SALT, compress=True
            )
            choices.append({"sku": sku, "name": name, "selection": selection})
    return JsonResponse({"items": choices, "has_more": result["has_more"]})


@require_GET
def history_detail(request, order_no):
    if len(order_no) > 14 or order_no in {".", ".."}:
        raise Http404
    try:
        order = integrations.historical_order(request.request_id, order_no)
    except integrations.ServiceUnavailable as error:
        if error.status == 404:
            raise Http404 from None
        return render(
            request,
            "history_detail.html",
            {
                "error": "历史订单服务暂不可用，请稍后重试。",
            },
            status=503,
        )
    return render(request, "history_detail.html", {"order": order})


@require_http_methods(["GET", "POST"])
def assistant(request):
    form = forms.QuestionForm(
        request.POST if request.method == "POST" else None
    )
    provider_name = settings.AI_PROVIDER_NAME
    context = {
        "form": form,
        "configured": bool(settings.AI_API_KEY),
        "provider_name": provider_name,
    }
    status = 200
    if request.method == "POST":
        if form.is_valid():
            try:
                filters, summary = integrations.ask_history(
                    form.cleaned_data["question"], request.request_id
                )
            except integrations.ClarifyQuestion:
                context["error"] = (
                    "请按订单号或明确的两位状态码提问，也可以汇总全部历史订单。"
                    "日期范围和状态名称目前无法用作筛选。"
                )
                status = 422
            except integrations.ServiceUnavailable as error:
                if (
                    error.component == settings.AI_PROVIDER
                    and error.status == 401
                ):
                    context["error"] = (
                        f"{provider_name} 未接受当前 API Key，"
                        "请重新配置后重启后台。"
                    )
                else:
                    context["error"] = {
                        "model_config": (
                            f"配置 {provider_name} API Key 后即可使用助手。"
                        ),
                        "legacy_api": "历史订单汇总服务暂不可用，请稍后重试。",
                    }.get(
                        error.component,
                        f"{provider_name} 暂时无法处理请求，请稍后重试。",
                    )
                status = 503
            else:
                context.update(filters=filters, summary=summary)
        else:
            status = 400
    return render(request, "assistant.html", context, status=status)


@require_GET
def live(request):
    return JsonResponse({"status": "alive"})


@require_GET
def ready(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT id FROM orders_order LIMIT 0")
    except DatabaseError:
        logger.warning(
            "event=database_unavailable request_id=%s", request.request_id
        )
        return JsonResponse({"status": "unavailable"}, status=503)
    return JsonResponse({"status": "ready"})
