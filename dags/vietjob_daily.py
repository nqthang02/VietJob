"""
### VietJob daily pipeline

Mỗi sáng: crawl tin tuyển dụng IT từ nhiều nguồn -> Bronze -> Silver -> Gold -> Postgres (Superset đọc).

```
             ┌► [vietnamworks: crawl ─► bronze ─► silver] ─┐
check_spark ─┼► [itviec:       crawl ─► bronze ─► silver] ─┼─► gold ─► marts ─► quality_check ─► publish_serving ─► publish_site
             ├► [careerviet:   crawl ─► bronze ─► silver] ─┤
             └► [careerlink:   crawl ─► bronze ─► silver] ─┤
                                                           └─► sources_ok
```

- **check_spark**: chờ tối đa 5 phút cho Spark, MinIO và Hive Metastore bật xong.
- **crawl** (Python, chạy trong Airflow): lấy dữ liệu nguồn, kiểm tra JSON Schema,
  ghi `s3://landing/...`; bản ghi lỗi vào `s3://quarantine/...`. Task fail nếu > 20% bản ghi lỗi
  hoặc số tin tụt hơn một nửa so với lần trước; khi đó dữ liệu landing cũ được giữ nguyên.
  Các nguồn crawl song song (khác website, không ảnh hưởng nhau).
- **bronze / silver / gold / marts / publish** (Spark): `docker exec` vào container `spark`,
  dùng pool `spark_local` (1 slot) -> mỗi lúc chỉ một job Spark, tránh tràn RAM container.
- **Một nguồn lỗi không chặn cả pipeline**: gold vẫn chạy với các nguồn còn lại
  (trigger_rule `all_done`); tin của nguồn lỗi giữ trạng thái của lần crawl thành công gần nhất.
  Task **sources_ok** fail khi có nguồn lỗi -> cả run vẫn hiện màu đỏ, lỗi không bị che giấu.
- **archive_sync -> archive_load**: bù những ngày máy tắt từ kho crawl trên GitHub (`crawlers/archive.py`).
- **publish_site**: đưa số liệu tổng hợp lên GitHub Pages (`ops/site.py`). Bỏ qua khi chưa đặt `SITE_DEPLOY_TOKEN`.
- **Thông báo Discord** (webhook `DISCORD_ALERT_WEBHOOK_URL`): task hết lượt thử lại thì báo lỗi (`dags/alerts.py`);
  mỗi lượt chạy kết thúc thì báo kết quả và đã tắt máy được chưa (`dags/run_report.py`).
- **Tắt máy giữa chừng**: mở lại trong 24 giờ thì chạy tiếp phần còn dở.
- Mọi bước idempotent theo ngày xử lý -> có thể **Clear** để chạy lại an toàn.

**Ngày xử lý** = ngày (giờ Việt Nam) của `run_after`, áp dụng cho cả run theo lịch lẫn run thủ công
(Airflow 3 không gán `logical_date` cho run thủ công nên không dùng macro `ds`).
Muốn xử lý lại một ngày cũ từ dữ liệu landing đã có: Trigger kèm param `process_date`
crawl tự dùng lại bản đã lưu của ngày đó, không lấy tin hiện tại ghi đè lên ngày cũ.

Yêu cầu: container spark đang chạy (`docker compose --profile compute up -d`).
"""

from __future__ import annotations

import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.empty import EmptyOperator
from airflow.sdk import DAG, Param, TaskGroup, task
from airflow.sdk.exceptions import AirflowSkipException
from run_report import daily_failed, daily_finished, data_day

from alerts import send, task_failed
from services import SERVICES, wait_for
from spark_job import SparkJobOperator

# Thêm nguồn: hiện thực crawler + parser Silver rồi thêm tên vào đây.
SOURCES = ["vietnamworks", "itviec", "careerviet", "careerlink"]
SPARK_CONTAINER = os.environ.get("SPARK_CONTAINER", "vietjob-spark-1")
# Pool 1 slot (tạo bởi airflow-init): Spark local mode trong container 2 GB chỉ chạy được một job mỗi lúc
SPARK_POOL = "spark_local"
LOCAL_TZ = "Asia/Ho_Chi_Minh"

# Template ngày xử lý dùng chung cho mọi task (YYYY-MM-DD)
PROCESS_DATE = "{{ params.process_date or local_date(dag_run.run_after) }}"


def local_date(dt) -> str:
    return pendulum.instance(dt).in_timezone(LOCAL_TZ).to_date_string()


