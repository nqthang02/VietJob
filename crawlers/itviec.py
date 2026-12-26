"""ITviec: trang danh sách việc làm IT (HTML, server render).

Chỉ đọc trang danh sách (khoảng 27 trang × 20 tin), không mở trang chi tiết từng tin:
đủ dữ liệu cho phân tích (tiêu đề, công ty, địa điểm, kỹ năng) mà số request nhỏ.
Lương bị ẩn sau đăng nhập -> không thu thập.
robots.txt của ITviec cho phép crawl toàn bộ trừ /subscriptions/new.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from crawlers.base import BaseCrawler, clean_text, utc_now_iso

log = logging.getLogger(__name__)

BASE_URL = "https://itviec.com"
LIST_URL = f"{BASE_URL}/it-jobs"


def total_pages(soup: BeautifulSoup) -> int:
    pages = [int(m.group(1)) for a in soup.select("a[href*='page=']")
             if (m := re.search(r"[?&]page=(\d+)", a.get("href", "")))]
    return max(pages, default=1)


def parse_card(card: Tag) -> dict:
    """Một thẻ .job-card -> bản ghi thô. Giữ nguyên text hiển thị, việc chuẩn hóa để Silver làm."""
    title_link = card.select_one("h3 a")
    company_link = card.select_one("span.ims-2 a")
    info_cells = card.select("div.imt-1.d-flex.align-items-center.text-dark-grey > div.text-rich-grey")
    location = next((d for d in info_cells if d.get("title")), None)
    work_mode = [clean_text(d) for d in info_cells if not d.get("title")]
    category = card.select_one("div.imt-1.d-flex.align-items-center > a[href^='/it-jobs/']")
    url = urljoin(BASE_URL, title_link["href"]).split("?")[0] if title_link else None
    return {
        "job_key": card.get("data-job-key"),
        "slug": card.get("data-search--job-selection-job-slug-value"),
        "url": url,
        "title": clean_text(title_link),
        "company_name": clean_text(company_link),
        "company_slug": (company_link.get("href", "").split("?")[0].rsplit("/", 1)[-1] or None)
        if company_link else None,
        "posted_text": clean_text(card.select_one("span.small-text.text-dark-grey")),
        "salary_text": clean_text(card.select_one(".salary")),
        "work_mode": next((w for w in work_mode if w), None),
        "location_text": location.get("title") if location else None,
        "category": clean_text(category),
        "skills": [clean_text(a) for a in card.select("a.itag") if clean_text(a)],
        "benefits": [clean_text(li) for li in card.select("ul li") if clean_text(li)],
        "labels": [clean_text(x) for x in card.select(".ilabel") if clean_text(x)],
    }


class ITviecCrawler(BaseCrawler):
    source = "itviec"
    id_field = "job_key"

    def __init__(self, max_pages: int = 60, **kwargs) -> None:
        super().__init__(**kwargs)
        self.max_pages = max_pages

    def fetch(self) -> Iterator[dict]:
        seen: set[str] = set()
        page, last_page = 1, 1
        while page <= min(last_page, self.max_pages):
            soup = self.soup(LIST_URL, params={"page": page})
            last_page = max(last_page, total_pages(soup))
            cards = soup.select(".job-card")
            log.info("page %d/%d: %d jobs", page, last_page, len(cards))
            if not cards:
                break
            crawled_at = utc_now_iso()
            for card in cards:
                record = parse_card(card)
                if record["job_key"] in seen:
                    continue
                seen.add(record["job_key"])
                # Thời gian đăng chỉ có dạng tương đối ("Posted 2 days ago") -> cần mốc crawl để quy đổi
                yield {**record, "page": page, "crawled_at": crawled_at}
            page += 1
