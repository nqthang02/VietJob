"""Test trích xuất HTML bằng mẫu tối giản mô phỏng cấu trúc thật của từng trang.

Khi trang nguồn đổi giao diện, cập nhật mẫu ở đây cho khớp rồi sửa selector.
"""

from bs4 import BeautifulSoup

from crawlers.careerlink import CareerLinkCrawler, parse_row
from crawlers.careerviet import page_url, parse_item, total_jobs
from crawlers.itviec import parse_card, total_pages
from crawlers.validation import validate_records

ITVIEC_PAGE = """
<html><body>
<div class="job-card" data-job-key="11111111-2222-3333-4444-555555555555"
     data-search--job-selection-job-slug-value="data-engineer-acme-0001">
  <div class="ilabel">SUPER HOT</div>
  <span class="small-text text-dark-grey">Posted
     2 days ago</span>
  <h3><a href="https://itviec.com/it-jobs/data-engineer-acme-0001?lab_feature=preview_jd_page">
     Data Engineer (Python, Spark)</a></h3>
  <span class="ims-2 small-text"><a href="/companies/acme-vietnam?lab_feature=x">Acme Vietnam</a></span>
  <div class="d-flex align-items-center salary"><a class="sign-in-view-salary">Sign in to view salary</a></div>
  <div class="imt-1 d-flex align-items-center"><a href="/it-jobs/data-engineer">Data Engineer</a></div>
  <div class="imt-1 d-flex align-items-center text-dark-grey igap-2 small-text">
    <div class="flex-shrink-0 ipb-1"></div>
    <div class="text-rich-grey flex-shrink-0">Hybrid</div>
    <div class="text-rich-grey text-truncate" title="Ho Chi Minh - Ha Noi">Ho Chi Minh - Ha Noi</div>
  </div>
  <div class="imt-4"><a class="itag">Python</a><a class="itag">Spark</a><a class="itag">SQL</a></div>
  <ul><li>13th month salary</li></ul>
</div>
<nav><a href="/it-jobs?page=2">2</a><a href="/it-jobs?page=27">27</a></nav>
</body></html>
"""

CAREERVIET_PAGE = """
<html><head><title>Tuyển dụng 451 việc làm CNTT - Phần mềm MỚI 12/2026 - CareerViet.vn</title></head><body>
<div class="job-item" id="job-item-35C8F3E3">
  <div class="title"><h2>
    <a class="job_link" data-id="35C8F3E3" href="/vi/tim-viec-lam/data-engineer.35C8F3E3.html">Data Engineer</a>
  </h2></div>
  <div class="caption">
    <h3><a class="company-name" href="/vi/nha-tuyen-dung/acme.35A4E9A9.html">CÔNG TY TNHH ACME VIỆT NAM</a></h3>
    <div class="salary"><p><em class="fa fa-usd"></em>Lương: 20 - 50 Triệu VND</p></div>
    <div class="location"><ul><li>Hà Nội</li><li>Hồ Chí Minh</li></ul></div>
    <div class="time"><ul>
      <li><span>Hạn nộp<!-- -->:</span><time>15-12-2026</time></li>
      <li><span>Cập nhật<!-- -->:</span><time>02-12-2026</time></li>
    </ul></div>
    <ul class="welfare"><li title="CNTT - Phần mềm">CNTT - Phần mềm</li>
      <li title="Mới tốt nghiệp / Thực tập">Mới tốt nghiệp / Thực tập</li></ul>
  </div>
</div>
</body></html>
"""


def with_crawl_meta(record: dict) -> dict:
    return {**record, "page": 1, "crawled_at": "2026-12-02T01:00:00+00:00"}


def test_itviec_card():
    soup = BeautifulSoup(ITVIEC_PAGE, "lxml")
    assert total_pages(soup) == 27
    record = parse_card(soup.select_one(".job-card"))
    assert record["job_key"] == "11111111-2222-3333-4444-555555555555"
    assert record["url"] == "https://itviec.com/it-jobs/data-engineer-acme-0001"  # bỏ query tracking
    assert record["title"] == "Data Engineer (Python, Spark)"
    assert record["company_name"] == "Acme Vietnam"
    assert record["company_slug"] == "acme-vietnam"
    assert record["posted_text"] == "Posted 2 days ago"  # gộp khoảng trắng / xuống dòng
    assert record["work_mode"] == "Hybrid"
    assert record["location_text"] == "Ho Chi Minh - Ha Noi"
    assert record["category"] == "Data Engineer"
    assert record["skills"] == ["Python", "Spark", "SQL"]
    assert record["labels"] == ["SUPER HOT"]


