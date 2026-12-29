from datetime import date, timedelta

import pytest


@pytest.fixture
def publish(monkeypatch):
    monkeypatch.setenv("SERVING_DB_PASSWORD", "test")   # module đọc mật khẩu ngay khi import
    from spark_jobs.serving import publish_postgres
    return publish_postgres


def test_quality_history_keeps_the_last_30_days(spark, publish):
    as_of = date(2026, 12, 27)
    days = [as_of - timedelta(days=n) for n in (0, 29, 30)] + [as_of + timedelta(days=1)]
    results = spark.createDataFrame([(d, "fact có dữ liệu") for d in days], "as_of_date date, check_name string")
    kept = {r.as_of_date for r in publish.recent_quality_checks(results, as_of).collect()}
    assert kept == {as_of, as_of - timedelta(days=29)}
