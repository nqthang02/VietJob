"""Số liệu cho trang Tổng quan, Phân tích và Hệ thống. Hàm thuần: nhận bản chụp, trả về dict."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache

from bot.roles import ROLE_GROUPS, role_group
from bot.text import SOURCE_LABELS, STALE_AFTER_DAYS, from_key
from web.jobs import find_jobs
from web.snapshot import Job, Snapshot

MIN_SALARY_SAMPLES = 3      # giống tầng Gold (spark_jobs/gold/build_marts.py)
RECENT_DAYS = 7
CHART_DAYS = 14
LEVELS = ["Intern", "Fresher", "Experienced", "Manager", "Director"]


def percentile(values: list[float], share: float) -> float:
    """Giống percentile_approx của Spark: lấy một giá trị có thật trong dữ liệu, không nội suy."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def salary_stats(jobs: list[Job]) -> dict:
    values = [j.salary_mid for j in jobs if j.salary_mid is not None]
    enough = len(values) >= MIN_SALARY_SAMPLES
    return {
        "samples": len(values),
        "jobs": len(jobs),
        "p25": percentile(values, 0.25) if enough else None,
        "median": percentile(values, 0.5) if enough else None,
        "p75": percentile(values, 0.75) if enough else None,
    }


def count_items(jobs: list[Job], field: str, limit: int, skip: frozenset[str] = frozenset()) -> list[dict]:
    counts = Counter(value for job in jobs for value in getattr(job, field) if value.lower() not in skip)
    return [{"name": name, "jobs": n} for name, n in sorted(counts.items(), key=lambda x: (-x[1], x[0]))[:limit]]


@lru_cache(maxsize=2)
def role_members(snapshot: Snapshot) -> dict[str, frozenset[str]]:
    """{tên vị trí: các việc thuộc vị trí đó}, vị trí nhiều việc nhất trước. Một việc có thể thuộc nhiều vị trí."""
    found = {group[0]: frozenset(f.job.canonical_job_key for f in find_jobs(snapshot.jobs, title=group[0]))
             for group in ROLE_GROUPS}
    return dict(sorted(((name, jobs) for name, jobs in found.items() if jobs), key=lambda x: (-len(x[1]), x[0])))


def salary_dots(snapshot: Snapshot) -> list[dict]:
    """Mỗi việc có ghi lương là một chấm. Không kèm tiêu đề hay công ty: chỉ cần mức lương và vị trí."""
    members = list(role_members(snapshot).values())
    dots = [{"salary": job.salary_mid, "roles": [i for i, jobs in enumerate(members) if job.canonical_job_key in jobs]}
            for job in snapshot.unique_jobs if job.salary_mid is not None]
    return sorted(dots, key=lambda d: d["salary"])


def source_status(snapshot: Snapshot, now: date) -> list[dict]:
    result = []
    for row in snapshot.sources:
        latest = from_key(row["latest_key"])
        age = (now - latest).days
        result.append({
            "id": row["source"], "name": SOURCE_LABELS.get(row["source"], row["source"]),
            "jobs": row["active_jobs"], "with_salary": row["jobs_with_salary"], "with_skills": row["jobs_with_skills"],
            "also_elsewhere": row["also_on_other_sources"], "median_salary": row["median_salary_vnd"],
            "latest": latest, "days_old": age, "stale": age >= STALE_AFTER_DAYS,
        })
    return result


def daily_postings(snapshot: Snapshot) -> list[dict]:
    counts: dict[date, dict[str, int]] = defaultdict(dict)
    for row in snapshot.daily:
        counts[row["posting_date"]][row["source"]] = row["jobs_posted"]
    days = [snapshot.as_of - timedelta(days=n) for n in reversed(range(CHART_DAYS))]
    return [{"date": day, "counts": counts.get(day, {})} for day in days]


