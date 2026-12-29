"""Bản chụp dữ liệu serving (Postgres) giữ trong bộ nhớ.

Dữ liệu chỉ đổi mỗi ngày một lần và chỉ vài nghìn dòng, nên đọc hết một lần rồi lọc bằng Python:
- trang phản hồi nhanh, không tạo tải lên Postgres (chỉ còn một câu hỏi nhỏ "đã publish bản mới chưa?");
- dùng lại nguyên phần hiểu từ khóa của bot, nên web và bot cho cùng kết quả.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import cached_property

import psycopg
from psycopg.rows import dict_row

from bot.search import Vocabulary
from bot.text import from_key

log = logging.getLogger("vietjob.web")

RECHECK_SECONDS = 30
MAX_LOAD_ATTEMPTS = 3


@dataclass(frozen=True)
class Job:
    job_key: str
    canonical_job_key: str
    source: str
    title: str
    company: str | None
    job_function: str | None
    level: str | None
    posted: date | None
    salary_min: float | None
    salary_max: float | None
    salary_mid: float | None
    url: str
    skills: tuple[str, ...] = ()
    cities: tuple[str, ...] = ()

    @cached_property
    def title_lower(self) -> str:
        return self.title.lower()

    @cached_property
    def skills_lower(self) -> frozenset[str]:
        return frozenset(s.lower() for s in self.skills)


@dataclass(eq=False)   # so theo danh tính -> dùng được làm khóa cache
class Snapshot:
    as_of: date
    published_at: datetime
    active_slot: str
    row_counts: dict[str, int]
    jobs: list[Job]                                     # chỉ tin đang tuyển
    overview: dict = field(default_factory=dict)        # các mart, giữ nguyên cách tính của tầng Gold
    skills: list[dict] = field(default_factory=list)
    cities: list[dict] = field(default_factory=list)
    levels: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    daily: list[dict] = field(default_factory=list)
    quality: list[dict] = field(default_factory=list)

    @cached_property
    def vocabulary(self) -> Vocabulary:
        return Vocabulary.build(
            # Bỏ kỹ năng chỉ có 1 tin: phần lớn là cách viết lạ hoặc sai (giống bot)
            skills=[s["skill_name"] for s in self.skills if s["active_jobs"] >= 2],
            titles=[f"{j.title} | {j.job_function or '' if j.source == 'itviec' else ''}" for j in self.jobs],
            functions=[j.job_function for j in self.jobs if j.job_function],
            cities=[c["city"] for c in self.cities],
        )

    @cached_property
    def unique_jobs(self) -> list[Job]:
        """Một tin đăng trên nhiều trang chỉ giữ một bản, ưu tiên bản có lương."""
        best: dict[str, Job] = {}
        for job in sorted(self.jobs, key=lambda j: (j.salary_mid is None, -(j.salary_mid or 0), j.job_key)):
            best.setdefault(job.canonical_job_key, job)
        return list(best.values())

    @cached_property
    def skill_share(self) -> dict[str, float]:
        """{kỹ năng: tỷ lệ tin nhắc tới}, tính trên các tin có ghi kỹ năng."""
        jobs = [j for j in self.unique_jobs if j.skills]
        counts = Counter(s for j in jobs for s in j.skills)
        return {skill: n / len(jobs) for skill, n in counts.items()}


STATE_SQL = "SELECT as_of_date, published_at, active_slot, row_counts FROM serving_meta.state"

JOBS_SQL = """
    WITH skills AS (
        SELECT b.job_key, array_agg(s.skill_name ORDER BY s.total_postings DESC, s.skill_name) AS names
        FROM analytics.bridge_job_skill b JOIN analytics.dim_skill s USING (skill_key) GROUP BY b.job_key
    ), cities AS (
        SELECT b.job_key, array_agg(DISTINCT l.city ORDER BY l.city) AS names
        FROM analytics.bridge_job_location b JOIN analytics.dim_location l USING (location_key) GROUP BY b.job_key
    )
    SELECT f.job_key, f.canonical_job_key, f.source, f.title, c.company_name, f.job_function, f.job_level,
           f.posted_date_key, f.salary_min_vnd, f.salary_max_vnd, f.salary_mid_vnd, f.job_url,
           skills.names AS skills, cities.names AS cities
    FROM analytics.fact_job_posting f
    LEFT JOIN analytics.dim_company c USING (company_key)
    LEFT JOIN skills USING (job_key)
    LEFT JOIN cities USING (job_key)
    WHERE f.is_active
