import logging
import re
from time import perf_counter
from uuid import uuid4

from django.db import DatabaseError
from django.http import JsonResponse

logger = logging.getLogger("orders")


def request_log(get_response):
    def middleware(request):
        start = perf_counter()
        upstream_id = request.headers.get("X-Request-ID", "")
        request.request_id = (
            upstream_id
            if re.fullmatch(r"[0-9a-f]{32}", upstream_id)
            else uuid4().hex
        )
        response = get_response(request)
        response["X-Request-ID"] = request.request_id
        logger.info(
            "event=http request_id=%s route=%s status=%s elapsed_ms=%.1f",
            request.request_id,
            (
                request.resolver_match.view_name
                if request.resolver_match
                else "-"
            ),
            response.status_code,
            (perf_counter() - start) * 1000,
        )
        return response

    return middleware


class DatabaseFailureMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_exception(self, request, exception):
        if isinstance(exception, DatabaseError):
            logger.warning(
                "event=database_error request_id=%s", request.request_id
            )
            return JsonResponse({"error": "订单数据库暂不可用"}, status=503)
        return None