@lru_cache(maxsize=2)
def overview(snapshot: Snapshot, now: date) -> dict:
    mart = snapshot.overview
    since = snapshot.as_of - timedelta(days=RECENT_DAYS - 1)
    return {
        "as_of": snapshot.as_of,
        "jobs": mart["unique_active_jobs"],
        "companies": mart["companies_hiring"],
        "median_salary": mart["median_salary_vnd"],
        "with_salary": mart["jobs_with_salary"],
        "postings": mart["active_jobs"],
        "recent": sum(1 for j in snapshot.unique_jobs if j.posted and j.posted >= since),
        "roles": [{"name": name, "names": role_group(name), "jobs": len(jobs)}
                  for name, jobs in role_members(snapshot).items()],
        "salary": salary_stats(snapshot.unique_jobs),
        "dots": salary_dots(snapshot),
        "skills": [{"name": s["skill_name"], "jobs": s["active_jobs"], "median_salary": s["median_salary_vnd"],
                    "samples": s["jobs_with_salary"]} for s in snapshot.skills[:12]],
        "cities": [{"name": c["city"], "jobs": c["active_jobs"], "entry_level": c["entry_level_jobs"]}
                   for c in snapshot.cities[:8]],
        "levels": [{"name": v["job_level"], "jobs": v["active_jobs"], "samples": v["jobs_with_salary"],
                    "p25": v["p25_salary_vnd"], "median": v["median_salary_vnd"], "p75": v["p75_salary_vnd"]}
                   for v in snapshot.levels],
        "daily": daily_postings(snapshot),
        "sources": source_status(snapshot, now),
    }


def role(snapshot: Snapshot, title: str) -> dict:
    jobs = [f.job for f in find_jobs(snapshot.jobs, title=title)]
    with_skills = [j for j in jobs if j.skills]
    # ITviec gắn cả tên vị trí làm kỹ năng: "Data Engineer cần kỹ năng Data Engineer" không nói lên điều gì
    names = role_group(title) or [title]
    skills = count_items(with_skills, "skills", 15, skip=frozenset(n.lower() for n in names))
    for skill in skills:
        skill["share"] = skill["jobs"] / len(with_skills)
        skill["market_share"] = snapshot.skill_share.get(skill["name"], 0.0)
    companies = Counter(j.company for j in jobs if j.company)
    levels = [{"name": level, **salary_stats([j for j in jobs if j.level == level])} for level in LEVELS]
    return {
        "title": title,
        "names": names,
        "as_of": snapshot.as_of,
        "jobs": len(jobs),
        "market_jobs": len(snapshot.unique_jobs),
        "salary": salary_stats(jobs),
        "market_salary": salary_stats(snapshot.unique_jobs),
        "levels": [v for v in levels if v["jobs"]],
        "jobs_with_skills": len(with_skills),
        "skills": skills,
        "distinctive": distinctive_skill(skills),
        "cities": count_items(jobs, "cities", 8),
        "companies": [{"name": name, "jobs": n}
                      for name, n in sorted(companies.items(), key=lambda x: (-x[1], x[0]))[:10]],
        "sources": [{"name": SOURCE_LABELS.get(s, s), "jobs": n}
                    for s, n in Counter(j.source for j in jobs).most_common()],
    }


def distinctive_skill(skills: list[dict]) -> dict | None:
    """Kỹ năng nổi bật nhất của vị trí so với mặt bằng chung; phải đủ phổ biến để con số có ý nghĩa."""
    common = [s for s in skills if s["jobs"] >= 5 and s["share"] >= 0.2 and s["market_share"]]
    best = max(common, key=lambda s: s["share"] / s["market_share"], default=None)
    return best if best and best["share"] / best["market_share"] >= 1.5 else None


def system(snapshot: Snapshot, now: date) -> dict:
    by_day: dict[date, list[dict]] = defaultdict(list)
    for row in snapshot.quality:
        by_day[row["as_of_date"]].append(row)
    latest = max(by_day, default=None)
    checks = [{"name": r["check_name"], "severity": r["severity"], "passed": r["passed"], "bad_rows": r["bad_rows"],
               "total_rows": r["total_rows"], "max_ratio": r["max_ratio"]} for r in by_day.get(latest, [])]
    return {
        "as_of": snapshot.as_of,
        "published_at": snapshot.published_at,
        "active_slot": snapshot.active_slot,
        "row_counts": snapshot.row_counts,
        "sources": source_status(snapshot, now),
        "quality_date": latest,
        "checks": sorted(checks, key=lambda c: (c["passed"], c["severity"], c["name"])),
        "history": [{"date": day, "total": len(rows), "passed": sum(r["passed"] for r in rows),
                     "errors": sum(not r["passed"] and r["severity"] == "ERROR" for r in rows)}
                    for day, rows in sorted(by_day.items())],
    }
