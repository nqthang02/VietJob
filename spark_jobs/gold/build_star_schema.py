"""Silver -> Gold: Star Schema phục vụ phân tích.

    fact_job_posting ─┬─ dim_company
                      ├─ dim_date (posted / expires / first_seen / last_seen)
                      ├─ bridge_job_skill ── dim_skill        (nhiều-nhiều)
                      └─ bridge_job_location ── dim_location  (nhiều-nhiều)

Gold được dựng lại toàn bộ mỗi lần chạy (createOrReplace): dữ liệu vài nghìn đến vài trăm
nghìn dòng nên rebuild rẻ, đơn giản và luôn nhất quán; Iceberg vẫn giữ snapshot cũ để time travel.
Khi dữ liệu lớn hơn nhiều mới cần chuyển sang cập nhật tăng dần.

Chạy: spark-submit spark_jobs/gold/build_star_schema.py --date 2026-11-30
  --date: ngày "tính đến" để xét hạn nộp. Tin đang tuyển = có trong lần crawl thành công gần nhất
          của nguồn đó và chưa hết hạn tính đến ngày này.
"""

from pyspark.sql import Column, DataFrame, Window
from pyspark.sql import functions as F

from spark_jobs.common.reference import ABROAD, COMPANY_ALIASES
from spark_jobs.common.spark import get_spark, parse_args

SILVER_TABLE = "silver.job_postings"


def date_key(col: Column) -> Column:
    return F.date_format(col, "yyyyMMdd").cast("int")


def name_key(col: Column) -> Column:
    """Khóa theo tên: không phân biệt hoa/thường, khoảng trắng thừa."""
    return F.md5(F.lower(F.regexp_replace(F.trim(col), r"\s+", " ")))


# Từ chung trong tên công ty, bỏ đi khi so khớp giữa các nguồn:
# "CÔNG TY TNHH CÔNG NGHỆ HUAWEI VIỆT NAM" và "Công ty TNHH Công nghệ Huawei Việt Nam" -> "công nghệ huawei"
COMPANY_NOISE_WORDS = (
    r"(?U)\b(công ty|cong ty|tnhh|cổ phần|co phan|cp|mtv|một thành viên|tập đoàn|jsc|co|ltd|limited|"
    r"llc|inc|corp|corporation|company|group|vietnam|việt nam|viet nam)\b"
)


def normalize_text(col: Column) -> Column:
    """lower + bỏ dấu câu + gộp khoảng trắng (giữ chữ có dấu tiếng Việt)."""
    text = F.regexp_replace(F.lower(F.trim(col)), r"(?U)[^\p{L}\p{N}\s]", " ")
    return F.trim(F.regexp_replace(text, r"\s+", " "))


def company_name_norm(col: Column) -> Column:
    stripped = F.trim(F.regexp_replace(F.regexp_replace(normalize_text(col), COMPANY_NOISE_WORDS, " "), r"\s+", " "))
    # Tên chỉ toàn từ chung (hiếm) -> giữ nguyên bản đã chuẩn hóa để không gộp nhầm
    name = F.when(stripped != "", stripped).otherwise(normalize_text(col))
    aliases = F.create_map(*[F.lit(x) for pair in COMPANY_ALIASES.items() for x in pair])
    return F.coalesce(F.element_at(aliases, name), name)


def company_key(col: Column) -> Column:
    return F.md5(company_name_norm(col))


def canonical_job_key() -> Column:
    """Cùng công ty + cùng tiêu đề (đã chuẩn hóa) = cùng một tin đăng trên nhiều trang.
    Tin ẩn danh không so khớp được -> dùng job_key riêng."""
    return F.when(
        F.col("company_name").isNotNull(),
        F.md5(F.concat_ws("|", company_name_norm(F.col("company_name")), normalize_text(F.col("title")))),
    ).otherwise(F.col("job_key"))


def write(df: DataFrame, table: str, comment: str) -> int:
    df.writeTo(f"gold.{table}").using("iceberg").tableProperty("comment", comment).createOrReplace()
    count = df.sparkSession.table(f"gold.{table}").count()
    print(f"[gold] gold.{table}: {count} dòng")
    return count


def build_dim_date(silver: DataFrame) -> DataFrame:
    bounds = silver.select(
        F.least(F.min(F.to_date("posted_at")), F.min("first_seen_date")).alias("lo"),
        F.greatest(F.max(F.to_date("expires_at")), F.max("last_seen_date")).alias("hi"),
    )
    days = bounds.select(F.explode(F.sequence("lo", "hi")).alias("date"))
    return days.select(
        date_key(F.col("date")).alias("date_key"),
        "date",
        F.year("date").alias("year"),
        F.quarter("date").alias("quarter"),
        F.month("date").alias("month"),
        F.weekofyear("date").alias("week_of_year"),
        F.dayofmonth("date").alias("day"),
        F.date_format("date", "EEEE").alias("day_name"),
        F.dayofweek("date").isin(1, 7).alias("is_weekend"),
    )


def in_vietnam(silver: DataFrame) -> DataFrame:
    """Bỏ tin chỉ làm ở nước ngoài. Tin không ghi nơi làm, hoặc có ít nhất một nơi ở Việt Nam, vẫn được giữ.

    Lọc ở Gold chứ không ở crawler hay Silver: dữ liệu gốc còn nguyên, đổi ý thì chỉ cần dựng lại Gold.
    """
    abroad = (F.size("cities") > 0) & F.forall("cities", lambda city: city == ABROAD)
    return silver.filter(~F.coalesce(abroad, F.lit(False)))


