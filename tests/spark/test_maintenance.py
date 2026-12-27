"""Dọn dẹp Iceberg: bớt file và snapshot, dữ liệu hiện tại không đổi."""

from datetime import datetime, timedelta

import pytest

from spark_jobs.maintenance import KEEP_SNAPSHOTS, maintain


@pytest.fixture
def table(spark):
    spark.sql("CREATE NAMESPACE IF NOT EXISTS upkeep")
    spark.sql("DROP TABLE IF EXISTS upkeep.t")
    spark.sql("CREATE TABLE upkeep.t (id INT, v STRING) USING iceberg")
    for i in range(8):
        spark.sql(f"INSERT INTO upkeep.t VALUES ({i}, 'x{i}')")
    return "upkeep.t"


def rows(spark):
    return sorted(tuple(r) for r in spark.table("upkeep.t").collect())


def test_small_files_are_merged_and_old_snapshots_dropped(spark, table):
    data = rows(spark)
    before, after = maintain(spark, table, datetime.now() + timedelta(minutes=1))
    assert (before["files"], before["snapshots"]) == (8, 8)
    assert after["snapshots"] == KEEP_SNAPSHOTS
    assert spark.table("upkeep.t.files").count() == 1
    assert rows(spark) == data
    spark.sql("INSERT INTO upkeep.t VALUES (99, 'ghi tiếp được')")
    assert len(rows(spark)) == 9


def test_recent_snapshots_are_kept_for_time_travel(spark, table):
    first = spark.table("upkeep.t.snapshots").orderBy("committed_at").first()["snapshot_id"]
    maintain(spark, table, datetime.now() - timedelta(days=14))
    assert spark.read.option("snapshot-id", first).table("upkeep.t").count() == 1
