"""Đọc mức lương viết bằng chữ: "20 - 50 Triệu VND", "Lên đến 45 triệu", "1,000 USD - 2,000 USD", "Cạnh tranh"."""

from pyspark.sql import Column
from pyspark.sql import functions as F


def salary_bounds(text: Column) -> tuple[Column, Column, Column, Column]:
    """-> (có công khai lương, min, max, đơn vị tiền). Số tiền trả về theo đơn vị gốc (VND hoặc USD)."""
    visible = F.coalesce(text.rlike(r"\d"), F.lit(False))
    currency = F.when(text.rlike("USD"), "USD").when(visible, "VND")
    multiplier = F.when(text.rlike("(?i)triệu"), F.lit(1_000_000.0)).otherwise(F.lit(1.0))
    # Dấu đứng trước đúng 3 chữ số là phân cách hàng nghìn ("1.550", "1,000"); còn lại là thập phân ("12,5", "3.8")
    plain = F.regexp_replace(text, r"(?<=\d)[.,](?=\d{3}(?!\d))", "")
    numbers = F.regexp_extract_all(plain, F.lit(r"(\d+(?:[.,]\d+)?)"), F.lit(1))

    def nth(i: int) -> Column:
        return F.regexp_replace(F.element_at(numbers, i), ",", ".").cast("double") * multiplier

    up_to = text.rlike("(?i)lên đến|tới|dưới|up to")
    at_least = text.rlike("(?i)trên|từ|from")
    low = F.when(visible & ~up_to, nth(1))
    # Chỉ ghi một con số ("20 triệu") nghĩa là trả đúng mức đó
    high = F.when(visible & up_to, nth(1)).when(visible & ~at_least, F.coalesce(nth(2), nth(1)))
    return visible, low, high, currency