def test_careerviet_item():
    soup = BeautifulSoup(CAREERVIET_PAGE, "lxml")
    assert total_jobs(soup) == 451
    record = parse_item(soup.select_one(".job-item"))
    assert record["job_id"] == "35C8F3E3"
    assert record["url"] == "https://careerviet.vn/vi/tim-viec-lam/data-engineer.35C8F3E3.html"
    assert record["company_name"] == "CÔNG TY TNHH ACME VIỆT NAM"
    assert record["salary_text"] == "Lương: 20 - 50 Triệu VND"
    assert record["locations"] == ["Hà Nội", "Hồ Chí Minh"]
    assert record["time_items"] == ["Hạn nộp : 15-12-2026", "Cập nhật : 02-12-2026"]
    assert "Mới tốt nghiệp / Thực tập" in record["tags"]


def test_careerviet_page_url():
    assert page_url("cntt-phan-mem-c1", 1) == "https://careerviet.vn/viec-lam/cntt-phan-mem-c1-vi.html"
    assert page_url("cntt-phan-mem-c1", 3) == "https://careerviet.vn/viec-lam/cntt-phan-mem-c1-trang-3-vi.html"


def test_parsed_records_match_schema():
    itviec = with_crawl_meta(parse_card(BeautifulSoup(ITVIEC_PAGE, "lxml").select_one(".job-card")))
    careerviet = with_crawl_meta(parse_item(BeautifulSoup(CAREERVIET_PAGE, "lxml").select_one(".job-item")))
    assert not validate_records("itviec", [itviec]).invalid
    assert not validate_records("careerviet", [careerviet]).invalid


def test_layout_change_goes_to_quarantine():
    """Trang đổi giao diện -> selector không khớp -> thiếu title -> phải bị quarantine."""
    broken = BeautifulSoup('<div class="job-card" data-job-key="11111111-2222-3333-4444-555555555555"></div>',
                           "lxml")
    record = with_crawl_meta(parse_card(broken.select_one(".job-card")))
    result = validate_records("itviec", [record])
    assert len(result.invalid) == 1
    assert any(e.startswith("title") or e.startswith("url") for e in result.invalid[0]["errors"])


def careerlink_row(job_id, title, salary='<li class="JobIndex-module__X1__salary">10 - 30 triệu</li>'):
    return f"""
<div class="JobIndex-module__X1__row"><div class="JobIndex-module__X1__details">
  <a class="JobIndex-module__X1__jobLink" data-split-view-job="{job_id}" href="/tim-viec-lam/viec/{job_id}" title="{title}">
    <h2><span class="JobIndex-module__X1__tag">Mới</span><span>{title}</span></h2></a>
  <a class="JobIndex-module__X1__company" href="/viec-lam-cua/acme/44297">Công Ty ACME</a>
  <ul class="JobIndex-module__X1__chips">{salary}
    <li class="JobIndex-module__X1__locationChip"><i data-icon="pin"></i><span>Tân Mỹ, </span><a href="/hcm">Hồ Chí Minh</a></li>
    <li><i data-icon="timer"></i>2 - 5 năm kinh nghiệm</li><li><i data-icon="briefcase"></i>Toàn thời gian</li>
    <li><i data-icon="layers"></i>Kỹ thuật viên / Kỹ sư</li></ul>
  <time datetime="2026-12-31T17:49:09.000Z">9 giờ trước</time>
</div></div>"""


def test_careerlink_row():
    link = BeautifulSoup(careerlink_row("3717769", "Data Engineer"), "lxml").select_one("a[data-split-view-job]")
    record = parse_row(link)
    assert record == {
        "job_id": "3717769", "url": "https://www.careerlink.vn/tim-viec-lam/viec/3717769", "title": "Data Engineer",
        "company_name": "Công Ty ACME", "company_url": "https://www.careerlink.vn/viec-lam-cua/acme/44297",
        "salary_text": "10 - 30 triệu", "locations": ["Hồ Chí Minh"], "experience_text": "2 - 5 năm kinh nghiệm",
        "level_text": "Kỹ thuật viên / Kỹ sư", "updated_at": "2026-12-31T17:49:09.000Z",
    }
    assert len(validate_records("careerlink", [with_crawl_meta(record)]).valid) == 1
    # Mức "Thương lượng" nằm trong class khác
    hidden = careerlink_row("1", "Tester", '<li class="JobIndex-module__X1__salaryNegotiable">Thương lượng</li>')
    assert parse_row(BeautifulSoup(hidden, "lxml").select_one("a"))["salary_text"] == "Thương lượng"


def test_careerlink_keeps_it_jobs_and_stops_at_the_end(monkeypatch):
    pages = {1: careerlink_row("1", "Data Engineer") + careerlink_row("2", "Nhân Viên Kinh Doanh Phần Mềm"),
             2: careerlink_row("1", "Data Engineer") + careerlink_row("3", "Tester"), 3: "<p>Không có tin</p>"}
    asked = []

    def soup(self, url, params=None):
        asked.append((params or {}).get("page", 1))
        return BeautifulSoup(pages[asked[-1]], "lxml")

    monkeypatch.setattr(CareerLinkCrawler, "soup", soup)
    assert [r["job_id"] for r in CareerLinkCrawler(delay_seconds=0).fetch()] == ["1", "3"] and asked == [1, 2, 3]
