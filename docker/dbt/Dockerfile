# dbt for the gold layer only (decision 2026-12-06: dbt for gold, nothing else).
FROM python:3.12-slim
RUN pip install --no-cache-dir --disable-pip-version-check "dbt-postgres>=1.8,<2"
WORKDIR /dbt
ENTRYPOINT ["dbt"]
