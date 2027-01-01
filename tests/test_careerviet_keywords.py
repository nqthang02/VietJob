"""CareerViet: lấy thêm tin IT nằm ở ngành khác, không kéo theo tin lạc đề."""

import pytest
from bs4 import BeautifulSoup

from crawlers.careerviet import CareerVietCrawler, keyword_url
from crawlers.it_titles import is_it_title


@pytest.mark.parametrize("title", [
    "Data Engineer, Expert", "Data Engineer - SBSI - 3I159", "Chuyên viên cao cấp Phân tích dữ liệu", "Kỹ sư AI",
    "IT - Middle/Senior Business Analyst (Open Banking)", "Junior CloudOps / SysOps Engineer Linux", "Senior Backend Developer",
    "Nhân viên IT", "Chuyên viên An toàn thông tin", "Lập trình viên PHP", ".NET Developer", "Tester (Manual)", "IT Helpdesk",
    "Kỹ Sư Cầu Nối (BrSE) (Tiếng Nhật)", "Nhân Viên Công Nghệ Thông Tin", "TRƯỞNG PHÒNG CNTT", "Thực Tập Sinh IT Vận Hành", "Chuyên Viên UX/UI",
])
def test_it_jobs_are_kept(title):
    assert is_it_title(title)


@pytest.mark.parametrize("title", [
    "Kỹ sư lập trình PLC", "Nhân Viên Lập Trình Máy Phay CNC", "Quality Control Staff (Automotive Engineer)", "Nhân viên QA/QC",
    "Finance Business Analyst Manager", "Product Developer (Nội thất)", "Learning And Development Staff", "Mechanical Engineer Fresher",
    "Quality System Engineer (QMS)", "Nhân viên kinh doanh phần mềm", "SALES ADMIN SUPERVISOR", "Business Development Manager", "", None,
    "Chuyên Viên Tư Vấn Phần Mềm Mảng Dịch Vụ Ăn Uống", "Chuyên Viên Sales IT – Kinh Doanh Phần Mềm", "HỌA VIÊN CƠ KHÍ", "Giáo Viên Công Nghệ",
])
def test_other_jobs_are_left_out(title):
    assert not is_it_title(title)


def page(total, *jobs):
    items = "".join(f'<div class="job-item"><div class="title"><a class="job_link" data-id="{i}" href="/{i}.html">{t}</a></div></div>'
                    for i, t in jobs)
    return BeautifulSoup(f"<title>Tuyển dụng {total} việc làm X</title>{items}", "lxml")


def test_keywords_add_only_new_it_jobs(monkeypatch):
    pages = {
        "it-c1-vi.html": page(2, ("AAAAA1", "Data Engineer"), ("AAAAA2", "Trưởng phòng")),      # ngành CNTT: nhận hết
        "data-engineer-k-vi.html": page(120, ("AAAAA1", "Data Engineer"), ("BBBBB1", "Data Engineer, Expert"), ("BBBBB2", "Thợ hàn")),
        "data-engineer-k-trang-2-vi.html": page(120, ("BBBBB3", "Kỹ sư dữ liệu"), ("BBBBB3", "Kỹ sư dữ liệu")),
    }
    asked = []

    def soup(self, url, **_):
        asked.append(url.rsplit("/", 1)[1])
        return pages[asked[-1]]
    monkeypatch.setattr(CareerVietCrawler, "soup", soup)
    found = list(CareerVietCrawler(categories=["it-c1"], keywords=["data-engineer"]).fetch())
    assert [(r["job_id"], r["category_slug"]) for r in found] == [
        ("AAAAA1", "it-c1"), ("AAAAA2", "it-c1"), ("BBBBB1", "data-engineer-k"), ("BBBBB3", "data-engineer-k")]
    assert asked == list(pages)      # tổng 120 tin = 3 trang nhưng chỉ đọc 2


def test_keyword_url():
    assert keyword_url("tester", 1).endswith("/viec-lam/tester-k-vi.html")
    assert keyword_url("tester", 2).endswith("/viec-lam/tester-k-trang-2-vi.html")
