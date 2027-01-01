"""Mỗi lượt chạy phải kết thúc bằng đúng một tin nhắn, và chỉ nói "tắt được" khi thật sự không còn việc nào."""

import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "dags"))
import run_report as report  # noqa: E402

VN = report.VIETNAM
DAY = date(2027, 1, 1)
START = datetime(2027, 1, 1, 9, 39, tzinfo=VN)
SERVING = {"day": "2027-01-01", "published_at": "2027-01-01T02:42:28+00:00", "sources": {"itviec": [410, 12]}}


@pytest.fixture
def world(monkeypatch):
    state = SimpleNamespace(sent=[], active=[], serving=SERVING)
    monkeypatch.setattr(report, "send", lambda title, text, color=report.RED: state.sent.append((title, text, color)))
    monkeypatch.setattr(report, "query", lambda database, sql: state.active if database == "airflow" else state.serving)
    monkeypatch.setattr(report, "data_day", lambda: DAY)
    return state


def context(day=DAY, **extra):
    run = SimpleNamespace(dag_id="vietjob_daily", run_after=datetime(day.year, day.month, day.day, 7, tzinfo=VN), start_date=START)
    return {"dag_run": run, "params": {"process_date": None}, **extra}


def test_success_says_which_day_and_that_it_is_safe_to_stop(world):
    report.daily_finished(context())
    [(title, text, color)] = world.sent
    assert title == "✅ Đã lấy xong dữ liệu ngày 01/01/2027" and color == report.GREEN
    assert "ITviec: 410 tin đang tuyển, 12 tin mới" in text and "Tắt VietJob được rồi" in text


def test_not_safe_while_backup_is_running(world):
    world.active = ["vietjob_maintenance"]
    report.daily_finished(context())
    assert "Chưa nên tắt" in world.sent[0][1] and "sao lưu" in world.sent[0][1] and "được rồi" not in world.sent[0][1]


def test_resumed_run_from_yesterday_is_not_the_end(world):
    report.daily_finished(context(DAY - timedelta(days=1)))
    assert "31/12/2026" in world.sent[0][0] and "Chưa nên tắt" in world.sent[0][1]


def test_reprocessing_an_old_day_by_hand_can_be_stopped(world):
    report.daily_finished(context(params={"process_date": "2026-12-20"}))
    assert "20/12/2026" in world.sent[0][0] and "Tắt VietJob được rồi" in world.sent[0][1]


def test_unknown_state_never_claims_it_is_safe(world):
    world.active = world.serving = None
    report.daily_finished(context())
    assert len(world.sent) == 1 and "Tắt VietJob được rồi" not in world.sent[0][1]


def test_failure_tells_whether_data_was_still_published(world):
    report.daily_failed(context(reason="task_failure"))
    assert "đã lên" in world.sent[0][0]
    world.serving = {**SERVING, "published_at": "2026-12-29T12:45:19+00:00"}
    report.daily_failed(context(reason="task_failure"))
    assert "Chưa lấy được" in world.sent[1][0] and world.sent[1][2] == report.RED


def test_interrupted_run_is_explained_not_reported_as_error(world):
    report.daily_failed(context(DAY - timedelta(days=1), reason="timed_out"))
    [(title, text, color)] = world.sent
    assert "31/12/2026 còn dở" in title and color == report.AMBER


@pytest.mark.parametrize("now, day", [("2027-01-01T07:00", "2027-01-01"), ("2027-01-01T23:59", "2027-01-01"),
                                      ("2027-01-02T00:30", "2027-01-01"), ("2027-01-02T06:59", "2027-01-01")])
def test_data_day_runs_from_seven_to_seven(now, day):
    assert report.data_day(datetime.fromisoformat(now).replace(tzinfo=VN)).isoformat() == day


def test_database_problem_does_not_lose_the_message(monkeypatch):
    def broken(*_, **__):
        raise OSError("docker")
    monkeypatch.setattr(report.subprocess, "run", broken)
    assert report.query("serving", "SELECT 1") is None
