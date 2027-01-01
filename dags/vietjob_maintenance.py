"""
### Bảo trì hằng tuần

`check_services` ─► `backup` ─► `iceberg_maintenance`

- **backup**: Postgres + MinIO ra thư mục `BACKUP_DIR` trên máy host, đọc lại để kiểm tra, giữ 4 bản gần nhất.
- **iceberg_maintenance**: gộp file nhỏ, bỏ snapshot quá 14 ngày, xóa file mồ côi.

Dọn dẹp chỉ chạy khi sao lưu đã thành công. Xong hay lỗi đều báo qua Discord.
"""

from __future__ import annotations

import os
from datetime import timedelta

import pendulum
from airflow.sdk import DAG, task
from run_report import maintenance_failed, maintenance_finished

from alerts import task_failed
from services import SERVICES, wait_for
from spark_job import SparkJobOperator

SPARK_CONTAINER = os.environ.get("SPARK_CONTAINER", "vietjob-spark-1")

with DAG(
    dag_id="vietjob_maintenance",
    description="Sao lưu và dọn dẹp bảng Iceberg hằng tuần",
    schedule="0 9 * * 0",  # Chủ nhật 9h, sau khi vietjob_daily (7h) đã xong
    start_date=pendulum.datetime(2026, 12, 1, tz="Asia/Ho_Chi_Minh"),
    catchup=False,
    max_active_runs=1,
    dagrun_timeout=timedelta(hours=24),   # tắt máy giữa chừng thì lần mở sau chạy tiếp
    on_success_callback=maintenance_finished,
    on_failure_callback=maintenance_failed,
    default_args={"owner": "vietjob", "retries": 2, "retry_delay": timedelta(minutes=5),
                  "on_failure_callback": task_failed},
    doc_md=__doc__,
    tags=["vietjob", "ops"],
) as dag:

    @task(execution_timeout=timedelta(minutes=10))
    def check_services() -> None:
        wait_for([SPARK_CONTAINER, *SERVICES])

    @task(execution_timeout=timedelta(minutes=30))
    def backup() -> str:
        from pathlib import Path

        from ops.backup import create

        return str(create(Path("/backup")))

    check_services() >> backup() >> SparkJobOperator(
        task_id="iceberg_maintenance",
        container=SPARK_CONTAINER,
        job="maintenance.py",
        job_args=["--keep-days", "14"],
        execution_timeout=timedelta(minutes=45),
        pool="spark_local",
    )
