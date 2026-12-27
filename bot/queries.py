"""Truy vấn tầng Gold qua Trino.

Mọi giá trị người dùng nhập đều truyền bằng tham số `?` (prepared statement), không ghép chuỗi SQL
-> chống SQL injection. Riêng LIMIT được ép kiểu int và giới hạn khoảng trước khi đưa vào câu lệnh.
"""

from __future__ import annotations

import os
from contextlib import closing
from dataclasses import dataclass
from datetime import date

from trino.dbapi import connect

from bot.roles import role_pattern
from bot.search import Vocabulary
from bot.text import from_key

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
        return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]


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
    jobs = fetch_all("SELECT title, job_function, source FROM fact_job_posting WHERE is_active")
    cities = fetch_all("SELECT city FROM mart_location_demand ORDER BY demand_rank")
    functions = [j["job_function"] for j in jobs if j["job_function"]]
    return Vocabulary.build(
        skills=[s["skill_name"] for s in skills],
        titles=[f"{j['title']} | {j['job_function'] if j['source'] == 'itviec' else ''}" for j in jobs],
        functions=functions,
        cities=[c["city"] for c in cities],
        latest=latest_updates(),
    )


# Cấp bậc nhận ra được từ tiêu đề, cho các nguồn không ghi cấp bậc (ITviec, phần lớn CareerViet)
LEVEL_TITLE_PATTERNS = {
    "Intern": r"\bintern(ship)?s?\b|thực tập",
    "Fresher": r"\bfreshers?\b|mới tốt nghiệp",
}


@dataclass
class SearchResult:
    jobs: list[dict]        # tối đa MAX_JOBS tin đầu
    total: int              # tổng số tin thỏa điều kiện, có thể lớn hơn len(jobs)
    latest: dict[str, date]  # {nguồn: ngày dữ liệu gần nhất}


def latest_updates() -> dict[str, date]:
    rows = fetch_all("SELECT source, max(last_seen_date_key) AS latest FROM fact_job_posting GROUP BY source")
    return {r["source"]: from_key(r["latest"]) for r in rows}


def find_jobs(title: str | None = None, skills: list[str] | None = None, cities: list[str] | None = None,
              level: str | None = None, posted_since: date | None = None) -> SearchResult:
    """Tin đang tuyển, tin khớp nhiều kỹ năng nhất xếp trước, rồi tới tin mới đăng.

    - title: khớp nguyên từ trong tiêu đề, hoặc nhóm nghề của ITviec (các nguồn khác chia nhóm quá rộng),
      kể cả tên gọi khác của cùng nghề (bot/roles.py)
    - skills: có trong danh sách kỹ năng hoặc được nhắc trong tiêu đề. Cần khớp ÍT NHẤT MỘT; nhưng nếu đã có
      title thì chỉ dùng để xếp hạng, vì nhiều tin (toàn bộ CareerViet) không ghi kỹ năng
    - level: theo cấp bậc của nguồn; Intern/Fresher nhận thêm từ tiêu đề
    Trả về toàn bộ kết quả trong một lần truy vấn -> các trang bot hiển thị không lặp tin nhau.
    Tin trùng (cùng canonical_job_key) chỉ giữ một bản.
    """
    skills = skills or []
    if not (title or skills or cities or level or posted_since):
        raise ValueError("Cần ít nhất một điều kiện tìm kiếm")

    # Dấu ? được điền theo thứ tự xuất hiện trong câu SQL: phần SELECT (kỹ năng) trước, WHERE sau
    params: list = []
    matches = []
    for skill in skills:
        matches.append("IF(contains(js.names, lower(?)) OR regexp_like(lower(f.title), ?), CAST(? AS varchar))")
        params += [skill, role_pattern(skill), skill]
    matched = f"filter(ARRAY[{', '.join(matches)}], x -> x IS NOT NULL)" if matches else "CAST(ARRAY[] AS array(varchar))"

    conditions = ["f.is_active"]
    if title:
        conditions.append("""(regexp_like(lower(f.title), ?)
               OR (f.source = 'itviec' AND regexp_like(lower(f.job_function), ?)))""")
        params += [role_pattern(title)] * 2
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
    if posted_since:
        conditions.append("f.posted_date_key >= ?")
        params.append(int(f"{posted_since:%Y%m%d}"))

    rows = fetch_all(
        f"""
        WITH job_skills AS (
            SELECT bs.job_key, array_agg(lower(s.skill_name)) AS names
            FROM bridge_job_skill bs JOIN dim_skill s ON s.skill_key = bs.skill_key
            GROUP BY bs.job_key
        ),
        candidates AS (
            SELECT f.*, {matched} AS matched_skills, js.names IS NOT NULL AS has_skills
            FROM fact_job_posting f
            LEFT JOIN job_skills js ON js.job_key = f.job_key
            WHERE {" AND ".join(conditions)}
        ),
        ranked AS (
            SELECT c.*, row_number() OVER (
                       PARTITION BY c.canonical_job_key
                       ORDER BY cardinality(c.matched_skills) DESC, c.salary_mid_vnd DESC NULLS LAST, c.job_key) AS copy_no
            FROM candidates c
            {"WHERE cardinality(c.matched_skills) > 0" if skills and not title else ""}
        ),
        locations AS (
            SELECT bl.job_key, array_join(array_sort(array_agg(DISTINCT l.city)), ', ') AS cities
            FROM bridge_job_location bl
            JOIN dim_location l ON l.location_key = bl.location_key
            GROUP BY bl.job_key
        )
        SELECT r.canonical_job_key, r.title, c.company_name, r.source, r.job_url, r.posted_date_key,
               r.salary_min_vnd, r.salary_max_vnd, loc.cities, r.matched_skills, r.has_skills,
               count(*) OVER () AS total
        FROM ranked r
        LEFT JOIN dim_company c ON c.company_key = r.company_key
        LEFT JOIN locations loc ON loc.job_key = r.job_key
        WHERE r.copy_no = 1
        ORDER BY cardinality(r.matched_skills) DESC, r.posted_date_key DESC NULLS LAST,
                 r.salary_max_vnd DESC NULLS LAST, r.job_key
        LIMIT {MAX_JOBS}
        """,
        params,
    )
    return SearchResult(jobs=rows, total=rows[0]["total"] if rows else 0, latest=latest_updates())
