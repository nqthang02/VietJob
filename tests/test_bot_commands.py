"""Chạy nguyên lệnh Discord với interaction giả và truy vấn giả (không cần mạng, Trino hay token)."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from bot import commands, queries
from bot.text import today
from tests.test_bot_pager import make_jobs
from tests.test_bot_search import VOCAB


class FakeInteraction:
    def __init__(self):
        self.user = SimpleNamespace(id=1)
        self.sent, self.private = [], []
        self.response = SimpleNamespace(defer=self._defer, send_message=self._private)
        self.followup = SimpleNamespace(send=self._send)

    async def _defer(self, **_):
        pass

    async def _private(self, text, ephemeral=False):
        self.private.append(text)

    async def _send(self, content=discord.utils.MISSING, **kwargs):
        self.sent.append(SimpleNamespace(content=content or "", **kwargs))


@pytest.fixture
def run(monkeypatch):
    calls = []

    def fake_find_jobs(title, skills, cities, level, since):
        calls.append((title, skills, cities, level, since))
        return queries.SearchResult(make_jobs(25), 25, {"itviec": today()})

    monkeypatch.setattr(queries, "load_vocabulary", lambda: VOCAB)
    monkeypatch.setattr(queries, "find_jobs", fake_find_jobs)

    def _run(name, **options):
        async def go():
            tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
            commands.register_commands(tree, commands.VocabularyCache())
            interaction = FakeInteraction()
            await tree.get_command(name).callback(interaction, **options)
            return interaction
        return asyncio.run(go()), calls
    return _run


def test_all_commands_register_with_autocomplete():
    async def go():
        tree = app_commands.CommandTree(discord.Client(intents=discord.Intents.none()))
        cache = commands.VocabularyCache()
        cache.current = VOCAB
        commands.register_commands(tree, cache)
        assert {c.name for c in tree.get_commands()} == {"jobs", "skill", "top-skills", "salary", "stats"}
        params = {p.name: p for p in tree.get_command("jobs").parameters}
        assert not any(p.required for p in params.values())
        assert [n for n, p in params.items() if p.autocomplete] == ["title", "skill", "city"]
        assert (await tree.get_command("jobs")._params["skill"].autocomplete(None, "Python, ja"))[0].value == "Python, Java"
        found = await tree.get_command("jobs")._params["title"].autocomplete(None, "data en")
        assert found[0].value == "Data Engineer"
    asyncio.run(go())


def test_typo_is_corrected_and_user_is_told(run):
    interaction, calls = run("jobs", title="data ennnginer", city="hcm")
    assert calls == [("Data Engineer", [], ["Hồ Chí Minh"], None, None)]
    message = interaction.sent[0]
    assert "data ennnginer" in message.content and "Data Engineer" in message.content
    assert len(message.embed.fields) == 10 and message.view.pages == 3


def test_city_only_and_no_note_when_spelled_right(run):
    interaction, calls = run("jobs", city="Đà Nẵng")
    assert calls == [(None, [], ["Đà Nẵng"], None, None)]
    assert not interaction.sent[0].content


def test_similar_titles_are_announced(run):
    interaction, _ = run("jobs", title="tester")
    assert "Kiểm thử" in interaction.sent[0].content


def test_empty_command_asks_for_input(run):
    interaction, calls = run("jobs")
    assert not calls and "ít nhất một ô" in interaction.private[0]


def test_unknown_word_does_not_guess(run):
    interaction, calls = run("jobs", title="bác sĩ thú y")
    assert not calls and "Không tìm thấy chức danh" in interaction.sent[0].content


def test_no_result_for_combination(run, monkeypatch):
    monkeypatch.setattr(queries, "find_jobs", lambda *_: queries.SearchResult([], 0, {"itviec": today()}))
    interaction, _ = run("jobs", title="Data Engineer", level="Director")
    assert "Thử bỏ bớt một ô" in interaction.sent[0].content


def test_query_failure_gives_friendly_message(run, monkeypatch):
    def boom(*_):
        raise ConnectionError("trino down")
    monkeypatch.setattr(queries, "find_jobs", boom)
    interaction, _ = run("jobs", skill="Python")
    assert len(interaction.sent) == 1 and "Không truy vấn được" in interaction.sent[0].content


def test_skill_command_corrects_typo(run, monkeypatch):
    stats = {"skill_name": "Python", "active_jobs": 9, "jobs_with_salary": 3, "median_salary_vnd": 3e7, "demand_rank": 1}
    monkeypatch.setattr(queries, "skill_stats", lambda s: stats if s.lower() == "python" else None)
    interaction, _ = run("skill", skill="pyhton")
    assert "Python" in interaction.sent[0].embed.title and "pyhton" in interaction.sent[0].content
    interaction, _ = run("skill", skill="python")
    assert not interaction.sent[0].content


def test_several_skills_with_typo_and_unknown(run):
    interaction, calls = run("jobs", skill="pyhton, SQL; sql, zzzzzz")
    assert calls[0][1] == ["Python", "SQL"]
    text = interaction.sent[0].content
    assert "pyhton" in text and "zzzzzz" in text       # báo từ đã sửa và từ không hiểu, nhưng vẫn tìm


def test_only_unknown_skills_does_not_search(run):
    interaction, calls = run("jobs", skill="zzzzzz")
    assert not calls and "Không tìm thấy kỹ năng" in interaction.sent[0].content


@pytest.mark.parametrize("days", [0, 7])
def test_posted_filter_alone_is_enough(run, days):
    interaction, calls = run("jobs", posted=days)
    assert calls[0][4] == today() - timedelta(days=days) and not interaction.private


def test_old_data_is_flagged(run, monkeypatch):
    old = today() - timedelta(days=14)
    monkeypatch.setattr(queries, "find_jobs", lambda *_: queries.SearchResult(make_jobs(1), 1, {"itviec": old}))
    interaction, _ = run("jobs", skill="Python")
    assert "14 ngày trước" in interaction.sent[0].content
    assert f"{old:%d/%m/%Y}" in interaction.sent[0].embed.footer.text
