"""Crawl -> kiểm tra -> landing, với MinIO giả trong bộ nhớ."""

import json

import pytest

from crawlers import pipeline
from tests.test_validation import VALID_JOB

DAY = "2026-12-26"
DATA_KEY = f"vietnamworks/dt={DAY}/part-0000.jsonl"


class FakeStorage(dict):
    def install(self, monkeypatch):
        monkeypatch.setattr(pipeline, "put_jsonl", lambda b, k, r: self.__setitem__((b, k), r))
        monkeypatch.setattr(pipeline, "put_json", lambda b, k, o: self.__setitem__((b, k), json.loads(json.dumps(o))))
        monkeypatch.setattr(pipeline, "get_json", lambda b, k: self[b, k])
        monkeypatch.setattr(pipeline, "list_keys", lambda b, p: [k for bb, k in self if bb == b and k.startswith(p)])
        monkeypatch.setattr(pipeline, "delete_prefix", lambda b, p: [self.pop(x) for x in list(self) if x[0] == b and x[1].startswith(p)])


@pytest.fixture
def crawl(monkeypatch):
    storage = FakeStorage()
    storage.install(monkeypatch)

    def _run(good, bad=0, day=DAY, **options):
        records = [{**VALID_JOB, "jobId": i + 1} for i in range(good)] + [{"jobId": "hỏng"}] * bad

        class Crawler:
            requests_made = 1

            def fetch(self):
                return iter(records)
        monkeypatch.setitem(pipeline.CRAWLERS, "vietnamworks", Crawler)
        return pipeline.run("vietnamworks", day, **options)
    _run.storage = storage
    return _run


def landing(crawl, day=DAY):
    return len(crawl.storage.get(("landing", f"vietnamworks/dt={day}/part-0000.jsonl"), []))


def test_good_batch_with_a_few_bad_records(crawl):
    stats = crawl(9, bad=1)
    assert (stats["valid"], stats["invalid"]) == (9, 1)
    assert landing(crawl) == 9 and len(crawl.storage["quarantine", DATA_KEY]) == 1


def test_rerun_replaces_same_day(crawl):
    crawl(10, bad=1)
    crawl(8)
    assert landing(crawl) == 8 and ("quarantine", DATA_KEY) not in crawl.storage


@pytest.mark.parametrize("good, bad, reason", [(0, 0, "không lấy được"), (5, 5, "sai schema")])
def test_failed_rerun_keeps_good_data_of_the_day(crawl, good, bad, reason):
    crawl(10)
    with pytest.raises(pipeline.DataQualityError, match=reason):
        crawl(good, bad)
    assert landing(crawl) == 10
    assert crawl.storage["landing", f"vietnamworks/dt={DAY}/_manifest.json"]["valid"] == 10


def test_sharp_drop_is_blocked_unless_allowed(crawl):
    crawl(100, day="2026-12-24")
    with pytest.raises(pipeline.DataQualityError, match="chỉ có 49 tin, lần crawl 2026-12-24 có 100"):
        crawl(49)
    assert landing(crawl) == 0
    crawl(50)
    assert landing(crawl) == 50
    crawl(5, allow_volume_drop=True)
    assert landing(crawl) == 5


def test_volume_is_compared_with_the_latest_earlier_day_only(crawl):
    crawl(100, day="2026-12-01")
    crawl(60, day="2026-12-20")
    crawl(500, day="2026-12-30", allow_volume_drop=True)   # ngày sau không ảnh hưởng khi chạy lại ngày cũ
    assert pipeline.previous_volume("vietnamworks", DAY) == ("2026-12-20", 60)
    crawl(40)
    assert pipeline.previous_volume("vietnamworks", "2026-12-01") is None