def build_dim_company(silver: DataFrame) -> DataFrame:
    # Gộp công ty theo tên chuẩn hóa -> cùng công ty trên nhiều nguồn là một dòng
    named = silver.filter(F.col("company_name").isNotNull())
    return named.groupBy(company_key(F.col("company_name")).alias("company_key")).agg(
        # Tên hiển thị = cách viết phổ biến nhất (tránh chọn bản VIẾT HOA TOÀN BỘ của một nguồn)
        F.mode("company_name").alias("company_name"),
        F.max_by("company_size", F.when(F.col("company_size").isNotNull(), F.col("source_updated_at"))).alias(
            "company_size"
        ),
        F.array_sort(F.collect_set("source")).alias("sources"),
        F.count("*").alias("total_postings"),
    )


def build_skill(silver: DataFrame) -> tuple[DataFrame, DataFrame]:
    exploded = silver.select("job_key", F.explode("skills").alias("skill_name")).withColumn(
        "skill_key", name_key(F.col("skill_name"))
    )
    # Tên hiển thị = cách viết phổ biến nhất của kỹ năng
    dim = exploded.groupBy("skill_key").agg(
        F.mode("skill_name").alias("skill_name"),
        F.countDistinct("job_key").alias("total_postings"),
    )
    bridge = exploded.select("job_key", "skill_key").distinct()
    return dim, bridge


def build_location(silver: DataFrame) -> tuple[DataFrame, DataFrame]:
    exploded = silver.select("job_key", F.explode("cities").alias("city")).withColumn(
        "location_key", name_key(F.col("city"))
    )
    dim = exploded.groupBy("location_key").agg(F.first("city").alias("city"))
    bridge = exploded.select("job_key", "location_key").distinct()
    return dim, bridge


def build_fact(silver: DataFrame, as_of) -> DataFrame:
    salary_mid = (
        F.when(F.col("salary_min_vnd").isNotNull() & F.col("salary_max_vnd").isNotNull(),
               (F.col("salary_min_vnd") + F.col("salary_max_vnd")) / 2)
        .otherwise(F.coalesce("salary_min_vnd", "salary_max_vnd"))
    )
    # Đang tuyển = xuất hiện trong lần crawl THÀNH CÔNG gần nhất của chính nguồn đó và chưa hết hạn.
    # So theo từng nguồn (không so với ngày hôm nay): một nguồn crawl lỗi thì tin của nó giữ trạng thái
    # của lần gần nhất, thay vì đột ngột bị coi là đã đóng hết.
    latest_crawl = F.max("last_seen_date").over(Window.partitionBy("source"))
    is_active = (F.col("last_seen_date") == latest_crawl) & (
        F.col("expires_at").isNull() | (F.to_date("expires_at") >= F.lit(as_of))
    )
    return silver.select(
        "job_key",
        canonical_job_key().alias("canonical_job_key"),
        "source",
        "source_job_id",
        "title",
        F.when(F.col("company_name").isNotNull(), company_key(F.col("company_name"))).alias("company_key"),
        "job_function",
        "job_level",
        "years_experience",
        # Nhiều trang chỉ cho ngày "cập nhật", làm mới tin là ngày nhảy lên. Đã thấy tin từ hôm nào
        # thì tin không thể được đăng sau hôm đó.
        F.when(F.col("posted_at").isNotNull(), date_key(F.least(F.to_date("posted_at"), F.col("first_seen_date"))))
        .alias("posted_date_key"),
        date_key(F.col("expires_at")).alias("expires_date_key"),
        date_key(F.col("first_seen_date")).alias("first_seen_date_key"),
        date_key(F.col("last_seen_date")).alias("last_seen_date_key"),
        "is_salary_visible",
        "salary_min_vnd",
        "salary_max_vnd",
        F.round(salary_mid, -3).alias("salary_mid_vnd"),
        F.size("skills").alias("skill_count"),
        is_active.alias("is_active"),
        (F.datediff("last_seen_date", "first_seen_date") + 1).alias("days_observed"),
        "job_url",
    )


def main() -> None:
    args = parse_args("Silver -> Gold star schema", with_source=False)
    spark = get_spark("gold-star-schema")
    spark.sql("CREATE NAMESPACE IF NOT EXISTS gold")

    silver = in_vietnam(spark.table(SILVER_TABLE)).cache()
    if silver.isEmpty():
        raise SystemExit("silver.job_postings trống — chạy silver trước")

    dim_skill, bridge_skill = build_skill(silver)
    dim_location, bridge_location = build_location(silver)

    write(build_dim_date(silver), "dim_date", "Dimension ngày")
    write(build_dim_company(silver), "dim_company", "Dimension công ty (gộp theo tên chuẩn hóa)")
    write(dim_skill, "dim_skill", "Dimension kỹ năng")
    write(dim_location, "dim_location", "Dimension tỉnh/thành")
    write(bridge_skill, "bridge_job_skill", "Bridge tin tuyển dụng - kỹ năng")
    write(bridge_location, "bridge_job_location", "Bridge tin tuyển dụng - địa điểm")
    fact_rows = write(build_fact(silver, args.date), "fact_job_posting", "Fact: mỗi dòng một tin tuyển dụng")

    active = spark.table("gold.fact_job_posting").filter("is_active").count()
    print(f"[gold] as_of={args.date}: {fact_rows} tin, {active} đang tuyển")
    spark.stop()


if __name__ == "__main__":
    main()
