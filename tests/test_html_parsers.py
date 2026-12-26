"""Test trích xuất HTML bằng mẫu tối giản mô phỏng cấu trúc thật của từng trang.

Khi trang nguồn đổi giao diện, cập nhật mẫu ở đây cho khớp rồi sửa selector.
"""

from bs4 import BeautifulSoup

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
