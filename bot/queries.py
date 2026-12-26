"""Truy vấn tầng Gold qua Trino.

Mọi giá trị người dùng nhập đều truyền bằng tham số `?` (prepared statement), không ghép chuỗi SQL
-> chống SQL injection. Riêng LIMIT được ép kiểu int và giới hạn khoảng trước khi đưa vào câu lệnh.
"""

from __future__ import annotations

import os
from contextlib import closing
from functools import lru_cache

from trino.dbapi import connect

from bot.text import resolve_cities, whole_word_pattern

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


def similar_skills(text: str, n: int = 5) -> list[str]:
    rows = fetch_all(
        f"SELECT skill_name FROM dim_skill WHERE lower(skill_name) LIKE lower(?) "
        f"ORDER BY total_postings DESC LIMIT {_limit(n)}",
        [f"%{text.strip()}%"],
    )
    return [r["skill_name"] for r in rows]


def salary_by_level() -> list[dict]:
    return fetch_all("SELECT * FROM mart_salary_by_level ORDER BY level_order")


@lru_cache(maxsize=1)
def known_cities() -> tuple[str, ...]:
    return tuple(r["city"] for r in fetch_all("SELECT city FROM dim_location"))


def find_jobs(keyword: str, city: str | None = None) -> dict:
    """Mọi tin đang tuyển có kỹ năng HOẶC tiêu đề khớp từ khóa, lọc theo tỉnh/thành nếu có.

    Tìm cả tiêu đề vì CareerViet không có dữ liệu kỹ năng, và để gõ được chức danh ("Data Engineer").
    Trả về toàn bộ kết quả trong một lần truy vấn -> các trang bot hiển thị không lặp tin nhau.
    Tin trùng (cùng canonical_job_key) chỉ giữ một bản.
    """
    params: list = [keyword.strip(), whole_word_pattern(keyword)]
    city_filter = ""
    cities: list[str] = []
    if city:
        cities = resolve_cities(city, list(known_cities()))
        if not cities:
            return {"jobs": [], "cities": [], "unknown_city": True}
        placeholders = ", ".join("?" for _ in cities)
        city_filter = f"""
          AND EXISTS (
            SELECT 1 FROM bridge_job_location bl2
            JOIN dim_location l2 ON l2.location_key = bl2.location_key
            WHERE bl2.job_key = f.job_key AND l2.city IN ({placeholders}))"""
        params += cities

    rows = fetch_all(
        f"""
        WITH matched AS (
            SELECT f.*, row_number() OVER (
                       PARTITION BY f.canonical_job_key
                       ORDER BY f.salary_mid_vnd DESC NULLS LAST, f.job_key) AS copy_no
            FROM fact_job_posting f
            WHERE f.is_active
              AND (EXISTS (
                      SELECT 1 FROM bridge_job_skill bs
                      JOIN dim_skill s ON s.skill_key = bs.skill_key
                      WHERE bs.job_key = f.job_key AND lower(s.skill_name) = lower(?))
                   OR regexp_like(lower(f.title), ?))
              {city_filter}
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
    return {"jobs": rows, "cities": cities, "unknown_city": False}
