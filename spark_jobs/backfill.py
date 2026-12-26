"""Nạp bù nhiều ngày Bronze -> Silver trong MỘT phiên Spark (mở Spark mỗi ngày một lần sẽ rất chậm).

Thứ tự ngày không ảnh hưởng kết quả: MERGE của Silver không cho dữ liệu cũ ghi đè dữ liệu mới.

Chạy: spark-submit spark_jobs/backfill.py --batches vietnamworks=2026-12-20,itviec=2026-12-20
"""

import argparse
from datetime import date

from spark_jobs.bronze import ingest_landing as bronze
from spark_jobs.common.spark import get_spark
from spark_jobs.silver import job_postings as silver


def parse_batches(text: str) -> list[tuple[str, date]]:
    batches = [(source, date.fromisoformat(day)) for source, day in (b.split("=") for b in text.split(",") if b)]
    return sorted(batches, key=lambda b: (b[1], b[0]))


def run(spark, batches: list[tuple[str, date]], landing_path=bronze.landing_path) -> None:
    bronze.ensure_table(spark)
    silver.ensure_table(spark)
    for number, (source, day) in enumerate(batches, 1):
        bronze.load(spark, landing_path(source, day), source, day)
        merged = silver.process_day(spark, source, day)
        print(f"[backfill] {number}/{len(batches)} {source} {day}: {merged} tin")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", required=True, type=parse_batches, help="nguồn=ngày, cách nhau bằng dấu phẩy")
    parser.add_argument("--date", help="Ngày chạy pipeline (chỉ để thống nhất tham số với các job khác)")
    args = parser.parse_args()
    spark = get_spark("backfill")
    run(spark, args.batches)
    spark.stop()


if __name__ == "__main__":
    main()
