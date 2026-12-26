"""CareerViet: trang danh sách việc làm theo ngành (HTML).

robots.txt cấm /api/* nên KHÔNG dùng API nội bộ của trang; chỉ đọc trang danh sách
/viec-lam/<ngành>-c<id>-trang-<n>-vi.html (50 tin/trang). Không mở trang chi tiết.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from crawlers.base import BaseCrawler, clean_text, utc_now_iso

log = logging.getLogger(__name__)

BASE_URL = "https://careerviet.vn"
# Ngành cần lấy (slug trên URL). Thêm ngành: thêm slug vào đây.
CATEGORY_SLUGS = ["cntt-phan-mem-c1"]
PAGE_SIZE = 50


def page_url(category_slug: str, page: int) -> str:
    if page == 1:
        return f"{BASE_URL}/viec-lam/{category_slug}-vi.html"
    return f"{BASE_URL}/viec-lam/{category_slug}-trang-{page}-vi.html"


def total_jobs(soup: BeautifulSoup) -> int | None:
    """Tiêu đề trang có dạng 'Tuyển dụng 451 việc làm CNTT - Phần mềm ...'."""
    title = soup.title.get_text() if soup.title else ""
    match = re.search(r"(\d[\d.,]*)\s+việc làm", title)
    return int(re.sub(r"[.,]", "", match.group(1))) if match else None


def parse_item(item: Tag) -> dict:
    """Một thẻ .job-item -> bản ghi thô (giữ nguyên text hiển thị)."""
    title_link = item.select_one(".title a.job_link")
    company_link = item.select_one("a.company-name")
    return {
        "job_id": title_link.get("data-id") if title_link else None,
        "url": urljoin(BASE_URL, title_link["href"]) if title_link else None,
        "title": clean_text(title_link),
        "company_name": clean_text(company_link),
        "company_url": urljoin(BASE_URL, company_link["href"]) if company_link else None,
        "salary_text": clean_text(item.select_one(".salary")),
        "locations": [clean_text(li) for li in item.select(".location li") if clean_text(li)],
        # Ví dụ: ["Hạn nộp: 15-12-2026", "Cập nhật: 02-12-2026"] — Silver tách ra ngày
        "time_items": [clean_text(li) for li in item.select(".time li") if clean_text(li)],
        "tags": [li.get("title") or clean_text(li) for li in item.select("ul.welfare li")],
    }


class CareerVietCrawler(BaseCrawler):
    source = "careerviet"
    id_field = "job_id"

    def __init__(self, categories: list[str] | None = None, max_pages: int = 40, **kwargs) -> None:
        super().__init__(**kwargs)
        self.categories = categories or CATEGORY_SLUGS
        self.max_pages = max_pages

    def fetch(self) -> Iterator[dict]:
        seen: set[str] = set()
        for category in self.categories:
            page, last_page = 1, 1
            while page <= min(last_page, self.max_pages):
                soup = self.soup(page_url(category, page))
                if page == 1 and (total := total_jobs(soup)):
                    last_page = math.ceil(total / PAGE_SIZE)
                items = soup.select(".job-item")
                crawled_at = utc_now_iso()
                new = 0
                for item in items:
                    record = parse_item(item)
                    if not record["job_id"] or record["job_id"] in seen:
                        continue
                    seen.add(record["job_id"])
                    new += 1
                    yield {**record, "category_slug": category, "page": page, "crawled_at": crawled_at}
                log.info("%s page %d/%d: %d jobs (%d mới)", category, page, last_page, len(items), new)
                # Trang không còn tin mới (hết dữ liệu hoặc trang trả về lặp lại) -> dừng
                if new == 0:
                    break
                page += 1
