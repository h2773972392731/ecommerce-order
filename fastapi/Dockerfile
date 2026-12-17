FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --system --uid 10001 --no-create-home api
COPY order_api ./order_api

FROM base AS test
COPY requirements-test.txt .
RUN pip install --no-cache-dir -r requirements-test.txt
COPY tests ./tests
USER 10001
ENTRYPOINT ["python", "-m", "pytest", "-p", "no:cacheprovider"]

FROM base AS runtime
USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "order_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
