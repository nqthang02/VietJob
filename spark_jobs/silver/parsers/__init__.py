"""Mỗi nguồn một parser: raw_json (Bronze) -> các cột chung (chưa chuẩn hóa).

Cột đầu ra bắt buộc của mọi parser (xem COMMON_COLUMNS):
  source_job_id, job_url, title, company_source_id, company_name, company_size,
  job_function, job_level_raw, years_experience_raw,
  salary_visible, salary_min_raw, salary_max_raw, salary_currency, salary_period ('month' | 'year'),
  skills_raw array<string>, cities_raw array<string>,
  description_html, requirement_html, posted_at, expires_at, source_updated_at
Nguồn không có thông tin nào đó thì trả về NULL đúng kiểu dữ liệu.
"""

from spark_jobs.silver.parsers import careerlink, careerviet, itviec, vietnamworks

PARSERS = {
    "vietnamworks": vietnamworks.parse,
    "itviec": itviec.parse,
    "careerviet": careerviet.parse,
    "careerlink": careerlink.parse,
}

COMMON_COLUMNS = [
    "source_job_id", "job_url", "title", "company_source_id", "company_name", "company_size",
    "job_function", "job_level_raw", "years_experience_raw",
    "salary_visible", "salary_min_raw", "salary_max_raw", "salary_currency", "salary_period",
    "skills_raw", "cities_raw", "description_html", "requirement_html",
    "posted_at", "expires_at", "source_updated_at",
]
