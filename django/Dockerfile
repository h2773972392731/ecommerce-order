FROM python:3.12-slim AS dependencies
WORKDIR /build
COPY requirements.txt .
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev pkg-config default-libmysqlclient-dev \
    && pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.txt \
    && rm -rf /var/lib/apt/lists/*

FROM python:3.12-slim AS django
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=dependencies /wheels /wheels
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 \
    && pip install --no-cache-dir --no-index /wheels/* \
    && rm -rf /var/lib/apt/lists/* /wheels \
    && useradd --uid 10002 --no-create-home orders
COPY requirements-workflow.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout 30 --retries 3 -r requirements-workflow.txt
COPY manage.py .
COPY order_site ./order_site
COPY orders ./orders
COPY templates ./templates
COPY static ./static
USER 10002
CMD ["gunicorn", "order_site.wsgi:application", "--bind", "0.0.0.0:8000", "--worker-class", "gthread", "--workers", "2", "--threads", "4", "--timeout", "40"]

FROM python:3.12-slim AS order-mcp
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=dependencies /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels 'mcp>=2,<3' uvicorn httpx2 \
    && rm -rf /wheels
COPY order_mcp.py .
USER 10003
CMD ["uvicorn", "order_mcp:app", "--host", "0.0.0.0", "--port", "9000", "--no-access-log"]

FROM nginx:stable-alpine AS nginx
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY static /srv/static