"""

SOURCES_SQL = """
    SELECT m.*, f.latest_key
    FROM analytics.mart_source_overview m
    JOIN (SELECT source, max(last_seen_date_key) AS latest_key FROM analytics.fact_job_posting GROUP BY source) f
      USING (source)
    ORDER BY m.active_jobs DESC
"""


def connect() -> psycopg.Connection:
    return psycopg.connect(
        host=os.environ.get("SERVING_DB_HOST", "localhost"),
        port=int(os.environ.get("SERVING_DB_PORT", "5432")),
        dbname="serving",
        user=os.environ.get("SERVING_DB_USER", "serving"),
        password=os.environ["SERVING_DB_PASSWORD"],
        connect_timeout=5,
        options="-c default_transaction_read_only=on -c statement_timeout=20000",
        row_factory=dict_row,
    )


def _job(row: dict) -> Job:
    return Job(
        job_key=row["job_key"], canonical_job_key=row["canonical_job_key"], source=row["source"], title=row["title"],
        company=row["company_name"], job_function=row["job_function"], level=row["job_level"],
        posted=from_key(row["posted_date_key"]), salary_min=row["salary_min_vnd"], salary_max=row["salary_max_vnd"],
        salary_mid=row["salary_mid_vnd"], url=row["job_url"],
        skills=tuple(row["skills"] or ()), cities=tuple(row["cities"] or ()),
    )


def _read(conn: psycopg.Connection) -> Snapshot:
    def rows(sql: str) -> list[dict]:
        return conn.execute(sql).fetchall()

    state = rows(STATE_SQL)[0]
    # Bản publish cũ (trước khi có trang web) chưa có bảng này
    has_quality = rows("SELECT to_regclass('analytics.quality_checks') IS NOT NULL AS ok")[0]["ok"]
    return Snapshot(
        as_of=state["as_of_date"],
        published_at=state["published_at"],
        active_slot=state["active_slot"],
        row_counts=state["row_counts"],
        jobs=[_job(r) for r in rows(JOBS_SQL)],
        overview=rows("SELECT * FROM analytics.mart_overview")[0],
        skills=rows("SELECT * FROM analytics.mart_skill_demand ORDER BY demand_rank"),
        cities=rows("SELECT * FROM analytics.mart_location_demand ORDER BY demand_rank"),
        levels=rows("SELECT * FROM analytics.mart_salary_by_level ORDER BY level_order"),
        sources=rows(SOURCES_SQL),
        daily=rows("SELECT * FROM analytics.mart_daily_postings ORDER BY posting_date"),
        quality=rows("SELECT * FROM analytics.quality_checks ORDER BY as_of_date, check_name") if has_quality else [],
    )


def published_at(conn: psycopg.Connection) -> datetime | None:
    row = conn.execute("SELECT published_at FROM serving_meta.state").fetchone()
    conn.commit()
    return row["published_at"] if row else None


def load() -> Snapshot:
    """Đọc mọi bảng trong một transaction; nếu pipeline publish đúng lúc đang đọc thì đọc lại từ đầu."""
    with connect() as conn:
        conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
        for _ in range(MAX_LOAD_ATTEMPTS):
            snapshot = _read(conn)
            conn.commit()
            if published_at(conn) == snapshot.published_at:
                return snapshot
    raise RuntimeError("Dữ liệu serving thay đổi liên tục trong lúc đọc")


class SnapshotStore:
    """Giữ bản chụp mới nhất, nạp lại khi pipeline publish. Postgres tạm mất kết nối thì dùng tiếp bản đang có."""

    def __init__(self, loader=load, current_version=None, clock=time.monotonic):
        self._load, self._clock = loader, clock
        self._current_version = current_version or self._ask_version
        self._lock = threading.Lock()
        self._snapshot: Snapshot | None = None
        self._checked_at = float("-inf")

    @staticmethod
    def _ask_version() -> datetime | None:
        with connect() as conn:
            return published_at(conn)

    def get(self) -> Snapshot:
        with self._lock:
            if self._snapshot and self._clock() - self._checked_at < RECHECK_SECONDS:
                return self._snapshot
            try:
                if self._snapshot is None or self._current_version() != self._snapshot.published_at:
                    fresh = self._load()
                    _ = fresh.vocabulary     # dựng sẵn, để người xem đầu tiên không phải chờ
                    self._snapshot = fresh
                    log.info("Đã nạp %d tin, dữ liệu ngày %s", len(fresh.jobs), fresh.as_of)
            except Exception:
                if self._snapshot is None:
                    raise
                log.exception("Không đọc được Postgres, dùng tiếp bản dữ liệu đang có")
            self._checked_at = self._clock()
            return self._snapshot
