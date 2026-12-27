import vietjob_maintenance

DAG = vietjob_maintenance.dag


def test_cleanup_only_runs_after_a_good_backup():
    cleanup = DAG.get_task("iceberg_maintenance")
    assert cleanup.upstream_task_ids == {"backup"} and cleanup.trigger_rule == "all_success"
    assert cleanup.pool == "spark_local"


def test_failures_are_reported():
    assert all(t.on_failure_callback for t in DAG.tasks) and DAG.on_failure_callback and DAG.dagrun_timeout