def spark_submit(task_id: str, job: str, *args: str, **kwargs) -> SparkJobOperator:
    return SparkJobOperator(
        task_id=task_id,
        container=SPARK_CONTAINER,
        job=job,
        job_args=[*args, "--date", PROCESS_DATE],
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
    # Tắt máy giữa chừng rồi mở lại trong ngày: chạy tiếp phần còn dở. Quá 24 giờ thì bỏ, nhường lượt mới.
    # Task bị treo đã có execution_timeout riêng lo.
    dagrun_timeout=timedelta(hours=24),
    on_success_callback=daily_finished,
    on_failure_callback=daily_failed,
    user_defined_macros={"local_date": local_date},
    params={
        "process_date": Param(
            None, type=["null", "string"], format="date",
            description="Để trống = ngày hôm nay (giờ VN). Điền YYYY-MM-DD để xử lý lại ngày cũ.",
        ),
        "allow_volume_drop": Param(
            False, type="boolean",
            description="Chấp nhận nguồn có số tin giảm hơn một nửa (mặc định coi là crawl thiếu và dừng nguồn đó).",
        ),
    },
    default_args={
        "owner": "vietjob",
        "retries": 2,   # mỗi lần tắt máy giữa chừng có thể tốn một lượt thử
        "retry_delay": timedelta(minutes=3),
        "execution_timeout": timedelta(minutes=30),
        "on_failure_callback": task_failed,
    },
    doc_md=__doc__,
    tags=["vietjob", "lakehouse"],
) as dag:
    @task(task_id="check_spark", execution_timeout=timedelta(minutes=10))
    def wait_for_services() -> None:
        wait_for([SPARK_CONTAINER, *SERVICES])

    check_spark = wait_for_services()

    @task(retries=2, retry_delay=timedelta(minutes=5), execution_timeout=timedelta(minutes=20))
    def crawl(source: str, crawl_date: str, allow_volume_drop: str) -> dict:
        # Import trong hàm: dag-processor parse DAG nhanh, không phụ thuộc thư viện crawler
        from crawlers.pipeline import landing_manifests, run

        # Trang tuyển dụng chỉ có tin của lúc này. Lượt còn dở từ hôm trước mà crawl tiếp thì tin hôm nay
        # bị ghi nhầm vào ngày cũ -> dùng lại bản đã lấy, hoặc bỏ qua để lượt hôm nay lo.
        if crawl_date < data_day().isoformat():
            stored = landing_manifests(source).get(crawl_date)
            if stored is None:
                raise AirflowSkipException(f"Đã qua ngày {crawl_date}, không crawl bù được")
            return stored

        return run(source, crawl_date, allow_volume_drop=allow_volume_drop == "True")

    # all_done: chạy cả khi một nguồn lỗi, miễn là các nhánh nguồn đã kết thúc
    gold = spark_submit("gold", "gold/build_star_schema.py", trigger_rule="all_done")
    marts = spark_submit("marts", "gold/build_marts.py")
    quality = spark_submit("quality_check", "quality/check_gold.py")
    publish = spark_submit("publish_serving", "serving/publish_postgres.py")
    # Trang công khai: bước phụ, chưa cấu hình token thì bỏ qua chứ không báo lỗi
    @task(retries=2, execution_timeout=timedelta(minutes=5))
    def publish_site() -> str:
        if not os.environ.get("SITE_DEPLOY_TOKEN", "").strip():
            raise AirflowSkipException("Chưa đặt SITE_DEPLOY_TOKEN trong .env")
        from ops.site import publish as publish_pages

        return publish_pages()

    gold >> marts >> quality >> publish >> publish_site()

    # Ngày máy tắt: lấy bản crawl do GitHub Actions lưu hộ. Không có gì để bù -> bỏ qua, không ảnh hưởng bước sau
    @task.short_circuit(ignore_downstream_trigger_rules=False, retries=2, execution_timeout=timedelta(minutes=20))
    def archive_sync(process_date: str) -> list[str]:
        from crawlers.archive import sync

        return sync(process_date, on_reject=lambda reason: send("⚠️ Bỏ qua một ngày trong kho crawl", reason))

    @task
    def archive_mark_loaded(batches: list[str]) -> None:
        from crawlers.archive import mark_loaded

        mark_loaded(batches)

    archive_batches = archive_sync(PROCESS_DATE)
    archive_load = spark_submit("archive_load", "backfill.py",
                                "--batches", "{{ ti.xcom_pull(task_ids='archive_sync') | join(',') }}")
    archive_loaded = archive_mark_loaded(archive_batches)
    check_spark >> archive_batches >> archive_load >> archive_loaded
    archive_load >> gold

    # Lá (leaf) của DAG: chỉ thành công khi không nguồn nào lỗi -> run báo đỏ nếu có nguồn lỗi
    sources_ok = EmptyOperator(task_id="sources_ok", trigger_rule="none_failed")
    archive_loaded >> sources_ok

    for source in SOURCES:
        with TaskGroup(group_id=source) as source_group:
            crawled = crawl.override(task_id="crawl")(source, PROCESS_DATE, "{{ params.allow_volume_drop }}")
            bronze = spark_submit(
                "bronze", "bronze/ingest_landing.py", "--source", source
            )
            silver = spark_submit(
                "silver", "silver/job_postings.py", "--source", source
            )
            crawled >> bronze >> silver
        check_spark >> source_group >> [gold, sources_ok]
