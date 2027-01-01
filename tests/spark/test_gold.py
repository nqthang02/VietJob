"""Star schema và mart: gộp công ty, gộp tin trùng, tin đang tuyển, các con số trên dashboard."""

from datetime import date, datetime

import pytest
from pyspark.sql import functions as F

from spark_jobs.common.reference import COMPANY_ALIASES
from spark_jobs.gold import build_marts as marts
from spark_jobs.gold import build_star_schema as gold

AS_OF = date(2026, 12, 26)
OLD = date(2026, 12, 20)
TR = 1_000_000.0
SCHEMA = """job_key string, source string, source_job_id string, title string, company_name string, company_size string,
    job_function string, job_level string, years_experience int, is_salary_visible boolean, salary_min_vnd double,
    salary_max_vnd double, skills array<string>, cities array<string>, posted_at timestamp, expires_at timestamp,
    source_updated_at timestamp, first_seen_date date, last_seen_date date, job_url string"""


def job(key, **changes):
    row = dict(job_key=key, source="vietnamworks", source_job_id=key, title="Data Engineer", company_name="ACME",
               company_size=None, job_function="Data", job_level="Experienced", years_experience=None,
               is_salary_visible=False, salary_min_vnd=None, salary_max_vnd=None, skills=["SQL"], cities=["Hà Nội"],
               posted_at=datetime(2026, 12, 20), expires_at=None, source_updated_at=datetime(2026, 12, 20),
               first_seen_date=OLD, last_seen_date=AS_OF, job_url="https://x")
    return {**row, **changes}


@pytest.fixture
def silver(spark):
    fields = [c.split()[0] for c in SCHEMA.replace("\n", " ").split(",")]
    return lambda *jobs: spark.createDataFrame([tuple(j[f] for f in fields) for j in jobs], SCHEMA)


def keys(spark, names):
    df = spark.createDataFrame([(n,) for n in names], "n string")
    return {r["n"]: r["k"] for r in df.select("n", gold.company_name_norm(F.col("n")).alias("k")).collect()}


@pytest.mark.parametrize("same", [
    ["CÔNG TY TNHH CÔNG NGHỆ HUAWEI VIỆT NAM", "Công ty TNHH Công nghệ Huawei Việt Nam"],
    ["ACME Vietnam Co., Ltd.", "Acme", "Công Ty Cổ Phần ACME"],
    ["MB Bank", "Ngân Hàng TMCP Quân Đội", "NGÂN HÀNG TMCP QUÂN ĐỘI – MBBANK"],
    ["VPBank", "Ngân Hàng TMCP Việt Nam Thịnh Vượng - VPBANK"],
])
def test_same_company_gets_one_key(spark, same):
    assert len(set(keys(spark, same).values())) == 1


def test_different_companies_stay_apart(spark):
    names = ["FPT Software", "FPT IS", "Viettel Group", "Viettel Cyber Security", "VPBank", "Công Ty Cổ Phần Chứng Khoán Vpbank",
             "Công ty TNHH", "Công ty Cổ phần"]
    assert len(set(keys(spark, names).values())) == len(names)


def test_alias_table_keys_are_reachable(spark):
    """Khóa viết sai dạng chuẩn hóa sẽ không bao giờ khớp -> alias vô tác dụng mà không ai biết."""
    result = keys(spark, list(COMPANY_ALIASES))
    assert result == COMPANY_ALIASES


def test_same_posting_on_two_sites_is_counted_once(silver):
    rows = {r["job_key"]: r for r in gold.build_fact(silver(
        job("a", title="Senior Data Engineer (AWS)", company_name="ACME Vietnam"),
        job("b", title="SENIOR DATA ENGINEER - AWS", company_name="Công ty TNHH ACME", source="careerviet"),
        job("c", title="Data Analyst", company_name="ACME"),
        job("d", company_name=None), job("e", company_name=None),
    ), AS_OF).collect()}
    assert rows["a"]["canonical_job_key"] == rows["b"]["canonical_job_key"]
    assert len({r["canonical_job_key"] for r in rows.values()}) == 4      # tin ẩn danh không bị gộp vào nhau


def test_active_means_seen_in_latest_crawl_of_that_source(silver):
    rows = gold.build_fact(silver(
        job("moi"), job("bien-mat", last_seen_date=OLD),
        job("nguon-loi", source="itviec", last_seen_date=OLD),             # itviec chỉ crawl được tới OLD
        job("het-han", expires_at=datetime(2026, 12, 25, 23, 59)),
        job("han-hom-nay", expires_at=datetime(2026, 12, 26, 0, 0)),
    ), AS_OF).collect()
    assert {r["job_key"] for r in rows if r["is_active"]} == {"moi", "nguon-loi", "han-hom-nay"}


def test_salary_mid_and_days_observed(silver):
    rows = {r["job_key"]: r for r in gold.build_fact(silver(
        job("ca-hai", salary_min_vnd=20 * TR, salary_max_vnd=30 * TR), job("tran", salary_max_vnd=30 * TR),
        job("san", salary_min_vnd=12 * TR), job("khong"),
    ), AS_OF).collect()}
    assert {k: r["salary_mid_vnd"] for k, r in rows.items()} == {"ca-hai": 25 * TR, "tran": 30 * TR, "san": 12 * TR, "khong": None}
    assert rows["khong"]["days_observed"] == 7


