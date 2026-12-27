import asyncio
from datetime import date
from types import SimpleNamespace

import pytest

from bot.commands import EMBED_MAX_CHARS, JobPager, job_field
from bot.text import page_count


def make_jobs(n: int, text_len: int = 10, url_len: int = 60) -> list[dict]:
    return [{"canonical_job_key": str(i), "title": f"Job {i} " + "x" * text_len, "company_name": "C" * text_len,
             "cities": "Hà Nội", "source": "itviec", "job_url": f"https://e.vn/{i}/" + "u" * url_len,
             "salary_min_vnd": None, "salary_max_vnd": None,
             "posted_date_key": 20261220, "matched_skills": [], "has_skills": True} for i in range(n)]


class FakeResponse:
    def __init__(self):
        self.edited, self.messages = None, []

    async def edit_message(self, **kwargs):
        self.edited = kwargs

    async def send_message(self, text, ephemeral=False):
        self.messages.append((text, ephemeral))


def interaction(user_id=1):
    return SimpleNamespace(user=SimpleNamespace(id=user_id), response=FakeResponse())


@pytest.mark.parametrize("total, pages", [(0, 1), (1, 1), (10, 1), (11, 2), (154, 16)])
def test_page_count(total, pages):
    assert page_count(total, 10) == pages


def test_walk_all_pages_without_repeats():
    async def run():
        pager = JobPager("Tin tuyển Python", make_jobs(25), owner_id=1)
        assert pager.previous.disabled and not pager.next.disabled
        seen = [f.value for f in pager.embed().fields]
        while not pager.next.disabled:
            click = interaction()
            await pager.next.callback(click)
            seen += [f.value for f in click.response.edited["embed"].fields]
        assert len(seen) == len(set(seen)) == 25
        assert "Trang 3/3" in pager.embed().footer.text
        await pager.previous.callback(interaction())
        assert pager.page == 1 and not pager.next.disabled
    asyncio.run(run())


def test_only_owner_can_turn_pages():
    async def run():
        pager = JobPager("x", make_jobs(25), owner_id=1)
        stranger = interaction(user_id=2)
        assert await pager.interaction_check(interaction(1))
        assert not await pager.interaction_check(stranger)
        assert stranger.response.messages[0][1] is True
    asyncio.run(run())


@pytest.mark.parametrize("url_len", [60, 300, 900])
def test_embed_stays_within_discord_limits(url_len):
    async def run():
        embed = JobPager("x" * 500, make_jobs(10, text_len=400, url_len=url_len), owner_id=1,
                         wanted=["x" * 40, "y" * 40, "z" * 40]).embed()
        assert len(embed.fields) == 10
        assert len(embed) <= EMBED_MAX_CHARS
        assert all(len(f.name) <= 256 and len(f.value) <= 1024 for f in embed.fields)
    asyncio.run(run())


def test_total_is_honest_when_results_are_capped():
    async def run():
        text = JobPager("x", make_jobs(20), owner_id=1, total=604).embed().footer.text
        assert "604 tin" in text and "xem được 20 tin đầu" in text
        assert "xem được" not in JobPager("x", make_jobs(20), owner_id=1, total=20).embed().footer.text
    asyncio.run(run())


@pytest.mark.parametrize("matched, has_skills, wanted, expected", [
    (["Python", "SQL"], True, ["Python", "SQL", "AWS"], "Khớp 2/3: Python, SQL"),
    ([], True, ["Python"], "Không ghi Python"),
    ([], False, ["Python"], "Tin không ghi rõ kỹ năng"),
])
def test_each_job_explains_the_match(matched, has_skills, wanted, expected):
    job = {**make_jobs(1)[0], "matched_skills": matched, "has_skills": has_skills}
    value = job_field(job, wanted, date(2026, 12, 26))[1]
    assert expected in value and "đăng 6 ngày trước" in value
    assert "Khớp" not in job_field({**job, "matched_skills": ["Python"]}, ["Python"], date(2026, 12, 26))[1]
