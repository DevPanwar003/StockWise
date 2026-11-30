FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --user-group stockwise \
    && install -d -o stockwise -g stockwise /var/lib/stockwise
COPY requirements.txt requirements-xgboost.txt constraints.txt ./
ARG STOCKWISE_XGBOOST=false
RUN if [ "$STOCKWISE_XGBOOST" = "true" ]; then requirement=requirements-xgboost.txt; else requirement=requirements.txt; fi \
    && pip install --no-cache-dir --upgrade pip==26.3 \
    && pip install --no-cache-dir -r "$requirement"
COPY alembic.ini ./
COPY migrations ./migrations
COPY stockwise ./stockwise
USER stockwise
EXPOSE 8000
CMD ["uvicorn", "stockwise.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--limit-concurrency", "40", "--timeout-keep-alive", "5"]