def test_dimensions_are_unique_and_cover_every_fact(silver):
    data = silver(job("a", skills=["SQL", "sql"], company_name="Acme Co., Ltd"), job("b", skills=["Python"], cities=[]),
                  job("c", company_name=None, expires_at=datetime(2027, 1, 31)))
    fact, company, dates = gold.build_fact(data, AS_OF), gold.build_dim_company(data), gold.build_dim_date(data)
    skill, job_skill = gold.build_skill(data)
    location, job_location = gold.build_location(data)
    for dim, key in ((company, "company_key"), (skill, "skill_key"), (location, "location_key"), (dates, "date_key")):
        assert dim.count() == dim.select(key).distinct().count(), key
    assert job_skill.count() == 3                                          # "SQL" và "sql" của tin a là một
    assert not fact.filter("company_key IS NOT NULL").join(company, "company_key", "left_anti").count()
    assert not job_skill.join(skill, "skill_key", "left_anti").count()
    assert not job_location.join(location, "location_key", "left_anti").count()
    for column in ("posted_date_key", "expires_date_key", "first_seen_date_key", "last_seen_date_key"):
        used = fact.filter(F.col(column).isNotNull()).select(F.col(column).alias("date_key"))
        assert not used.join(dates, "date_key", "left_anti").count(), column


@pytest.fixture
def mart(spark, silver):
    data = silver(
        job("1", salary_min_vnd=10 * TR, salary_max_vnd=10 * TR, job_level="Fresher"),
        job("2", title="BA", salary_min_vnd=20 * TR, salary_max_vnd=20 * TR),
        job("3", title="QA", salary_min_vnd=30 * TR, salary_max_vnd=30 * TR, skills=["SQL", "Python"]),
        job("4", title="QC", salary_min_vnd=60 * TR, salary_max_vnd=60 * TR, company_name="Beta"),
        job("5", source="itviec", skills=["Python"], job_function=None),    # trùng tin 1, đăng ở trang khác
        job("6", title="Đã đóng", last_seen_date=OLD, salary_min_vnd=900 * TR, salary_max_vnd=900 * TR),
    )
    spark.sql("CREATE NAMESPACE IF NOT EXISTS gold")
    skill, job_skill = gold.build_skill(data)
    location, job_location = gold.build_location(data)
    for name, df in {"fact_job_posting": gold.build_fact(data, AS_OF), "dim_company": gold.build_dim_company(data),
                     "dim_date": gold.build_dim_date(data), "dim_skill": skill, "bridge_job_skill": job_skill,
                     "dim_location": location, "bridge_job_location": job_location}.items():
        gold.write(df, name, "test")
    return lambda name: [r.asDict() for r in spark.sql(
        marts.MARTS[name].format(as_of=AS_OF, min_samples=marts.MIN_SALARY_SAMPLES)).collect()]


def test_mart_numbers(mart):
    overview = mart("mart_overview")[0]
    assert (overview["active_jobs"], overview["unique_active_jobs"], overview["total_jobs"]) == (5, 4, 6)
    assert (overview["companies_hiring"], overview["active_sources"], float(overview["pct_with_salary"])) == (2, 2, 80.0)
    assert overview["median_salary_vnd"] == 20 * TR                         # tin đã đóng 900 triệu không được tính

    skills = {r["skill_name"]: r for r in mart("mart_skill_demand")}
    assert (skills["SQL"]["active_jobs"], skills["SQL"]["demand_rank"]) == (4, 1)
    assert skills["SQL"]["median_salary_vnd"] == 20 * TR
    assert skills["Python"]["median_salary_vnd"] is None                    # chỉ 1 mẫu lương -> không kết luận

    levels = {r["job_level"]: r for r in mart("mart_salary_by_level")}
    assert levels["Fresher"]["median_salary_vnd"] is None and levels["Experienced"]["median_salary_vnd"] == 30 * TR

    sources = {r["source"]: r for r in mart("mart_source_overview")}
    assert sources["itviec"]["also_on_other_sources"] == 1 and sources["vietnamworks"]["also_on_other_sources"] == 1
    assert all(r["job_function"] for r in mart("mart_job_function"))


def test_every_mart_query_runs(mart):
    assert all(mart(name) for name in marts.MARTS)


def test_only_jobs_in_vietnam(silver):
    kept = gold.in_vietnam(silver(
        job("ha-noi"), job("nhat", cities=["Nước ngoài"]), job("ca-hai", cities=["Nước ngoài", "Đà Nẵng"]),
        job("khong-ghi", cities=[]), job("null", cities=None),
    )).collect()
    assert {r["job_key"] for r in kept} == {"ha-noi", "ca-hai", "khong-ghi", "null"}


def test_refreshed_posting_keeps_its_earliest_date(silver):
    rows = {r["job_key"]: r["posted_date_key"] for r in gold.build_fact(silver(
        job("lam-moi", posted_at=datetime(2026, 12, 26, 8)), job("cu", posted_at=datetime(2026, 12, 10)), job("khong", posted_at=None),
    ), AS_OF).collect()}
    assert rows == {"lam-moi": 20261220, "cu": 20261210, "khong": None}
