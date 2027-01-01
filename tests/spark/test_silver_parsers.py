"""Từng nguồn: bản ghi thô -> cột chung đã chuẩn hóa."""

from datetime import date, datetime

from spark_jobs.silver.parsers import COMMON_COLUMNS, PARSERS
from tests.spark.conftest import careerlink, careerviet, itviec, vietnamworks


def test_every_parser_returns_the_same_columns_and_types(spark):
    empty = spark.createDataFrame([], "source string, raw_json string, crawl_date date")
    schemas = {name: {f.name: f.dataType.simpleString() for f in parse(empty).schema} for name, parse in PARSERS.items()}
    reference = schemas["vietnamworks"]
    assert set(COMMON_COLUMNS) <= set(reference)
    for name, schema in schemas.items():
        assert schema == reference, name


def test_vietnamworks_edge_values(by_id):
    rows = by_id("vietnamworks", [
        vietnamworks(1, yearsOfExperience=-1, companyName=" ", workingLocations=None, skills=None),
        vietnamworks(2, yearsOfExperience=0, jobLevel="Fresher/Entry level", jobTitle="  Tester  "),
    ])
    assert rows["1"]["years_experience"] is None          # -1 = không yêu cầu
    assert rows["1"]["company_name"] is None              # tin ẩn danh
    assert rows["1"]["cities"] == [] and rows["1"]["skills"] == []
    assert rows["2"]["years_experience"] == 0             # 0 năm khác với không yêu cầu
    assert rows["2"]["job_level"] == "Fresher" and rows["2"]["title"] == "Tester"


def test_skills_are_merged_across_spelling_and_language(by_id):
    names = ["sql", "SQL", " Sql ", "Phân Tích Dữ Liệu", "Data Analysis", "PYTHON", "Kỹ năng lạ", ""]
    row = by_id("vietnamworks", [vietnamworks(1, skills=[{"skillName": n} for n in names])])["1"]
    assert row["skills"] == ["SQL", "Data Analysis", "Python", "Kỹ năng lạ"]


def test_html_is_removed_from_descriptions(by_id):
    html = "<p>Lương&nbsp;t&#39;t &amp; thưởng</p><ul><li>Python</li><li>SQL</li></ul><script></script>"
    row = by_id("vietnamworks", [vietnamworks(1, jobDescription=html, jobRequirement="<p> </p>")])["1"]
    assert row["description"] == "Lương t't & thưởng\nPython\nSQL"
    assert row["requirements"] is None


def test_itviec_relative_time_and_locations(by_id):
    texts = {"a": "Posted 3 hours ago", "b": "Posted 2 days ago", "c": "Posted 1 minute ago",
             "d": "Posted 30+ days ago", "e": "Hot job"}
    rows = by_id("itviec", [itviec(k, posted_text=t, location_text="Ho Chi Minh - Ha Noi") for k, t in texts.items()])
    # Giờ phiên Spark là giờ Việt Nam: crawl lúc 01:00 UTC = 08:00
    assert {k: r["posted_at"] for k, r in rows.items()} == {
        "a": datetime(2026, 12, 26, 5, 0), "b": datetime(2026, 12, 24, 8, 0), "c": datetime(2026, 12, 26, 7, 59),
        "d": datetime(2026, 11, 26, 8, 0), "e": None,
    }
    assert rows["a"]["cities"] == ["Hồ Chí Minh", "Hà Nội"]
    assert not rows["a"]["is_salary_visible"] and rows["a"]["expires_at"] is None


def test_careerviet_dates_and_level(by_id):
    rows = by_id("careerviet", [
        careerviet("AAAAA1"),
        careerviet("AAAAA2", time_items=["Cơ hội ứng tuyển chỉ còn : Hôm nay"], tags=["Mới tốt nghiệp / Thực tập"]),
    ])
    assert rows["AAAAA1"]["posted_at"].date() == date(2026, 12, 20)
    assert rows["AAAAA1"]["expires_at"].date() == date(2027, 1, 15)
    assert rows["AAAAA1"]["company_source_id"] == "35A4E9A9" and rows["AAAAA1"]["job_level"] is None
    assert rows["AAAAA2"]["expires_at"].date() == date(2026, 12, 26)
    assert rows["AAAAA2"]["job_level"] == "Fresher"


def test_duplicate_in_one_batch_keeps_latest_version(by_id):
    rows = by_id("vietnamworks", [
        vietnamworks(1, jobTitle="cũ", lastUpdatedOn="2026-12-01T00:00:00+07:00"),
        vietnamworks(1, jobTitle="mới", lastUpdatedOn="2026-12-25T00:00:00+07:00"),
    ])
    assert len(rows) == 1 and rows["1"]["title"] == "mới"


def test_careerlink_fields(by_id):
    rows = by_id("careerlink", [
        careerlink("1"), careerlink("2", level_text="Trưởng nhóm / Giám sát", experience_text=None, locations=["Nhật Bản"]),
    ])
    assert rows["1"]["years_experience"] == 2 and rows["1"]["job_level"] == "Experienced"
    assert rows["1"]["company_source_id"] == "44297" and rows["1"]["posted_at"] is not None and rows["1"]["expires_at"] is None
    assert rows["2"]["years_experience"] is None and rows["2"]["job_level"] == "Manager" and rows["2"]["cities"] == ["Nước ngoài"]
