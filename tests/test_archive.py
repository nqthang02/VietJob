"""Kho crawl: mã hóa, tải bù ngày thiếu, từ chối lô hỏng."""

from datetime import date
from types import SimpleNamespace

import pytest
import requests
from cryptography.fernet import Fernet

from crawlers import archive, pipeline
from tests.test_pipeline import FakeStorage
from tests.test_validation import VALID_JOB

KEY = Fernet.generate_key().decode()


def jobs(n):
    return [{**VALID_JOB, "jobId": i + 1} for i in range(n)]


@pytest.fixture
def cloud(monkeypatch):
    """Kho giả: cloud.files[(nguồn, ngày)] = nội dung; và MinIO giả ở cloud.storage."""
    state = SimpleNamespace(files={}, storage=FakeStorage(), downloads=[], offline=set())
    state.storage.install(monkeypatch)
    monkeypatch.setenv(archive.KEY_ENV, KEY)
    monkeypatch.setenv(archive.REPO_ENV, "owner/repo")
    state.add = lambda source, day, n: state.files.__setitem__((source, day), archive.pack(source, day, jobs(n), KEY))

    def get(url, **_):
        if "/releases/tags/crawl-" in url:
            month = url.rsplit("crawl-", 1)[1]
            names = [archive.file_name(s, d) for s, d in state.files if d.startswith(month)]
            assets = [{"name": n, "browser_download_url": f"https://dl/{n}"} for n in [*names, "README.txt"]]
            found = SimpleNamespace(status_code=200, json=lambda: {"assets": assets}, raise_for_status=lambda: None)
            return found if names else SimpleNamespace(status_code=404)
        match = archive.FILE_NAME.match(url.rsplit("/", 1)[1])
        batch = match["source"], match["day"]
        state.downloads.append(batch)
        if batch in state.offline:
            raise requests.ConnectionError("mất mạng")
        return SimpleNamespace(content=state.files[batch], raise_for_status=lambda: None)
    monkeypatch.setattr(requests, "get", get)
    return state


def test_archive_file_is_encrypted_and_tamper_proof():
    blob = archive.pack("vietnamworks", "2026-12-20", jobs(1), KEY)
    assert b"Data Engineer" not in blob
    assert archive.unpack(blob, KEY, "vietnamworks", "2026-12-20") == jobs(1)
    with pytest.raises(archive.ArchiveError, match="sai CRAWL_ARCHIVE_KEY"):
        archive.unpack(blob, Fernet.generate_key().decode(), "vietnamworks", "2026-12-20")
    with pytest.raises(archive.ArchiveError, match="sai CRAWL_ARCHIVE_KEY"):
        archive.unpack(blob[:-10] + b"AAAAAAAAAA", KEY, "vietnamworks", "2026-12-20")
    with pytest.raises(archive.ArchiveError, match="nội dung lại là"):      # đổi tên file sang ngày khác
        archive.unpack(blob, KEY, "vietnamworks", "2026-12-21")


def test_sync_fetches_only_missing_earlier_days(cloud):
    for day in ("2026-11-30", "2026-12-24", "2026-12-25", "2026-12-26", "2026-12-27"):
        cloud.add("vietnamworks", day, 10)
    pipeline.store_batch("vietnamworks", "2026-12-24", jobs(10), {"origin": "crawl"})
    assert archive.sync("2026-12-26") == ["vietnamworks=2026-11-30", "vietnamworks=2026-12-25"]   # qua cả tháng trước
    assert cloud.downloads == [("vietnamworks", "2026-11-30"), ("vietnamworks", "2026-12-25")]


def test_batch_stays_pending_until_loaded(cloud):
    cloud.add("vietnamworks", "2026-12-25", 10)
    first = archive.sync("2026-12-26")
    assert archive.sync("2026-12-26") == first and len(cloud.downloads) == 1    # nạp lỗi -> lần sau vẫn trả về, không tải lại
    archive.mark_loaded(first)
    assert archive.sync("2026-12-26") == []


def test_incomplete_batch_is_rejected_once_and_does_not_block_good_days(cloud):
    cloud.add("vietnamworks", "2026-12-20", 100)
    cloud.add("vietnamworks", "2026-12-21", 3)
    cloud.add("vietnamworks", "2026-12-22", 90)
    reasons = []
    expected = ["vietnamworks=2026-12-20", "vietnamworks=2026-12-22"]
    assert archive.sync("2026-12-26", reasons.append) == expected
    assert archive.sync("2026-12-26", reasons.append) == expected
    assert len(reasons) == 1 and "2026-12-21" in reasons[0] and "chỉ có 3 tin" in reasons[0]


def test_network_problem_is_an_error_to_retry(cloud):
    cloud.add("vietnamworks", "2026-12-24", 10)
    cloud.add("vietnamworks", "2026-12-25", 10)
    cloud.offline.add(("vietnamworks", "2026-12-24"))
    with pytest.raises(archive.ArchiveError, match="mất mạng"):
        archive.sync("2026-12-26")
    cloud.offline.clear()
    assert archive.sync("2026-12-26") == ["vietnamworks=2026-12-24", "vietnamworks=2026-12-25"]


@pytest.mark.parametrize("name", [archive.KEY_ENV, archive.REPO_ENV])
def test_not_configured_means_disabled(cloud, monkeypatch, name):
    cloud.add("vietnamworks", "2026-12-25", 10)
    monkeypatch.setenv(name, "")
    assert archive.sync("2026-12-26") == [] and not cloud.downloads


def test_look_back_is_limited(cloud):
    cloud.add("vietnamworks", "2026-01-15", 10)
    assert archive.sync("2026-12-26") == []


def test_one_failing_source_does_not_lose_the_others(tmp_path, monkeypatch):
    class Good:
        def fetch(self):
            return iter(jobs(5))

    class Broken:
        def fetch(self):
            raise requests.ConnectionError("bị chặn")
    monkeypatch.setitem(archive.CRAWLERS, "vietnamworks", Good)
    monkeypatch.setitem(archive.CRAWLERS, "itviec", Broken)
    problems = archive.crawl_to_files(tmp_path, "2026-12-26", KEY, ["itviec", "vietnamworks"])
    assert len(problems) == 1 and problems[0].startswith("itviec")
    files = list(tmp_path.iterdir())
    assert [f.name for f in files] == ["vietnamworks_2026-12-26.json.gz.enc"]
    assert archive.unpack(files[0].read_bytes(), KEY, "vietnamworks", "2026-12-26") == jobs(5)


def test_sources_that_refuse_github_are_left_out():
    assert archive.default_sources() == ["vietnamworks", "careerviet", "careerlink"]


def test_release_months_follow_calendar():
    assert archive.release_tag("2027-01-01") == "crawl-2027-01"
    assert date(2026, 12, 1).isoformat()[:7] == archive.release_tag("2026-12-31")[6:]


@pytest.mark.parametrize("on_github, expected", [("true", "::error title=Crawl lỗi::itviec: 403"), ("", "LỖI itviec: 403")])
def test_reason_is_shown_on_github_summary(tmp_path, monkeypatch, capsys, on_github, expected):
    monkeypatch.setenv(archive.KEY_ENV, KEY)
    monkeypatch.setenv("GITHUB_ACTIONS", on_github)
    monkeypatch.setattr("sys.argv", ["archive", "crawl", "--out", str(tmp_path)])
    monkeypatch.setattr(archive, "crawl_to_files", lambda *_: ["itviec: 403"])
    assert archive.main() == 1
    assert expected in capsys.readouterr().out.splitlines()
