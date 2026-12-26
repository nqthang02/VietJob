"""
### VietJob daily pipeline

Mỗi sáng: crawl tin tuyển dụng IT từ nhiều nguồn -> Bronze -> Silver -> Gold -> Postgres (Superset đọc).

```
             ┌► [vietnamworks: crawl ─► bronze ─► silver] ─┐
check_spark ─┼► [itviec:       crawl ─► bronze ─► silver] ─┼─► gold ─► marts ─► publish_serving
             └► [careerviet:   crawl ─► bronze ─► silver] ─┤
                                                           └─► sources_ok
```

- **crawl** (Python, chạy trong Airflow): lấy dữ liệu nguồn, kiểm tra JSON Schema,
  ghi `s3://landing/...`; bản ghi lỗi vào `s3://quarantine/...`. Task fail nếu > 20% bản ghi lỗi.
  Các nguồn crawl song song (khác website, không ảnh hưởng nhau).
- **bronze / silver / gold / marts / publish** (Spark): `docker exec` vào container `spark`,
  dùng pool `spark_local` (1 slot) -> mỗi lúc chỉ một job Spark, tránh tràn RAM container.
- **Một nguồn lỗi không chặn cả pipeline**: gold vẫn chạy với các nguồn còn lại
  (trigger_rule `all_done`); tin của nguồn lỗi giữ trạng thái của lần crawl thành công gần nhất.
  Task **sources_ok** fail khi có nguồn lỗi -> cả run vẫn hiện màu đỏ, lỗi không bị che giấu.
- **Báo lỗi**: task hết lượt thử lại hoặc run treo quá 2 giờ -> gửi vào kênh Discord riêng qua webhook
  (`DISCORD_ALERT_WEBHOOK_URL`, xem `dags/alerts.py`).
- Mọi bước idempotent theo ngày xử lý -> có thể **Clear** để chạy lại an toàn.

**Ngày xử lý** = ngày (giờ Việt Nam) của `run_after`, áp dụng cho cả run theo lịch lẫn run thủ công
(Airflow 3 không gán `logical_date` cho run thủ công nên không dùng macro `ds`).
Muốn xử lý lại một ngày cũ từ dữ liệu landing đã có: Trigger kèm param `process_date`
rồi chỉ chạy các task từ bronze trở đi (crawl luôn lấy dữ liệu hiện tại).

Yêu cầu: container spark đang chạy (`docker compose --profile compute up -d`).
"""

from __future__ import annotations

import os
from datetime import timedelta

import pendulum
from alerts import run_failed, task_failed
from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.sdk import DAG, Param, TaskGroup, task

# Thêm nguồn: hiện thực crawler + parser Silver rồi thêm tên vào đây.
SOURCES = ["vietnamworks", "itviec", "careerviet"]
SPARK_CONTAINER = os.environ.get("SPARK_CONTAINER", "vietjob-spark-1")
# Pool 1 slot (tạo bởi airflow-init): Spark local mode trong container 2 GB chỉ chạy được một job mỗi lúc
SPARK_POOL = "spark_local"
LOCAL_TZ = "Asia/Ho_Chi_Minh"

# Template ngày xử lý dùng chung cho mọi task (YYYY-MM-DD)
PROCESS_DATE = "{{ params.process_date or local_date(dag_run.run_after) }}"


def local_date(dt) -> str:
    return pendulum.instance(dt).in_timezone(LOCAL_TZ).to_date_string()


def spark_submit(task_id: str, job: str, args: str, **kwargs) -> BashOperator:
    return BashOperator(
        task_id=task_id,
        bash_command=f"docker exec {SPARK_CONTAINER} spark-submit spark_jobs/{job} {args}",
        execution_timeout=timedelta(minutes=30),
        pool=SPARK_POOL,
        **kwargs,
    )


with DAG(
    dag_id="vietjob_daily",
    description="Crawl tin tuyển dụng IT -> Bronze -> Silver -> Gold",
    schedule="0 7 * * *",  # 7h sáng giờ Việt Nam
    start_date=pendulum.datetime(2026, 11, 1, tz=LOCAL_TZ),
    catchup=False,  # không thể crawl ngược quá khứ -> không backfill tự động
    max_active_runs=1,
    # Run bị treo (tắt máy giữa chừng) tự dừng, không chặn các ngày sau
    dagrun_timeout=timedelta(hours=2),
    on_failure_callback=run_failed,
    user_defined_macros={"local_date": local_date},
    params={
        "process_date": Param(
            None, type=["null", "string"], format="date",
            description="Để trống = ngày hôm nay (giờ VN). Điền YYYY-MM-DD để xử lý lại ngày cũ.",
        ),
    },
    default_args={
        "owner": "vietjob",
        "retries": 1,
        "retry_delay": timedelta(minutes=3),
        "on_failure_callback": task_failed,
    },
    doc_md=__doc__,
    tags=["vietjob", "lakehouse"],
) as dag:
    check_spark = BashOperator(
        task_id="check_spark",
        bash_command=(
            f'[ -n "$(docker ps -q --filter name=^{SPARK_CONTAINER}$ --filter status=running)" ] '
            f'|| {{ echo "Container {SPARK_CONTAINER} chưa chạy: docker compose --profile compute up -d"; exit 1; }}'
        ),
        retries=0,
    )

    @task(retries=2, retry_delay=timedelta(minutes=5), execution_timeout=timedelta(minutes=20))
    def crawl(source: str, crawl_date: str) -> dict:
        # Import trong hàm: dag-processor parse DAG nhanh, không phụ thuộc thư viện crawler
        from crawlers.pipeline import run

        return run(source, crawl_date)

    # all_done: chạy cả khi một nguồn lỗi, miễn là các nhánh nguồn đã kết thúc
    gold = spark_submit("gold", "gold/build_star_schema.py", f"--date {PROCESS_DATE}", trigger_rule="all_done")
    marts = spark_submit("marts", "gold/build_marts.py", f"--date {PROCESS_DATE}")
    publish = spark_submit("publish_serving", "serving/publish_postgres.py", f"--date {PROCESS_DATE}")
    gold >> marts >> publish

    # Lá (leaf) của DAG: thành công chỉ khi mọi nguồn thành công -> run báo đỏ nếu có nguồn lỗi
    sources_ok = EmptyOperator(task_id="sources_ok", trigger_rule="all_success")

    for source in SOURCES:
        with TaskGroup(group_id=source) as source_group:
            crawled = crawl.override(task_id="crawl")(source, PROCESS_DATE)
            bronze = spark_submit(
                "bronze", "bronze/ingest_landing.py", f"--source {source} --date {PROCESS_DATE}"
            )
            silver = spark_submit(
                "silver", "silver/job_postings.py", f"--source {source} --date {PROCESS_DATE}"
            )
            crawled >> bronze >> silver
        check_spark >> source_group >> [gold, sources_ok]
