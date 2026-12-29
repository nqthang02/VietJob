"""API chỉ đọc và trang web tĩnh.

Chạy trên máy: uvicorn web.app:app --port 8090 (cần SERVING_DB_PASSWORD)
"""

from __future__ import annotations

import logging
import time
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles

from bot.search import Match, suggest, suggest_in_list
from bot.text import SOURCE_LABELS, page_count, split_list, today
from web import insights
from web.jobs import Found, find_jobs
from web.snapshot import Snapshot, SnapshotStore

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
log = logging.getLogger("vietjob.web")

PAGE_SIZE = 20
MAX_SKILLS = 5
SUGGESTIONS = 8
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
                               "img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}

# Tắt trang /docs: nó tải JavaScript từ mạng ngoài, trái với CSP ở trên
app = FastAPI(title="VietJob", docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)
store = SnapshotStore()
STARTED = int(time.time())


class NotModified(Exception):
    def __init__(self, etag: str) -> None:
        self.etag = etag


@app.exception_handler(NotModified)
def not_modified(_: Request, exc: NotModified) -> Response:
    return Response(status_code=304, headers={"ETag": exc.etag})


def snapshot(request: Request, response: Response) -> Snapshot:
    try:
        data = store.get()
    except Exception as error:
        log.exception("Chưa đọc được dữ liệu serving")
        raise HTTPException(503, "Chưa đọc được dữ liệu. Kiểm tra Postgres và lần publish gần nhất.") from error
    # Câu trả lời chỉ đổi khi có bản publish mới, sang ngày mới, hoặc web được cập nhật
    etag = f'W/"{data.published_at.timestamp():.0f}-{today():%Y%m%d}-{STARTED}"'
    if request.headers.get("if-none-match") == etag:
        raise NotModified(etag)
    response.headers["ETag"] = etag
    return data


Data = Annotated[Snapshot, Depends(snapshot)]
Text = Annotated[str, Query(max_length=100)]


@app.middleware("http")
async def add_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    # Trình duyệt luôn hỏi lại máy chủ; nội dung không đổi thì chỉ nhận 304, không tải lại
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/healthz")
def health() -> dict:
    """Chỉ cho biết web còn sống; Postgres tạm mất không phải lý do để khởi động lại web."""
    return {"status": "ok"}


@app.get("/api/overview")
def get_overview(data: Data) -> dict:
    return insights.overview(data, today())


@app.get("/api/role")
def get_role(data: Data, title: Annotated[str, Query(min_length=1, max_length=100)]) -> dict:
    match = data.vocabulary.understand_title(title)
    if not match.value:
        return {"title": title, "jobs": 0, "suggestions": match.suggestions}
    return {**insights.role(data, match.value), "typed": title if match.corrected else None}


@app.get("/api/system")
def get_system(data: Data) -> dict:
    return insights.system(data, today())


@app.get("/api/options")
def get_options(data: Data) -> dict:
    """Giá trị cho các ô chọn ở trang Tìm việc."""
    return {
        "cities": [{"name": c["city"], "jobs": c["active_jobs"]} for c in data.cities],
        "levels": insights.LEVELS,
        "sources": [{"id": s["source"], "name": SOURCE_LABELS.get(s["source"], s["source"])} for s in data.sources],
    }


@app.get("/api/suggest")
def get_suggestions(data: Data, field: Literal["title", "skill"], q: Text = "") -> list[str]:
    vocab = data.vocabulary
    found = suggest(q, vocab.roles) if field == "title" else suggest_in_list(q, vocab.skills)
    return found[:SUGGESTIONS]


@app.get("/api/jobs")
def get_jobs(
    data: Data,
    title: Text = "",
    skill: Text = "",
    city: Text = "",
    level: Text = "",
    source: Text = "",
    days: Annotated[int, Query(ge=0, le=365)] = 0,
    salary: bool = False,
    page: Annotated[int, Query(ge=1, le=1000)] = 1,
) -> dict:
    vocab = data.vocabulary
    notes: list[dict] = []

    def understood(typed: str, match: Match) -> str | None:
        if match.corrected or not match.value:
            notes.append({"typed": typed, "used": match.value, "suggestions": match.suggestions})
        return match.value

    wanted_title = understood(title, vocab.understand_title(title)) if title.strip() else None
    typed_skills = split_list(skill, MAX_SKILLS)
    skills = [s for s in (understood(t, vocab.understand_skill(t)) for t in typed_skills) if s]
    cities = []
    if city.strip():
        cities, match = vocab.understand_city(city)
        understood(city, match)

    # Không hiểu một điều kiện thì không âm thầm bỏ qua nó: trả về rỗng kèm gợi ý
    unknown = ((title.strip() and not wanted_title) or (typed_skills and not skills and not wanted_title)
               or (city.strip() and not cities))
    found = [] if unknown else find_jobs(
        data.jobs, title=wanted_title, skills=skills, cities=cities, level=level or None, source=source or None,
        posted_since=today() - timedelta(days=days - 1) if days else None, with_salary=salary)
    pages = page_count(len(found), PAGE_SIZE)
    page = min(page, pages)
    return {
        "total": len(found),
        "page": page,
        "pages": pages,
        "notes": notes,
        "title": wanted_title,
        "skills": skills,
        "jobs": [job_card(f) for f in found[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]],
    }


def job_card(found: Found) -> dict:
    job = found.job
    return {
        "title": job.title, "company": job.company, "url": job.url, "level": job.level, "posted": job.posted,
        "source": SOURCE_LABELS.get(job.source, job.source), "cities": job.cities, "skills": job.skills[:8],
        "matched_skills": found.matched_skills, "salary_min": job.salary_min, "salary_max": job.salary_max,
    }


app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="static")
