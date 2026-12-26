"""Hai nhóm test cần môi trường riêng, tự bỏ qua khi thiếu:
- spark/       cần pyspark + Java  -> docker compose --profile test run --rm spark-test
- dag_checks/  cần Airflow         -> chạy trong image vietjob/airflow (xem .github/workflows/ci.yml)
"""

import importlib.util

NEEDS = {"spark": "pyspark", "dag_checks": "airflow"}
collect_ignore = [folder for folder, module in NEEDS.items() if importlib.util.find_spec(module) is None]
