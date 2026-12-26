"""Parser CareerViet: raw_json (thẻ tin trên trang danh sách) -> cột chung.

Đặc thù nguồn:
- Lương dạng chữ: "Cạnh tranh" | "Lương: 20 - 50 Triệu VND" | "Lương: Lên đến 45 Triệu VND"
  | "Lương: Trên 12 Triệu VND" | "Lương: 1.550 - 2.000 USD" (dấu chấm phân cách hàng nghìn).
- Ngày: "Hạn nộp : 15-12-2026", "Cập nhật : 02-12-2026", "Cơ hội ứng tuyển chỉ còn : Hôm nay".
- Không có kỹ năng trên trang danh sách -> skills rỗng.
- Cấp bậc chỉ suy ra được với tag "Mới tốt nghiệp / Thực tập".
"""

from pyspark.sql import Column, DataFrame
from pyspark.sql import functions as F
from pyspark.sql import types as T

RAW_SCHEMA = T.StructType(
    [
        T.StructField("job_id", T.StringType()),
        T.StructField("url", T.StringType()),
        T.StructField("title", T.StringType()),
        T.StructField("company_name", T.StringType()),
        T.StructField("company_url", T.StringType()),
        T.StructField("salary_text", T.StringType()),
        T.StructField("locations", T.ArrayType(T.StringType())),
        T.StructField("time_items", T.ArrayType(T.StringType())),
        T.StructField("tags", T.ArrayType(T.StringType())),
        T.StructField("crawled_at", T.StringType()),
    ]
)

ENTRY_LEVEL_TAG = "Mới tốt nghiệp / Thực tập"


def salary_bounds(text: Column) -> tuple[Column, Column, Column, Column]:
    """-> (có công khai lương, min, max, đơn vị tiền). Số tiền trả về theo đơn vị gốc (VND hoặc USD)."""
    visible = F.coalesce(text.rlike(r"\d"), F.lit(False))
    currency = F.when(text.rlike("USD"), "USD").when(visible, "VND")
    multiplier = F.when(text.rlike("(?i)triệu"), F.lit(1_000_000.0)).otherwise(F.lit(1.0))
    # Bỏ dấu chấm phân cách hàng nghìn ("1.550" -> "1550"), dấu phẩy thập phân -> dấu chấm
    numbers = F.regexp_extract_all(F.regexp_replace(text, r"\.", ""), F.lit(r"(\d+(?:,\d+)?)"), F.lit(1))

    def nth(i: int) -> Column:
        return F.regexp_replace(F.element_at(numbers, i), ",", ".").cast("double") * multiplier

    up_to = text.rlike("(?i)lên đến|tới|up to")
    at_least = text.rlike("(?i)trên|từ|from")
    low = F.when(visible & ~up_to, nth(1))
    high = F.when(visible & up_to, nth(1)).when(visible & ~at_least, nth(2))
    return visible, low, high, currency


def date_after(label: str, text: Column) -> Column:
    return F.to_date(F.regexp_extract(text, label + r"\s*:\s*(\d{2}-\d{2}-\d{4})", 1), "dd-MM-yyyy")


def parse(bronze: DataFrame) -> DataFrame:
    df = bronze.select("crawl_date", F.from_json("raw_json", RAW_SCHEMA).alias("j"))
    crawled_at = F.to_timestamp("j.crawled_at")
    times = F.concat_ws(" | ", F.col("j.time_items"))
    updated = date_after("Cập nhật", times)
    deadline = F.coalesce(
        date_after("Hạn nộp", times),
        F.when(times.rlike("Hôm nay"), F.to_date(crawled_at)),
    )
    visible, low, high, currency = salary_bounds(F.col("j.salary_text"))
    return df.select(
        "crawl_date",
        F.col("j.job_id").alias("source_job_id"),
        F.col("j.url").alias("job_url"),
        F.col("j.title").alias("title"),
        F.nullif(F.regexp_extract("j.company_url", r"\.([0-9A-Fa-f]+)\.html$", 1), F.lit("")).alias(
            "company_source_id"
        ),
        F.col("j.company_name").alias("company_name"),
        F.lit(None).cast("string").alias("company_size"),
        F.lit(None).cast("string").alias("job_function"),
        F.when(F.array_contains("j.tags", ENTRY_LEVEL_TAG), F.lit(ENTRY_LEVEL_TAG)).alias("job_level_raw"),
        F.lit(None).cast("int").alias("years_experience_raw"),
        visible.alias("salary_visible"),
        low.alias("salary_min_raw"),
        high.alias("salary_max_raw"),
        currency.alias("salary_currency"),
        F.lit("month").alias("salary_period"),
        F.array().cast("array<string>").alias("skills_raw"),
        F.coalesce(F.col("j.locations"), F.array().cast("array<string>")).alias("cities_raw"),
        F.lit(None).cast("string").alias("description_html"),
        F.lit(None).cast("string").alias("requirement_html"),
        updated.cast("timestamp").alias("posted_at"),
        deadline.cast("timestamp").alias("expires_at"),
        F.coalesce(updated.cast("timestamp"), crawled_at).alias("source_updated_at"),
    )
