"""Cách ghi bảng Iceberg: chạy lại không trùng, backfill không làm hỏng dữ liệu mới."""

import json
from datetime import date

import pytest

from spark_jobs import backfill
from spark_jobs.bronze import ingest_landing as bronze
from spark_jobs.silver import job_postings as silver
from tests.spark.conftest import itviec, vietnamworks

D1, D2, D3 = date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 3)


@pytest.fixture
def merge(spark, to_silver):
    spark.sql("CREATE NAMESPACE IF NOT EXISTS silver")
    spark.sql(f"DROP TABLE IF EXISTS {silver.TABLE}")
    spark.sql(silver.DDL)

    def _run(source, records, day):
        silver.merge_into_silver(spark, to_silver(source, records, day))
        rows = spark.table(silver.TABLE).collect()
        return {(r["source"], r["source_job_id"]): r.asDict() for r in rows}
    return _run


def seen(row):
    return row["first_seen_date"], row["last_seen_date"]


def test_rerun_same_day_changes_nothing(merge):
    jobs = [vietnamworks(1), vietnamworks(2)]
    first = merge("vietnamworks", jobs, D1)
    again = merge("vietnamworks", jobs, D1)
    for rows in (first, again):
        for row in rows.values():
            row.pop("updated_at")
    assert len(first) == 2 and first == again


def test_new_day_updates_content_and_last_seen(merge):
    merge("vietnamworks", [vietnamworks(1, jobTitle="cũ"), vietnamworks(2)], D1)
    rows = merge("vietnamworks", [vietnamworks(1, jobTitle="mới"), vietnamworks(3)], D2)
    assert len(rows) == 3
    assert rows["vietnamworks", "1"]["title"] == "mới" and seen(rows["vietnamworks", "1"]) == (D1, D2)
    assert seen(rows["vietnamworks", "2"]) == (D1, D1)      # biến mất khỏi trang -> giữ lại, không xóa
    assert seen(rows["vietnamworks", "3"]) == (D2, D2)


def test_backfill_only_moves_first_seen(merge):
    merge("vietnamworks", [vietnamworks(1, jobTitle="mới")], D3)
    row = merge("vietnamworks", [vietnamworks(1, jobTitle="cũ")], D1)["vietnamworks", "1"]
    assert row["title"] == "mới" and seen(row) == (D1, D3)


def test_same_id_on_two_sources_stays_separate(merge):
    merge("vietnamworks", [vietnamworks(1)], D1)
    rows = merge("itviec", [itviec("1")], D1)
    assert set(rows) == {("vietnamworks", "1"), ("itviec", "1")}
    assert len({r["job_key"] for r in rows.values()}) == 2


def test_bronze_overwrites_only_its_own_partition(spark, tmp_path):
    spark.sql("CREATE NAMESPACE IF NOT EXISTS bronze")
    spark.sql(f"DROP TABLE IF EXISTS {bronze.TABLE}")
    spark.sql(bronze.DDL)

    def load(source, records, day):
        path = tmp_path / f"{source}-{day}.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")
        bronze.load(spark, f"file:{path}", source, day)
        return sorted((r["source"], str(r["crawl_date"]), r["source_record_id"]) for r in spark.table(bronze.TABLE).collect())

    load("vietnamworks", [vietnamworks(1), vietnamworks(2)], D1)
    load("vietnamworks", [vietnamworks(1)], D2)
    load("itviec", [itviec("x")], D1)
    # Chạy lại ngày D1 với dữ liệu khác: thay đúng phần của nó
    assert load("vietnamworks", [vietnamworks(9)], D1) == [
        ("itviec", "2026-12-01", "x"), ("vietnamworks", "2026-12-01", "9"), ("vietnamworks", "2026-12-02", "1")]
    raw = spark.table(bronze.TABLE).filter("source = 'itviec'").first()["raw_json"]
    assert json.loads(raw) == itviec("x")                    # giữ nguyên bản ghi thô

    with pytest.raises(SystemExit, match="không có mã định danh"):
        load("vietnamworks", [{"jobTitle": "thiếu id"}], D3)


def test_backfill_many_days_at_once(spark, tmp_path):
    """Bù nhiều ngày sau khi đã có dữ liệu mới hơn: lịch sử được lấp, nội dung mới không bị ghi đè."""
    spark.sql(f"DROP TABLE IF EXISTS {bronze.TABLE}")
    spark.sql(f"DROP TABLE IF EXISTS {silver.TABLE}")

    def landing(source, day):
        return f"file:{tmp_path}/{source}-{day}.jsonl"

    def save(day, *records):
        (tmp_path / f"vietnamworks-{day}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in records), encoding="utf-8")

    save(D3, vietnamworks(1, jobTitle="mới"))
    save(D1, vietnamworks(1, jobTitle="cũ"), vietnamworks(2))
    save(D2, vietnamworks(2, jobTitle="tin 2 sửa"), vietnamworks(3))
    backfill.run(spark, [("vietnamworks", D3)], landing)
    batches = backfill.parse_batches("vietnamworks=2026-12-02,vietnamworks=2026-12-01")
    assert batches == [("vietnamworks", D1), ("vietnamworks", D2)]
    for _ in range(2):                       # chạy lại lần nữa vẫn cho cùng kết quả
        backfill.run(spark, batches, landing)
        rows = {r["source_job_id"]: r.asDict() for r in spark.table(silver.TABLE).collect()}
        assert {k: (r["title"], *seen(r)) for k, r in rows.items()} == {
            "1": ("mới", D1, D3), "2": ("tin 2 sửa", D1, D2), "3": ("Data Engineer", D2, D2)}
