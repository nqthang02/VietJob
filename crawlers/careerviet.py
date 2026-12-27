"""CareerViet: trang danh sách việc làm theo ngành (HTML).

robots.txt cấm /api/* nên KHÔNG dùng API nội bộ của trang; chỉ đọc trang danh sách
/viec-lam/<ngành>-c<id>-trang-<n>-vi.html (50 tin/trang). Không mở trang chi tiết.

Lấy hai lượt:
1. Toàn bộ ngành CNTT - Phần mềm.
2. Tìm theo từ khóa, để không sót tin IT được xếp vào ngành khác (Data Engineer của ngân hàng, bảo hiểm...).
   Tìm kiếm của trang trả về nhiều tin lạc đề ("tester" ra nhân viên kiểm hàng) nên chỉ nhận tin có tiêu đề
   đúng nghề IT. Đây là ngoại lệ duy nhất của nguyên tắc "crawler không lọc": lọc PHẠM VI thu thập, không sửa nội dung.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Iterator
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from crawlers.base import BaseCrawler, clean_text, utc_now_iso

log = logging.getLogger(__name__)

BASE_URL = "https://careerviet.vn"
# Ngành cần lấy (slug trên URL). Thêm ngành: thêm slug vào đây.
CATEGORY_SLUGS = ["cntt-phan-mem-c1"]
PAGE_SIZE = 50
KEYWORDS = ["data-engineer", "data-analyst", "data-scientist", "business-analyst", "software-engineer",
            "developer", "devops", "tester", "it-support", "an-ninh-mang"]
# Kết quả xếp theo độ liên quan, các trang sau hầu như chỉ còn tin lạc đề
KEYWORD_PAGES = 2

IT_TITLE = re.compile(r"""
      \bdata\s+(engineer|engineering|analyst|analytics|analysis|scientist|science|architect|platform|warehouse)
    | (kỹ\s+sư|phân\s+tích|khoa\s+học|quản\s+trị|kiến\s+trúc)\s+dữ\s+liệu | \bbig\s+data\b
    | \b(machine\s+learning|deep\s+learning|ai\s+engineer|ai/ml|llm)\b | kỹ\s+sư\s+ai\b
    | \bbusiness\s+analyst\b | phân\s+tích\s+nghiệp\s+vụ
    | \bsoftware\b | phần\s+mềm
    | \b(back|front)[\s-]?end\b | \bfull[\s-]?stack\b | lập\s+trình\s+viên
    | \b(java|php|python|golang|web|mobile|android|ios|flutter|react|node(\.?js)?|\.?net|odoo|sap|erp|abap)\s+(developer|engineer)\b
    | \bdev(sec)?ops\b | \bsysops\b | \bcloud(ops)?\b | \bsite\s+reliability\b
    | \b(it|software|automation|manual|game)\s+(tester|test\s+engineer)\b | ^tester\b | \btester\s*\(
    | \bcyber\s?security\b | \binformation\s+security\b | an\s+ninh\s+mạng | an\s+toàn\s+thông\s+tin
    | \b(it|network|system|database)\s+(admin(istrator)?|engineer|support|helpdesk|help\s+desk|manager|leader|staff|executive|officer|specialist)\b
    | quản\s+trị\s+(mạng|hệ\s+thống|cơ\s+sở\s+dữ\s+liệu) | nhân\s+viên\s+it\b | chuyên\s+viên\s+it\b
""", re.IGNORECASE | re.VERBOSE)
# Nghề khác dùng chung từ với IT: máy CNC, tự động hóa nhà máy, tài chính, bán hàng
NOT_IT_TITLE = re.compile(r"\b(plc|cnc|cam|scada|mep|hvac)\b|\bfinance\s+business\s+analyst|\b(sales?|kinh\s+doanh|bán\s+hàng)\b"
                          r"|quality\s+system\s+engineer|\bqms\b", re.IGNORECASE)


def is_it_title(title: str | None) -> bool:
    return bool(title and IT_TITLE.search(title) and not NOT_IT_TITLE.search(title))


def keyword_url(keyword: str, page: int) -> str:
    return f"{BASE_URL}/viec-lam/{keyword}-k-vi.html" if page == 1 else f"{BASE_URL}/viec-lam/{keyword}-k-trang-{page}-vi.html"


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

    def __init__(self, categories: list[str] | None = None, keywords: list[str] | None = None,
                 max_pages: int = 40, **kwargs) -> None:
        super().__init__(**kwargs)
        self.categories = CATEGORY_SLUGS if categories is None else categories
        self.keywords = KEYWORDS if keywords is None else keywords
        self.max_pages = max_pages
        self.seen: set[str] = set()

    def fetch(self) -> Iterator[dict]:
        for category in self.categories:
            yield from self._listing(category, lambda page, slug=category: page_url(slug, page), self.max_pages)
        # Sau ngành CNTT: tin đã lấy ở lượt trên không bị lấy lại
        for keyword in self.keywords:
            yield from self._listing(f"{keyword}-k", lambda page, word=keyword: keyword_url(word, page), KEYWORD_PAGES,
                                     accept=is_it_title)

    def _listing(self, name: str, url: Callable[[int], str], max_pages: int,
                 accept: Callable[[str | None], bool] = lambda _: True) -> Iterator[dict]:
        page, last_page = 1, 1
        while page <= min(last_page, max_pages):
            soup = self.soup(url(page))
            if page == 1 and (total := total_jobs(soup)):
                last_page = math.ceil(total / PAGE_SIZE)
            crawled_at = utc_now_iso()
            records = [parse_item(item) for item in soup.select(".job-item")]
            fresh = [r for r in records if r["job_id"] and r["job_id"] not in self.seen]
            accepted = [r for r in fresh if accept(r["title"])]
            for record in accepted:
                if record["job_id"] in self.seen:      # một tin xuất hiện hai lần trên cùng trang
                    continue
                self.seen.add(record["job_id"])
                yield {**record, "category_slug": name, "page": page, "crawled_at": crawled_at}
            log.info("%s page %d/%d: %d jobs, nhận %d", name, page, last_page, len(records), len(accepted))
            # Trang không còn tin mới (hết dữ liệu hoặc trang trả về lặp lại) -> dừng
            if not fresh:
                break
            page += 1
