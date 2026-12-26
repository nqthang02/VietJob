"""Cổng chất lượng: dữ liệu tốt phải qua, từng kiểu hỏng phải bị chặn đúng mức."""

from datetime import datetime

import pytest
from pyspark.sql import functions as F

from spark_jobs.gold import build_star_schema as gold
from spark_jobs.quality.check_gold import ERROR, RESULTS_TABLE, WARN, run_checks, save_results
from tests.spark.test_gold import AS_OF, OLD, TR, job, silver  # noqa: F401  (silver là fixture)


@pytest.fixture
def tables(silver):  # noqa: F811
    data = silver(job("a", salary_min_vnd=20 * TR, salary_max_vnd=30 * TR, is_salary_visible=True),
                  job("b", skills=["Python", "SQL"], expires_at=datetime(2027, 1, 1)), job("c", source="itviec"))
    skill, job_skill = gold.build_skill(data)
    location, job_location = gold.build_location(data)
    return {"fact_job_posting": gold.build_fact(data, AS_OF), "dim_company": gold.build_dim_company(data),
            "dim_date": gold.build_dim_date(data), "dim_skill": skill, "bridge_job_skill": job_skill,
            "dim_location": location, "bridge_job_location": job_location, "silver": data.select("job_key")}


def failures(tables):
    return {(r.name, r.severity) for r in run_checks(tables, AS_OF) if not r.passed}


def on_a(column, value):
    return lambda df: df.withColumn(column, F.when(F.col("job_key") == "a", F.lit(value)).otherwise(F.col(column)))


def test_good_data_passes(tables):
    assert failures(tables) == set()


@pytest.mark.parametrize("table, damage, name, severity", [
    ("fact_job_posting", lambda df: df.union(df.limit(1)), "fact: job_key không trùng", ERROR),
    ("dim_company", lambda df: df.union(df), "dim_company: company_key không trùng", ERROR),
    ("dim_company", lambda df: df.limit(0), "fact -> dim_company", ERROR),
    ("dim_skill", lambda df: df.filter("skill_name = 'SQL'"), "bridge_job_skill -> dim_skill", ERROR),
    ("dim_date", lambda df: df.filter("date_key < 20270101"), "fact.expires_date_key -> dim_date", ERROR),
    ("fact_job_posting", on_a("title", " "), "fact: có đủ khóa, tiêu đề, link, nguồn", ERROR),
    ("fact_job_posting", on_a("job_url", None), "fact: có đủ khóa, tiêu đề, link, nguồn", ERROR),
    ("fact_job_posting", on_a("salary_max_vnd", 5000 * TR), "lương trong khoảng hợp lý, min <= max", ERROR),
    ("fact_job_posting", on_a("salary_min_vnd", 40 * TR), "lương trong khoảng hợp lý, min <= max", ERROR),
    ("fact_job_posting", on_a("is_salary_visible", False), "không có lương khi nguồn ẩn lương", ERROR),
    ("fact_job_posting", on_a("job_level", "Trưởng nhóm"), "cấp bậc lạ, cần bổ sung JOB_LEVEL_MAP", WARN),
    ("fact_job_posting", on_a("company_key", None), "tin thiếu tên công ty", WARN),
    ("bridge_job_location", lambda df: df.limit(0), "tin thiếu địa điểm", WARN),
])
def test_each_problem_is_reported(tables, table, damage, name, severity):
    tables[table] = damage(tables[table])
    assert (name, severity) in failures(tables)


def test_lost_job_and_empty_fact_are_errors(tables):
    tables["fact_job_posting"] = tables["fact_job_posting"].filter("job_key <> 'a'")
    assert ("fact: không mất tin so với Silver", ERROR) in failures(tables)
    tables["fact_job_posting"] = tables["fact_job_posting"].limit(0)
    assert ("fact có dữ liệu", ERROR) in failures(tables)


def test_stale_source_is_only_a_warning(silver, tables):  # noqa: F811
    tables["fact_job_posting"] = gold.build_fact(silver(job("a"), job("c", source="itviec", last_seen_date=OLD)), AS_OF)
    assert ("nguồn không được cập nhật quá 1 ngày", WARN) in failures(tables)


def test_results_are_saved_once_per_day(spark, tables):
    results = run_checks(tables, AS_OF)
    save_results(spark, results, AS_OF)
    save_results(spark, results, AS_OF)
    assert spark.table(RESULTS_TABLE).count() == len(results)
