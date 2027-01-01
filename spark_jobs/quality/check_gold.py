"""Cổng chất lượng dữ liệu: chạy sau Gold + marts, trước khi publish sang Postgres.

- ERROR: dữ liệu sai về cấu trúc -> job fail, KHÔNG publish; dashboard giữ bản đúng gần nhất (Blue/Green).
- WARN:  dữ liệu kém đi nhưng vẫn dùng được -> chỉ ghi nhận.
Mọi kết quả lưu ở quality.check_results để xem chất lượng thay đổi theo thời gian.

Sụt giảm số tin được chặn sớm hơn, ngay lúc crawl (crawlers/pipeline.py).

Chạy: spark-submit spark_jobs/quality/check_gold.py --date 2026-12-26
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

from spark_jobs.common import reference as ref
from spark_jobs.common.spark import get_spark, parse_args
from spark_jobs.gold.build_star_schema import in_vietnam

ERROR, WARN = "ERROR", "WARN"
RESULTS_TABLE = "quality.check_results"
GOLD_TABLES = ["fact_job_posting", "dim_company", "dim_skill", "dim_location", "dim_date",
               "bridge_job_skill", "bridge_job_location"]
JOB_LEVELS = sorted(set(ref.JOB_LEVEL_MAP.values()))
DATE_KEYS = ["posted_date_key", "expires_date_key", "first_seen_date_key", "last_seen_date_key"]


@dataclass
class Check:
    name: str
    severity: str
    bad: DataFrame              # các dòng vi phạm
    limit: float = 0.0          # tỷ lệ vi phạm chấp nhận được, so với số tin


@dataclass
class Result:
    name: str
    severity: str
    bad_rows: int
    total_rows: int
    limit: float

    @property
    def ratio(self) -> float:
        return self.bad_rows / self.total_rows if self.total_rows else float(self.bad_rows > 0)

    @property
    def passed(self) -> bool:
        return self.ratio <= self.limit

    def __str__(self) -> str:
        allowed = f", cho phép {self.limit:.0%}" if self.limit else ""
        return f"{self.name}: {self.bad_rows} dòng vi phạm ({self.ratio:.1%}{allowed})"


def duplicates(df: DataFrame, *keys: str) -> DataFrame:
    return df.groupBy(*keys).count().filter("count > 1")


def orphans(child: DataFrame, parent: DataFrame, child_key: str, parent_key: str | None = None) -> DataFrame:
    """Dòng con trỏ tới khóa không có trong bảng cha (bỏ qua NULL)."""
    keys = parent.select(F.col(parent_key or child_key).alias("_parent"))
    return child.filter(F.col(child_key).isNotNull()).join(keys, F.col(child_key) == F.col("_parent"), "left_anti")


def outside_salary_range(column: str):
    return F.col(column).isNotNull() & ~F.col(column).between(ref.SALARY_MONTHLY_VND_MIN, ref.SALARY_MONTHLY_VND_MAX)


def build_checks(t: dict[str, DataFrame], as_of: date) -> Iterator[Check]:
    fact, active = t["fact_job_posting"], t["fact_job_posting"].filter("is_active")

    # --- Khóa: Iceberg và Postgres đều không ép ràng buộc, nên phải tự kiểm tra
    yield Check("fact: job_key không trùng", ERROR, duplicates(fact, "job_key"))
    for dim, key in (("dim_company", "company_key"), ("dim_skill", "skill_key"),
                     ("dim_location", "location_key"), ("dim_date", "date_key")):
        yield Check(f"{dim}: {key} không trùng", ERROR, duplicates(t[dim], key))
    yield Check("bridge_job_skill không trùng", ERROR, duplicates(t["bridge_job_skill"], "job_key", "skill_key"))
    yield Check("bridge_job_location không trùng", ERROR,
                duplicates(t["bridge_job_location"], "job_key", "location_key"))

    # --- Trường bắt buộc và đủ dữ liệu
    yield Check("fact: có đủ khóa, tiêu đề, link, nguồn", ERROR, fact.filter(
        "job_key IS NULL OR canonical_job_key IS NULL OR source IS NULL OR trim(coalesce(title, '')) = '' "
        "OR NOT coalesce(job_url, '') LIKE 'http%'"))
    yield Check("fact: không mất tin so với Silver", ERROR, orphans(t["silver"], fact, "job_key"))

    # --- Liên kết giữa các bảng
    yield Check("fact -> dim_company", ERROR, orphans(fact, t["dim_company"], "company_key"))
    for key in DATE_KEYS:
        yield Check(f"fact.{key} -> dim_date", ERROR, orphans(fact, t["dim_date"], key, "date_key"))
    yield Check("bridge_job_skill -> fact", ERROR, orphans(t["bridge_job_skill"], fact, "job_key"))
    yield Check("bridge_job_skill -> dim_skill", ERROR, orphans(t["bridge_job_skill"], t["dim_skill"], "skill_key"))
    yield Check("bridge_job_location -> fact", ERROR, orphans(t["bridge_job_location"], fact, "job_key"))
    yield Check("bridge_job_location -> dim_location", ERROR,
                orphans(t["bridge_job_location"], t["dim_location"], "location_key"))

    # --- Giá trị hợp lý
    yield Check("lương trong khoảng hợp lý, min <= max", ERROR, fact.filter(
        outside_salary_range("salary_min_vnd") | outside_salary_range("salary_max_vnd")
        | (F.col("salary_min_vnd") > F.col("salary_max_vnd"))))
    yield Check("không có lương khi nguồn ẩn lương", ERROR,
                fact.filter("NOT is_salary_visible AND salary_mid_vnd IS NOT NULL"))
    yield Check("first_seen <= last_seen", ERROR, fact.filter("first_seen_date_key > last_seen_date_key"))

    # --- Dấu hiệu chất lượng giảm: thường do nguồn đổi cách ghi
    yield Check("cấp bậc lạ, cần bổ sung JOB_LEVEL_MAP", WARN,
                fact.filter(F.col("job_level").isNotNull() & ~F.col("job_level").isin(JOB_LEVELS)))
    yield Check("tin thiếu tên công ty", WARN, active.filter("company_key IS NULL"), limit=0.05)
    yield Check("tin thiếu ngày đăng", WARN, active.filter("posted_date_key IS NULL"), limit=0.05)
    yield Check("tin thiếu địa điểm", WARN,
                active.join(t["bridge_job_location"], "job_key", "left_anti"), limit=0.05)
    stale_before = int((as_of - timedelta(days=1)).strftime("%Y%m%d"))
    yield Check("nguồn không được cập nhật quá 1 ngày", WARN,
                fact.groupBy("source").agg(F.max("last_seen_date_key").alias("latest")).filter(
                    F.col("latest") < stale_before))


def run_checks(tables: dict[str, DataFrame], as_of: date) -> list[Result]:
    total = tables["fact_job_posting"].count()
    results = [Result("fact có dữ liệu", ERROR, int(total == 0), max(total, 1), 0.0)]
    results += [Result(c.name, c.severity, c.bad.count(), total, c.limit) for c in build_checks(tables, as_of)]
    return results


def save_results(spark, results: list[Result], as_of: date) -> None:
    spark.sql("CREATE NAMESPACE IF NOT EXISTS quality")
    spark.sql(
        f"""
        CREATE TABLE IF NOT EXISTS {RESULTS_TABLE} (
            as_of_date DATE, check_name STRING, severity STRING, passed BOOLEAN,
            bad_rows BIGINT, total_rows BIGINT, max_ratio DOUBLE, checked_at TIMESTAMP
        ) USING iceberg PARTITIONED BY (as_of_date)
        """
    )
    rows = [(as_of, r.name, r.severity, r.passed, r.bad_rows, r.total_rows, float(r.limit)) for r in results]
    schema = ("as_of_date date, check_name string, severity string, passed boolean, "
              "bad_rows bigint, total_rows bigint, max_ratio double")
    df = spark.createDataFrame(rows, schema).withColumn("checked_at", F.current_timestamp())
    df.writeTo(RESULTS_TABLE).overwritePartitions()   # chạy lại cùng ngày -> thay kết quả cũ


def main() -> None:
    args = parse_args("Kiểm tra chất lượng Gold trước khi publish", with_source=False)
    spark = get_spark("quality-gold")
    tables = {name: spark.table(f"gold.{name}").cache() for name in GOLD_TABLES}
    tables["silver"] = in_vietnam(spark.table("silver.job_postings")).select("job_key").cache()

    results = run_checks(tables, args.date)
    save_results(spark, results, args.date)
    spark.stop()

    failed = [r for r in results if not r.passed]
    print(f"[quality] {len(results) - len(failed)}/{len(results)} kiểm tra đạt")
    for r in failed:
        print(f"[quality] {'❌' if r.severity == ERROR else '⚠️'} {r}")
    if any(r.severity == ERROR for r in failed):
        raise SystemExit("[quality] Có lỗi dữ liệu -> KHÔNG publish, dashboard giữ bản trước đó")


if __name__ == "__main__":
    main()
