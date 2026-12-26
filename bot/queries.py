"""Truy vấn tầng Gold qua Trino.

Mọi giá trị người dùng nhập đều truyền bằng tham số `?` (prepared statement), không ghép chuỗi SQL
-> chống SQL injection. Riêng LIMIT được ép kiểu int và giới hạn khoảng trước khi đưa vào câu lệnh.
"""

from __future__ import annotations

import os
from contextlib import closing

from trino.dbapi import connect

from bot.search import Vocabulary
from bot.text import whole_word_pattern

MAX_ROWS = 25
# Số tin tối đa cho một lần tìm (bot chia thành nhiều trang)
MAX_JOBS = 500


def _connection():
    return connect(
        host=os.environ.get("TRINO_HOST", "localhost"),
        port=int(os.environ.get("TRINO_PORT", "8080")),
        user="vietjob-bot",
        catalog="iceberg",
        schema="gold",
        http_scheme="http",
    )


def fetch_all(sql: str, params: list | None = None) -> list[dict]:
    with closing(_connection()) as conn:
        cur = conn.cursor()
        cur.execute(sql, params or [])
        columns = [d[0] for d in cur.description]
        return [dict(zip(columns, row)) for row in cur.fetchall()]


def _limit(n: int) -> int:
    return max(1, min(int(n), MAX_ROWS))


def overview() -> dict:
    summary = fetch_all("SELECT * FROM mart_overview")
    sources = fetch_all("SELECT * FROM mart_source_overview ORDER BY active_jobs DESC")
    return {"summary": summary[0] if summary else {}, "sources": sources}


def top_skills(n: int = 10) -> list[dict]:
    return fetch_all(
        f"SELECT skill_name, active_jobs, jobs_with_salary, median_salary_vnd "
        f"FROM mart_skill_demand ORDER BY demand_rank LIMIT {_limit(n)}"
    )


def skill_stats(skill: str) -> dict | None:
    rows = fetch_all(
        "SELECT skill_name, active_jobs, jobs_with_salary, median_salary_vnd, demand_rank "
        "FROM mart_skill_demand WHERE lower(skill_name) = lower(?)",
        [skill.strip()],
    )
    return rows[0] if rows else None


def skill_stats_or_empty(skill: str) -> dict:
    return skill_stats(skill) or {}


def load_vocabulary() -> Vocabulary:
    """Từ khóa có thật trong dữ liệu đang tuyển, dùng để gợi ý và sửa lỗi chính tả."""
    # Bỏ kỹ năng chỉ có 1 tin: phần lớn là cách viết lạ hoặc sai, không nên lấy làm chuẩn để sửa theo
    skills = fetch_all("SELECT skill_name FROM mart_skill_demand WHERE active_jobs >= 2 ORDER BY demand_rank")
    jobs = fetch_all("SELECT title, job_function FROM fact_job_posting WHERE is_active")
    cities = fetch_all("SELECT city FROM mart_location_demand ORDER BY demand_rank")
    functions = [j["job_function"] for j in jobs if j["job_function"]]
    return Vocabulary.build(
        skills=[s["skill_name"] for s in skills],
        titles=[f"{j['title']} | {j['job_function'] if is_specific(j['job_function']) else ''}" for j in jobs],
        functions=functions,
        cities=[c["city"] for c in cities],
    )


def is_specific(job_function: str | None) -> bool:
    """Nhóm gộp nhiều nghề ("Data Engineer/Data Analyst/AI") không cho biết tin thuộc nghề nào."""
    return bool(job_function) and "/" not in job_function


def salary_by_level() -> list[dict]:
    return fetch_all("SELECT * FROM mart_salary_by_level ORDER BY level_order")


# Cấp bậc nhận ra được từ tiêu đề, cho các nguồn không ghi cấp bậc (ITviec, phần lớn CareerViet)
LEVEL_TITLE_PATTERNS = {
    "Intern": r"\bintern(ship)?s?\b|thực tập",
    "Fresher": r"\bfreshers?\b|mới tốt nghiệp",
}


def find_jobs(title: str | None = None, skill: str | None = None, cities: list[str] | None = None,
              level: str | None = None) -> list[dict]:
    """Tin đang tuyển thỏa MỌI điều kiện được truyền vào (cần ít nhất một điều kiện).

    - title: khớp nguyên từ trong tiêu đề hoặc nhóm nghề
    - skill: có trong danh sách kỹ năng hoặc được nhắc trong tiêu đề (CareerViet không có dữ liệu kỹ năng)
    - level: theo cấp bậc của nguồn; Intern/Fresher nhận thêm từ tiêu đề
    Trả về toàn bộ kết quả trong một lần truy vấn -> các trang bot hiển thị không lặp tin nhau.
    Tin trùng (cùng canonical_job_key) chỉ giữ một bản.
    """
    conditions, params = [], []
    if title:
        conditions.append("""(regexp_like(lower(f.title), ?)
               OR (strpos(f.job_function, '/') = 0 AND regexp_like(lower(f.job_function), ?)))""")
        params += [whole_word_pattern(title)] * 2
    if skill:
        conditions.append("""(regexp_like(lower(f.title), ?) OR EXISTS (
                   SELECT 1 FROM bridge_job_skill bs JOIN dim_skill s ON s.skill_key = bs.skill_key
                   WHERE bs.job_key = f.job_key AND lower(s.skill_name) = lower(?)))""")
        params += [whole_word_pattern(skill), skill.strip()]
    if cities:
        placeholders = ", ".join("?" for _ in cities)
        conditions.append(f"""EXISTS (
                   SELECT 1 FROM bridge_job_location bl2 JOIN dim_location l2 ON l2.location_key = bl2.location_key
                   WHERE bl2.job_key = f.job_key AND l2.city IN ({placeholders}))""")
        params += cities
    if level:
        pattern = LEVEL_TITLE_PATTERNS.get(level)
        conditions.append("(f.job_level = ? OR regexp_like(lower(f.title), ?))" if pattern else "f.job_level = ?")
        params += [level, pattern] if pattern else [level]
    if not conditions:
        raise ValueError("Cần ít nhất một điều kiện tìm kiếm")

    return fetch_all(
        f"""
        WITH matched AS (
            SELECT f.*, row_number() OVER (
                       PARTITION BY f.canonical_job_key
                       ORDER BY f.salary_mid_vnd DESC NULLS LAST, f.job_key) AS copy_no
            FROM fact_job_posting f
            WHERE f.is_active AND {" AND ".join(conditions)}
        ),
        locations AS (
            SELECT bl.job_key, array_join(array_sort(array_agg(DISTINCT l.city)), ', ') AS cities
            FROM bridge_job_location bl
            JOIN dim_location l ON l.location_key = bl.location_key
            GROUP BY bl.job_key
        )
        SELECT m.canonical_job_key, m.title, c.company_name, m.source, m.job_url,
               m.salary_min_vnd, m.salary_max_vnd, loc.cities
        FROM matched m
        LEFT JOIN dim_company c ON c.company_key = m.company_key
        LEFT JOIN locations loc ON loc.job_key = m.job_key
        WHERE m.copy_no = 1
        ORDER BY m.first_seen_date_key DESC, m.salary_max_vnd DESC NULLS LAST, m.job_key
        LIMIT {MAX_JOBS}
        """,
        params,
    )
