import logging
from types import SimpleNamespace

import pytest
import requests

from dags import alerts

URL = "https://discord.com/api/webhooks/1/secret-token"
TI = SimpleNamespace(task_id="itviec.crawl", dag_id="vietjob_daily", run_id="r1", try_number=3, log_url="http://localhost/log")


@pytest.fixture
def posts(monkeypatch):
    sent = []
    monkeypatch.setenv(alerts.WEBHOOK_ENV, URL)
    monkeypatch.setattr(requests, "post", lambda url, **kw: sent.append(kw["json"]) or SimpleNamespace(ok=True))
    return sent


def test_task_failure_message(posts):
    alerts.task_failed({"ti": TI, "exception": ValueError("35% bản ghi sai schema " + "x" * 5000)})
    embed = posts[0]["embeds"][0]
    assert "itviec.crawl" in embed["title"] and "35% bản ghi sai schema" in embed["description"]
    assert embed["url"] == TI.log_url and len(embed["description"]) <= 2000
    assert posts[0]["allowed_mentions"] == {"parse": []}


def test_run_alert_only_for_timeout(posts):
    run = SimpleNamespace(dag_id="vietjob_daily", run_id="r1")
    alerts.run_failed({"dag_run": run, "reason": "task_failure"})
    assert not posts
    alerts.run_failed({"dag_run": run, "reason": "timed_out"})
    assert len(posts) == 1


def test_no_webhook_is_silent(monkeypatch):
    monkeypatch.delenv(alerts.WEBHOOK_ENV, raising=False)
    monkeypatch.setattr(requests, "post", lambda *_, **__: pytest.fail("không được gọi mạng"))
    assert alerts.send("t", "d") is False


def test_network_error_never_raises_or_leaks_url(monkeypatch, caplog):
    def boom(*_, **__):
        raise requests.ConnectionError(f"failed: {URL}")
    monkeypatch.setenv(alerts.WEBHOOK_ENV, URL)
    monkeypatch.setattr(requests, "post", boom)
    with caplog.at_level(logging.DEBUG):
        assert alerts.send("t", "d") is False
    assert "secret-token" not in caplog.text


def test_spark_output_summary_keeps_only_the_reason():
    lines = ["26/12/26 10:00:00 WARN SparkContext: ồn ào", "[quality] 20/21 kiểm tra đạt", "Traceback (most recent call last):",
             '  File "x.py", line 1', "\tat org.apache.spark.X", "\n", "[quality] ❌ fact: job_key không trùng: 3 dòng"]
    assert alerts.summarize_output(lines) == "[quality] 20/21 kiểm tra đạt\n[quality] ❌ fact: job_key không trùng: 3 dòng"
