"""CareerLink: trang danh sách ngành CNTT - Phần mềm (HTML, 50 tin/trang, mới cập nhật xếp trước).

Tên class CSS có mã băm đổi theo mỗi lần trang build lại ("JobIndex-module__HZLWJW__salary"),
nên chỉ bám vào phần đuôi của tên class và các thuộc tính data-*.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from crawlers.base import BaseCrawler, clean_text, utc_now_iso
from crawlers.it_titles import is_it_title

log = logging.getLogger(__name__)

BASE_URL = "https://www.careerlink.vn"
LISTING_URL = f"{BASE_URL}/viec-lam/cntt-phan-mem/19"


def chip(row: Tag, icon: str) -> str | None:
    """Nhãn nhỏ dưới tiêu đề, nhận ra bằng biểu tượng đi kèm: timer = kinh nghiệm, layers = cấp bậc."""
    mark = row.select_one(f'li [data-icon="{icon}"]')
    return clean_text(mark.find_parent("li")) if mark else None


def parse_row(link: Tag) -> dict:
    """Link tiêu đề của một tin -> bản ghi thô (giữ nguyên text hiển thị)."""
    row = link.find_parent(class_=re.compile(r"__details$")) or link
    company = row.select_one('a[class$="__company"]')
    updated = row.select_one("time[datetime]")
    return {
        "job_id": link.get("data-split-view-job"),
        "url": urljoin(BASE_URL, link["href"]),
        # Thuộc tính title không lẫn nhãn "Mới", "Tuyển gấp" như phần chữ hiển thị
        "title": " ".join((link.get("title") or "").split()) or clean_text(link),
        "company_name": clean_text(company),
        "company_url": urljoin(BASE_URL, company["href"]) if company else None,
        "salary_text": clean_text(row.select_one('li[class*="__salary"]')),
        # Chỉ lấy tỉnh/thành (có link riêng), bỏ tên phường đứng trước
        "locations": [clean_text(a) for a in row.select('li[class$="__locationChip"] a') if clean_text(a)],
        "experience_text": chip(row, "timer"),
        "level_text": chip(row, "layers"),
        "updated_at": (updated.get("datetime") or None) if updated else None,
    }


class CareerLinkCrawler(BaseCrawler):
    source = "careerlink"
    id_field = "job_id"

    def __init__(self, max_pages: int = 30, **kwargs) -> None:
        super().__init__(**kwargs)
        self.max_pages = max_pages

    def fetch(self) -> Iterator[dict]:
        seen: set[str] = set()
        for page in range(1, self.max_pages + 1):
            soup: BeautifulSoup = self.soup(LISTING_URL, params={"page": page} if page > 1 else None)
            crawled_at = utc_now_iso()
            records = [parse_row(link) for link in soup.select("a[data-split-view-job]")]
            fresh = list({r["job_id"]: r for r in records if r["job_id"] not in seen}.values())
            seen.update(r["job_id"] for r in fresh)
            accepted = [r for r in fresh if is_it_title(r["title"])]
            for record in accepted:
                yield {**record, "page": page, "crawled_at": crawled_at}
            log.info("trang %d: %d tin, nhận %d", page, len(records), len(accepted))
            # Quá trang cuối: trang rỗng hoặc lặp lại tin cũ
            if not fresh:
                break
