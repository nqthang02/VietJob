"""Báo việc mới: lưu điều kiện của từng người và những tin đã báo (Postgres `serving`, schema `bot`).

Mỗi lần pipeline publish, tin nào khớp điều kiện mà CHƯA có trong bot.sent_jobs thì là tin mới cần báo.
Không dựa vào ngày đăng hay giờ chạy, nên:
- pipeline chạy lại trong ngày, hoặc bot khởi động lại: không báo trùng;
- máy tắt vài ngày: lần publish kế tiếp báo gộp những tin chưa báo;
- kiểm tra chất lượng thất bại: không có publish mới, nên không báo dựa trên dữ liệu lỗi.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime

import psycopg
from psycopg.rows import class_row

MAX_ALERTS_PER_USER = 5
MAX_MATCHES = 300      # điều kiện khớp nhiều hơn mức này thì mỗi sáng sẽ nhận quá nhiều tin

SCHEMA_SQL = """
    CREATE SCHEMA IF NOT EXISTS bot;
    CREATE TABLE IF NOT EXISTS bot.job_alerts (
        id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id            BIGINT NOT NULL,
        channel_id         BIGINT NOT NULL,
        title              TEXT,
        skills             TEXT[] NOT NULL DEFAULT '{}',
        cities             TEXT[] NOT NULL DEFAULT '{}',
        level              TEXT,
        checked_version    TIMESTAMPTZ,           -- bản publish gần nhất đã so
        created_at         TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE TABLE IF NOT EXISTS bot.sent_jobs (
        alert_id           BIGINT NOT NULL REFERENCES bot.job_alerts (id) ON DELETE CASCADE,
        canonical_job_key  TEXT NOT NULL,
        PRIMARY KEY (alert_id, canonical_job_key)
    );
"""
COLUMNS = "id, user_id, channel_id, title, skills, cities, level, checked_version"


@dataclass
class JobAlert:
    user_id: int
    channel_id: int
    title: str | None = None
    skills: list[str] = field(default_factory=list)
    cities: list[str] = field(default_factory=list)
    level: str | None = None
    checked_version: datetime | None = None
    id: int = 0

    @property
    def label(self) -> str:
        return " • ".join(filter(None, [self.title, ", ".join(self.skills), self.level, ", ".join(self.cities)]))


class TooManyAlerts(Exception):
    pass


class AlertStore:
    def __init__(self) -> None:
        self._ready = False

    def _connect(self) -> psycopg.Connection:
        conn = psycopg.connect(
            host=os.environ.get("SERVING_DB_HOST", "localhost"), port=int(os.environ.get("SERVING_DB_PORT", "5432")),
            dbname="serving", user=os.environ.get("SERVING_DB_USER", "serving"),
            password=os.environ["SERVING_DB_PASSWORD"], connect_timeout=5,
        )
        if not self._ready:
            conn.execute(SCHEMA_SQL)
            conn.commit()
            self._ready = True
        return conn

    def published_version(self) -> datetime | None:
        with self._connect() as conn:
            row = conn.execute("SELECT published_at FROM serving_meta.state").fetchone()
            return row[0] if row else None

    def add(self, alert: JobAlert, known_jobs: list[str]) -> int:
        """Lưu điều kiện; các tin đang có coi như đã biết, chỉ báo những tin xuất hiện sau này."""
        with self._connect() as conn:
            # Khóa theo người dùng: hai lệnh gửi cùng lúc không vượt được giới hạn
            conn.execute("SELECT pg_advisory_xact_lock(%s)", [alert.user_id])
            count = conn.execute("SELECT count(*) FROM bot.job_alerts WHERE user_id = %s", [alert.user_id]).fetchone()[0]
            if count >= MAX_ALERTS_PER_USER:
                raise TooManyAlerts
            alert.id = conn.execute(
                "INSERT INTO bot.job_alerts (user_id, channel_id, title, skills, cities, level, checked_version) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                [alert.user_id, alert.channel_id, alert.title, alert.skills, alert.cities, alert.level,
                 alert.checked_version]).fetchone()[0]
            self._remember(conn, alert.id, known_jobs)
        return alert.id

    def of_user(self, user_id: int) -> list[JobAlert]:
        return self._select("WHERE user_id = %s", [user_id])

    def waiting(self, version: datetime) -> list[JobAlert]:
        return self._select("WHERE checked_version IS DISTINCT FROM %s", [version])

    def _select(self, where: str, params: list) -> list[JobAlert]:
        with self._connect() as conn, conn.cursor(row_factory=class_row(JobAlert)) as cur:
            return cur.execute(f"SELECT {COLUMNS} FROM bot.job_alerts {where} ORDER BY id", params).fetchall()

    def remove(self, alert_id: int, user_id: int) -> bool:
        with self._connect() as conn:
            return conn.execute("DELETE FROM bot.job_alerts WHERE id = %s AND user_id = %s",
                                [alert_id, user_id]).rowcount > 0

    def unsent(self, alert: JobAlert, jobs: list[dict]) -> list[dict]:
        with self._connect() as conn:
            sent = {row[0] for row in conn.execute(
                "SELECT canonical_job_key FROM bot.sent_jobs WHERE alert_id = %s", [alert.id])}
        return [job for job in jobs if job["canonical_job_key"] not in sent]

    def mark_checked(self, alert: JobAlert, version: datetime, sent_jobs: list[str]) -> None:
        with self._connect() as conn:
            # Người dùng có thể vừa xóa điều kiện này trong lúc bot đang gửi
            if conn.execute("UPDATE bot.job_alerts SET checked_version = %s WHERE id = %s", [version, alert.id]).rowcount:
                self._remember(conn, alert.id, sent_jobs)

    @staticmethod
    def _remember(conn: psycopg.Connection, alert_id: int, jobs: list[str]) -> None:
        conn.execute("INSERT INTO bot.sent_jobs SELECT %s, unnest(%s::text[]) ON CONFLICT DO NOTHING", [alert_id, jobs])
