FROM gcr.io/distroless/cc-debian13:nonroot AS runtime-base

FROM python:3.12-slim-trixie AS build
WORKDIR /build
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-xgboost.txt constraints.txt ./
ARG STOCKWISE_XGBOOST=false
RUN if [ "$STOCKWISE_XGBOOST" = "true" ]; then requirement=requirements-xgboost.txt; else requirement=requirements.txt; fi \
    && pip install --no-cache-dir --upgrade pip==26.3 \
    && pip install --no-cache-dir -r "$requirement" \
    && pip uninstall -y setuptools \
    && pip check \
    && pip uninstall -y pip \
    && rm -rf /usr/local/include /usr/local/lib/pkgconfig /usr/local/lib/python3.12/ensurepip \
    && rm -f /usr/local/bin/python*-config /usr/local/lib/python3.12/lib-dynload/_curses*.so \
        /usr/local/lib/python3.12/lib-dynload/readline*.so
COPY --from=runtime-base / /runtime-base/
COPY runtime-packages.sh ./
# The application uses UUID4, which does not need the optional UUID1 accelerator.
# Production uses PostgreSQL. Drop the SQLite extension before collecting native dependencies.
RUN rm -f /usr/local/lib/python3.12/lib-dynload/_tkinter*.so /usr/local/lib/python3.12/lib-dynload/_uuid*.so \
        /usr/local/lib/python3.12/lib-dynload/_sqlite3*.so \
    && sh runtime-packages.sh /runtime-base /runtime-extra \
    && install -d /runtime-extra/etc /empty-storage \
    && cp /runtime-base/etc/passwd /runtime-base/etc/group /runtime-extra/etc/ \
    && printf 'stockwise:x:10001:10001:StockWise:/tmp:/sbin/nologin\n' >> /runtime-extra/etc/passwd \
    && printf 'stockwise:x:10001:\n' >> /runtime-extra/etc/group

FROM runtime-base
ENV PATH=/usr/local/bin:/usr/bin \
    HOME=/tmp PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
WORKDIR /app
COPY --from=build /runtime-extra/ /
COPY --from=build /usr/local/ /usr/local/
COPY --from=build --chown=10001:10001 /empty-storage/ /var/lib/stockwise/
COPY alembic.ini ./
COPY migrations ./migrations
COPY stockwise ./stockwise
USER 10001:10001
EXPOSE 8000
ENTRYPOINT []
CMD ["uvicorn", "stockwise.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-proxy-headers", "--no-access-log", "--limit-concurrency", "40", "--timeout-keep-alive", "5"]
