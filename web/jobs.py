"""Tìm việc trên bản chụp dữ liệu. Cùng quy tắc với bot (bot/queries.py: find_jobs), chỉ khác nơi chạy."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache

from bot.roles import LEVEL_TITLE_PATTERNS, python_role_pattern
from web.snapshot import Job


@dataclass(frozen=True)
class Found:
    job: Job
    matched_skills: tuple[str, ...] = ()


@lru_cache(maxsize=512)
def _role_regex(text: str) -> re.Pattern:
    return re.compile(python_role_pattern(text))


LEVEL_REGEX = {level: re.compile(pattern) for level, pattern in LEVEL_TITLE_PATTERNS.items()}


def has_title(job: Job, title: str) -> bool:
    """Khớp tiêu đề, hoặc nhóm nghề của ITviec (các nguồn khác chia nhóm quá rộng)."""
    regex = _role_regex(title)
    return bool(regex.search(job.title_lower)
                or (job.source == "itviec" and job.job_function and regex.search(job.job_function.lower())))


def has_level(job: Job, level: str) -> bool:
    regex = LEVEL_REGEX.get(level)
    return job.level == level or bool(regex and regex.search(job.title_lower))


def matched_skills(job: Job, skills: list[str]) -> tuple[str, ...]:
    return tuple(s for s in skills if s.lower() in job.skills_lower or _role_regex(s).search(job.title_lower))


def find_jobs(jobs: list[Job], title: str | None = None, skills: list[str] | None = None,
              cities: list[str] | None = None, level: str | None = None, posted_since: date | None = None,
              source: str | None = None, with_salary: bool = False) -> list[Found]:
    """Có title thì kỹ năng chỉ dùng để xếp hạng (nhiều tin không ghi kỹ năng); không có thì cần khớp ít nhất một."""
    skills, wanted_cities = skills or [], set(cities or [])
    best: dict[str, Found] = {}
    for job in jobs:
        if ((source and job.source != source)
                or (with_salary and job.salary_mid is None)
                or (wanted_cities and wanted_cities.isdisjoint(job.cities))
                or (posted_since and (job.posted is None or job.posted < posted_since))
                or (level and not has_level(job, level))
                or (title and not has_title(job, title))):
            continue
        found = Found(job, matched_skills(job, skills))
        if skills and not title and not found.matched_skills:
            continue
        # Tin trùng giữa các nguồn: giữ bản khớp nhiều kỹ năng hơn, rồi tới bản có lương
        kept = best.get(job.canonical_job_key)
        if kept is None or _copy_rank(found) < _copy_rank(kept):
            best[job.canonical_job_key] = found
    return sorted(best.values(), key=_result_rank)


def _copy_rank(found: Found) -> tuple:
    mid = found.job.salary_mid
    return -len(found.matched_skills), mid is None, -(mid or 0), found.job.job_key


def _result_rank(found: Found) -> tuple:
    job = found.job
    return (-len(found.matched_skills), -(job.posted or date.min).toordinal(),
            job.salary_max is None, -(job.salary_max or 0), job.job_key)
