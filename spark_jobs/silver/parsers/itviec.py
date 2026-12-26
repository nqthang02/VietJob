"""Parser ITviec: raw_json (thẻ tin trên trang danh sách) -> cột chung.

Đặc thù nguồn:
- Thời gian đăng chỉ có dạng tương đối ("Posted 2 days ago") -> quy đổi theo crawled_at.
- Lương ẩn sau đăng nhập -> coi như không công khai.
- Không có cấp bậc, số năm kinh nghiệm, ngày hết hạn trên trang danh sách -> NULL.
- Địa điểm nhiều thành phố nối bằng " - " ("Ho Chi Minh - Ha Noi").
"""

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F
from pyspark.sql import types as T

RAW_SCHEMA = T.StructType(
    [
        T.StructField("job_key", T.StringType()),
        T.StructField("url", T.StringType()),
        T.StructField("title", T.StringType()),
        T.StructField("company_name", T.StringType()),
        T.StructField("company_slug", T.StringType()),
        T.StructField("posted_text", T.StringType()),
        T.StructField("location_text", T.StringType()),
        T.StructField("category", T.StringType()),
        T.StructField("skills", T.ArrayType(T.StringType())),
        T.StructField("crawled_at", T.StringType()),
    ]
)

SECONDS_PER_UNIT = {"minute": 60, "hour": 3600, "day": 86400, "week": 7 * 86400, "month": 30 * 86400,
                    "year": 365 * 86400}


def relative_to_timestamp(text: Column, reference: Column) -> Column:
    """'Posted 3 hours ago' + mốc crawl -> thời điểm đăng (xấp xỉ). Không khớp mẫu -> NULL."""
    pattern = r"(\d+)\+?\s+(minute|hour|day|week|month|year)s?\s+ago"
    amount = F.regexp_extract(text, pattern, 1)
    unit = F.regexp_extract(text, pattern, 2)
    seconds = F.lit(None).cast("long")
    for name, factor in SECONDS_PER_UNIT.items():
        seconds = F.when(unit == name, amount.cast("long") * factor).otherwise(seconds)
    return F.when(seconds.isNotNull(), F.timestamp_seconds(F.unix_timestamp(reference) - seconds))


def parse(bronze: DataFrame) -> DataFrame:
    df = bronze.select("crawl_date", F.from_json("raw_json", RAW_SCHEMA).alias("j"))
    crawled_at = F.to_timestamp("j.crawled_at")
    posted_at = relative_to_timestamp(F.col("j.posted_text"), crawled_at)
    return df.select(
        "crawl_date",
        F.col("j.job_key").alias("source_job_id"),
        F.col("j.url").alias("job_url"),
        F.col("j.title").alias("title"),
        F.col("j.company_slug").alias("company_source_id"),
        F.col("j.company_name").alias("company_name"),
        F.lit(None).cast("string").alias("company_size"),
        F.col("j.category").alias("job_function"),
        F.lit(None).cast("string").alias("job_level_raw"),
        F.lit(None).cast("int").alias("years_experience_raw"),
        F.lit(False).alias("salary_visible"),
        F.lit(None).cast("double").alias("salary_min_raw"),
        F.lit(None).cast("double").alias("salary_max_raw"),
        F.lit(None).cast("string").alias("salary_currency"),
        F.lit("month").alias("salary_period"),
        F.coalesce(F.col("j.skills"), F.array().cast("array<string>")).alias("skills_raw"),
        F.split(F.col("j.location_text"), r"\s+-\s+").alias("cities_raw"),
        F.lit(None).cast("string").alias("description_html"),
        F.lit(None).cast("string").alias("requirement_html"),
        posted_at.alias("posted_at"),
        F.lit(None).cast("timestamp").alias("expires_at"),
        F.coalesce(posted_at, crawled_at).alias("source_updated_at"),
    )
