"""DAG phải nạp được và giữ đúng các chốt an toàn khi có người sửa."""

import pytest
import vietjob_daily
from airflow.sdk.exceptions import AirflowSkipException

from crawlers import CRAWLERS
from spark_job import SparkJobOperator

DAG = vietjob_daily.dag
TASKS = {t.task_id: t for t in DAG.tasks}


def test_every_crawler_is_in_the_pipeline():
    assert set(vietjob_daily.SOURCES) == set(CRAWLERS)
    for source in CRAWLERS:
        assert {f"{source}.{step}" for step in ("crawl", "bronze", "silver")} <= set(TASKS)


def test_nothing_is_published_without_quality_check():
    assert TASKS["publish_serving"].upstream_task_ids == {"quality_check"}
    assert TASKS["quality_check"].upstream_task_ids == {"marts"}
    assert TASKS["publish_serving"].trigger_rule == TASKS["quality_check"].trigger_rule == "all_success"


def test_public_site_only_shows_published_data(monkeypatch):
    task = TASKS["publish_site"]
    assert task.upstream_task_ids == {"publish_serving"} and not task.downstream_task_ids
    monkeypatch.delenv("SITE_DEPLOY_TOKEN", raising=False)
    with pytest.raises(AirflowSkipException):
        task.python_callable()


def test_one_broken_source_does_not_stop_the_others_but_is_visible():
    assert TASKS["gold"].trigger_rule == "all_done"
    assert TASKS["sources_ok"].trigger_rule == "none_failed" and not TASKS["sources_ok"].downstream_task_ids


def test_spark_jobs_share_the_single_slot_pool():
    spark = [t for t in TASKS.values() if isinstance(t, SparkJobOperator)]
    assert len(spark) == 2 * len(CRAWLERS) + 5
    assert {t.pool for t in spark} == {"spark_local"}
    assert all(t.execution_timeout for t in spark)


def test_archive_backfill_is_optional():
    """Không có ngày nào cần bù thì chỉ nhánh bù bị bỏ qua, gold vẫn chạy."""
    assert TASKS["archive_sync"].ignore_downstream_trigger_rules is False
    assert {"archive_load"} | {f"{s}.silver" for s in CRAWLERS} <= TASKS["gold"].upstream_task_ids
    assert TASKS["archive_mark_loaded"].upstream_task_ids == {"archive_sync", "archive_load"}


def test_every_failure_is_reported():
    assert all(t.on_failure_callback for t in TASKS.values())
    assert DAG.on_failure_callback and DAG.dagrun_timeout and DAG.max_active_runs == 1 and not DAG.catchup


@pytest.mark.parametrize("utc, local", [("2026-12-26T00:00:00+00:00", "2026-12-26"), ("2026-12-26T18:00:00+00:00", "2026-12-27")])
def test_process_date_uses_vietnam_time(utc, local):
    from datetime import datetime
    assert vietjob_daily.local_date(datetime.fromisoformat(utc)) == local


def test_everything_waits_for_services():
    assert not TASKS["check_spark"].upstream_task_ids
    assert {f"{s}.crawl" for s in CRAWLERS} | {"archive_sync"} <= TASKS["check_spark"].downstream_task_ids
