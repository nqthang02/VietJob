"""Báo việc mới: chạy nguyên lệnh và vòng gửi tin với kho lưu giả (không cần Postgres, Trino hay token)."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from bot import commands, queries
from bot.alerts import MAX_ALERTS_PER_USER, MAX_MATCHES, JobAlert, TooManyAlerts
from bot.text import today
from tests.test_bot_commands import FakeInteraction
from tests.test_bot_pager import make_jobs
from tests.test_bot_search import VOCAB

V1, V2 = (datetime(2026, 12, day, tzinfo=timezone.utc) for day in (28, 29))


class FakeStore:
    def __init__(self, version=V1):
        self.version, self.alerts, self.sent = version, [], {}

    def published_version(self):
        return self.version

    def add(self, alert, known_jobs):
        if len(self.alerts) >= MAX_ALERTS_PER_USER:
            raise TooManyAlerts
        alert.id = len(self.alerts) + 1
        self.alerts.append(alert)
        self.sent[alert.id] = set(known_jobs)

    def waiting(self, version):
        return [a for a in self.alerts if a.checked_version != version]

    def unsent(self, alert, jobs):
        return [j for j in jobs if j["canonical_job_key"] not in self.sent[alert.id]]

    def mark_checked(self, alert, version, sent_jobs):
        alert.checked_version = version
        self.sent[alert.id] |= set(sent_jobs)


class FakeClient:
    def __init__(self, error=None):
        self.messages, self.error = [], error

    def get_partial_messageable(self, channel_id):
        async def send(text, embed, allowed_mentions):
            if self.error:
                raise self.error
            self.messages.append((channel_id, text, embed, allowed_mentions))
        return SimpleNamespace(send=send)


def jobs(n):
    return [{**job, "canonical_job_key": f"job-{i}"} for i, job in enumerate(make_jobs(n))]


@pytest.fixture
def market(monkeypatch):
    state = SimpleNamespace(jobs=jobs(3), total=None)
    monkeypatch.setattr(queries, "load_vocabulary", lambda: VOCAB)
    monkeypatch.setattr(queries, "find_jobs", lambda *_: queries.SearchResult(
        state.jobs, state.total or len(state.jobs), {"itviec": today()}))
    return state


def add(store, *, allowed=True, **options):
    async def go():
        tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        commands.register_alert_commands(tree, commands.VocabularyCache(), store)
        interaction = FakeInteraction()
        interaction.channel_id = 99
        interaction.app_permissions = SimpleNamespace(view_channel=True, send_messages=allowed, embed_links=True)
        await tree.get_command("alert").get_command("add").callback(interaction, **options)
        return interaction
    return asyncio.run(go())


def notify(client, store):
    asyncio.run(commands.send_new_jobs(client, store))


def test_only_jobs_that_appear_later_are_sent_once(market):
    store, client = FakeStore(), FakeClient()
    add(store, title="data ennnginer")
    assert store.alerts[0].title == "Data Engineer"      # đã sửa lỗi gõ trước khi lưu
    notify(client, store)
    assert not client.messages                           # cùng bản publish: không có gì mới

    market.jobs, store.version = jobs(5), V2
    notify(client, store)
    notify(client, store)
    assert len(client.messages) == 1
    channel, text, embed, mentions = client.messages[0]
    assert channel == 99 and "2 việc mới" in text and len(embed.fields) == 2
    assert mentions.everyone is not True and [u.id for u in mentions.users] == [1]


def test_nothing_new_is_silent(market):
    store, client = FakeStore(), FakeClient()
    add(store, title="Data Engineer")
    store.version = V2
    notify(client, store)
    assert not client.messages and store.alerts[0].checked_version == V2


def test_many_new_jobs_fit_in_one_message(market):
    store, client = FakeStore(), FakeClient()
    add(store, title="Data Engineer")
    market.jobs, store.version = jobs(40), V2
    notify(client, store)
    _, text, embed, _ = client.messages[0]
    assert "37 việc mới" in text and len(embed.fields) == commands.PAGE_SIZE and len(embed) <= commands.EMBED_MAX_CHARS


@pytest.mark.parametrize("status, retried_now", [(403, False), (500, True)])
def test_failed_message_is_not_counted_as_sent(market, status, retried_now):
    store = FakeStore()
    add(store, title="Data Engineer")
    market.jobs, store.version = jobs(4), V2
    kind = discord.Forbidden if status == 403 else discord.DiscordServerError
    notify(FakeClient(kind(SimpleNamespace(status=status, reason="x"), "x")), store)
    assert "job-3" not in store.sent[1]
    assert bool(store.waiting(V2)) is retried_now        # lỗi tạm thời thử lại sau 5 phút, mất quyền thì chờ publish sau


def test_one_broken_alert_does_not_block_the_others(market, monkeypatch):
    store, client = FakeStore(), FakeClient()
    store.add(JobAlert(1, 10, title="A"), [])
    store.add(JobAlert(1, 20, title="B"), [])
    normal = queries.find_jobs

    def sometimes(title, *rest):
        if title == "A":
            raise ConnectionError
        return normal(title, *rest)
    monkeypatch.setattr(queries, "find_jobs", sometimes)
    notify(client, store)
    assert [m[0] for m in client.messages] == [20]


@pytest.mark.parametrize("options, expected", [
    ({"city": "hcm"}, "chức danh hoặc kỹ năng"), ({"title": "Data Engineer", "allowed": False}, "quyền")])
def test_add_explains_what_is_missing(market, options, expected):
    store = FakeStore()
    assert expected in add(store, **options).private[0] and not store.alerts


def test_too_broad_alert_is_refused(market):
    store = FakeStore()
    market.total = MAX_MATCHES + 1
    assert "quá nhiều" in add(store, title="Data Engineer").sent[0].content and not store.alerts


def test_alert_limit(market):
    store = FakeStore()
    for _ in range(MAX_ALERTS_PER_USER):
        add(store, title="Data Engineer")
    assert "/alert remove" in add(store, title="Data Engineer").sent[0].content
