"""SparkSession dùng Iceberg thật với catalog và kho dữ liệu TẠM trong container test."""

import json
from datetime import date

import pytest
from pyspark.sql import SparkSession

from spark_jobs.silver.job_postings import normalize
from spark_jobs.silver.parsers import PARSERS

DAY = date(2026, 12, 26)


@pytest.fixture(scope="session")
def spark(tmp_path_factory):
    warehouse = f"file:{tmp_path_factory.mktemp('warehouse')}"
    session = (
        SparkSession.builder.master("local[2]").appName("vietjob-tests")
        .config("spark.sql.catalog.lakehouse.type", "hadoop")
        .config("spark.sql.catalog.lakehouse.warehouse", warehouse)
        .config("spark.sql.catalog.lakehouse.io-impl", "org.apache.iceberg.hadoop.HadoopFileIO")
        .config("spark.sql.shuffle.partitions", "1")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    # Chốt an toàn: không bao giờ chạy test trên catalog thật
    assert session.conf.get("spark.sql.catalog.lakehouse.type") == "hadoop"
    assert session.conf.get("spark.sql.catalog.lakehouse.warehouse") == warehouse
    yield session
    session.stop()


@pytest.fixture
def to_silver(spark):
    """Bản ghi thô (dict) -> qua parser + chuẩn hóa thật -> DataFrame đúng cấu trúc Silver."""
    def _run(source: str, records: list[dict], day: date = DAY):
        bronze = spark.createDataFrame(
            [(source, json.dumps(r, ensure_ascii=False), day) for r in records],
            "source string, raw_json string, crawl_date date",
        )
        return normalize(PARSERS[source](bronze), source)
    return _run


@pytest.fixture
def by_id(to_silver):
    def _run(source, records, day=DAY):
        return {r["source_job_id"]: r.asDict() for r in to_silver(source, records, day).collect()}
    return _run


def vietnamworks(job_id: int, **changes) -> dict:
    return {
        "jobId": job_id, "jobTitle": "Data Engineer", "jobUrl": f"https://www.vietnamworks.com/{job_id}-jv",
        "companyId": 1, "companyName": "Công ty TNHH ACME Việt Nam", "companySize": "100-499",
        "jobLevel": "Experienced (non-manager)", "yearsOfExperience": 3,
        "isSalaryVisible": True, "salaryMin": 0, "salaryMax": 0, "salaryCurrency": "VND", "salaryPeriodId": 1,
        "skills": [{"skillName": "SQL"}], "workingLocations": [{"cityNameVI": "Hà Nội"}],
        "jobFunction": {"children": [{"name": "Data Engineer/Data Analyst/AI"}]},
        "jobDescription": "<p>Mô tả</p>", "jobRequirement": "<p>Yêu cầu</p>",
        "approvedOn": "2026-12-20T09:00:00+07:00", "expiredOn": "2027-01-20T23:59:59+07:00",
        "lastUpdatedOn": "2026-12-20T09:00:00+07:00", **changes,
    }


def itviec(job_key: str, **changes) -> dict:
    return {
        "job_key": job_key, "url": f"https://itviec.com/it-jobs/{job_key}", "title": "Data Engineer",
        "company_name": "ACME Vietnam", "company_slug": "acme", "posted_text": "Posted 2 days ago",
        "location_text": "Ha Noi", "category": "Data Engineer", "skills": ["Python"],
        "crawled_at": "2026-12-26T01:00:00+00:00", **changes,
    }


def careerviet(job_id: str, **changes) -> dict:
    return {
        "job_id": job_id, "url": f"https://careerviet.vn/{job_id}.html", "title": "Data Engineer",
        "company_name": "CÔNG TY TNHH ACME VIỆT NAM", "company_url": "https://careerviet.vn/vi/nha-tuyen-dung/acme.35A4E9A9.html",
        "salary_text": "Cạnh tranh", "locations": ["Hà Nội"],
        "time_items": ["Hạn nộp : 15-01-2027", "Cập nhật : 20-12-2026"], "tags": ["CNTT - Phần mềm"],
        "crawled_at": "2026-12-26T01:00:00+00:00", **changes,
    }


def careerlink(job_id: str, **changes) -> dict:
    return {
        "job_id": job_id, "url": f"https://www.careerlink.vn/tim-viec-lam/x/{job_id}", "title": "Data Engineer",
        "company_name": "ACME", "company_url": "https://www.careerlink.vn/viec-lam-cua/acme/44297", "salary_text": "Cạnh tranh",
        "locations": ["Hà Nội"], "experience_text": "2 - 5 năm kinh nghiệm", "level_text": "Nhân viên",
        "updated_at": "2026-12-25T17:49:09.000Z", "crawled_at": "2026-12-26T01:00:00+00:00", **changes,
    }
