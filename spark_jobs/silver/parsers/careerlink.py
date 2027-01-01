"""Parser CareerLink: raw_json (một dòng trên trang danh sách) -> cột chung.

Đặc thù nguồn:
- Có cấp bậc và khoảng năm kinh nghiệm ("2 - 5 năm kinh nghiệm" -> tối thiểu 2).
- Chỉ ghi ngày CẬP NHẬT, nhà tuyển dụng làm mới tin thì ngày này nhảy lên. Gold lấy ngày sớm hơn giữa nó
  và lần đầu mình thấy tin.
- Không có kỹ năng và hạn nộp trên trang danh sách.
"""

from pyspark.sql import DataFrame
from pyspark.sql import functions as F
from pyspark.sql import types as T

from spark_jobs.silver.parsers.salary_text import salary_bounds

RAW_SCHEMA = T.StructType(
    [
        T.StructField("job_id", T.StringType()),
        T.StructField("url", T.StringType()),
        T.StructField("title", T.StringType()),
        T.StructField("company_name", T.StringType()),
        T.StructField("company_url", T.StringType()),
        T.StructField("salary_text", T.StringType()),
        T.StructField("locations", T.ArrayType(T.StringType())),
        T.StructField("experience_text", T.StringType()),
        T.StructField("level_text", T.StringType()),
        T.StructField("updated_at", T.StringType()),
        T.StructField("crawled_at", T.StringType()),
    ]
)


def parse(bronze: DataFrame) -> DataFrame:
    df = bronze.select("crawl_date", F.from_json("raw_json", RAW_SCHEMA).alias("j"))
    updated_at = F.to_timestamp("j.updated_at")
    visible, low, high, currency = salary_bounds(F.col("j.salary_text"))
    return df.select(
        "crawl_date",
        F.col("j.job_id").alias("source_job_id"),
        F.col("j.url").alias("job_url"),
        F.col("j.title").alias("title"),
        F.nullif(F.regexp_extract("j.company_url", r"/(\d+)$", 1), F.lit("")).alias("company_source_id"),
        F.col("j.company_name").alias("company_name"),
        F.lit(None).cast("string").alias("company_size"),
        F.lit(None).cast("string").alias("job_function"),
        F.col("j.level_text").alias("job_level_raw"),
        F.regexp_extract("j.experience_text", r"(\d+)", 1).cast("int").alias("years_experience_raw"),
        visible.alias("salary_visible"),
        low.alias("salary_min_raw"),
        high.alias("salary_max_raw"),
        currency.alias("salary_currency"),
        F.lit("month").alias("salary_period"),
        F.array().cast("array<string>").alias("skills_raw"),
        F.coalesce(F.col("j.locations"), F.array().cast("array<string>")).alias("cities_raw"),
        F.lit(None).cast("string").alias("description_html"),
        F.lit(None).cast("string").alias("requirement_html"),
        updated_at.alias("posted_at"),
        F.lit(None).cast("timestamp").alias("expires_at"),
        F.coalesce(updated_at, F.to_timestamp("j.crawled_at")).alias("source_updated_at"),
    )
