"""Slash command của Discord bot.

Truy vấn Trino là I/O đồng bộ -> chạy trong thread (asyncio.to_thread) để không chặn event loop của bot.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

import discord
from discord import app_commands
from discord.ext import tasks

from bot import queries
from bot.roles import same_role_names
from bot.search import Match, Vocabulary, suggest, suggest_in_list
from bot.text import (
    format_million,
    format_salary,
    page_count,
    posted_ago,
    resolve_cities,
    split_list,
    stale_warning,
    today,
    truncate,
)

log = logging.getLogger(__name__)

COLOR = discord.Color.from_rgb(43, 108, 176)
SOURCE_LABELS = {"vietnamworks": "VietnamWorks", "itviec": "ITviec", "careerviet": "CareerViet"}


def footer(embed: discord.Embed, latest: dict[str, date]) -> discord.Embed:
    updated = f"Dữ liệu {max(latest.values()):%d/%m/%Y}" if latest else "VietJob"
    embed.set_footer(text=updated)
    return embed


PAGE_SIZE = 10
# Discord chỉ cho sửa tin nhắn trả lời lệnh trong 15 phút -> khóa nút trước mốc đó
PAGER_TIMEOUT_SECONDS = 14 * 60
EMBED_MAX_CHARS = 6000


def skill_note(job: dict, wanted: list[str]) -> str | None:
    """'Khớp 2/3: Python, SQL'. Chỉ hiện khi giúp phân biệt các tin với nhau."""
    matched = job.get("matched_skills") or []
    if not wanted or (len(wanted) == 1 and matched):
        return None
    if matched:
        return f"✅ Khớp {len(matched)}/{len(wanted)}: {', '.join(matched)}"
    return f"Không ghi {' / '.join(wanted)}" if job.get("has_skills") else "Tin không ghi rõ kỹ năng"


def job_field(job: dict, wanted: list[str], now: date) -> tuple[str, str]:
    details = " • ".join(filter(None, [
        truncate(job["company_name"], 60) or "Ẩn danh",
        truncate(job["cities"], 60),
        format_salary(job["salary_min_vnd"], job["salary_max_vnd"]),
        SOURCE_LABELS.get(job["source"], job["source"]),
        posted_ago(job.get("posted_date_key"), now),
    ]))
    note = skill_note(job, wanted)
    link = f"[Xem tin]({job['job_url']})" if len(job["job_url"]) <= 600 else None   # mỗi mục tối đa 1024 ký tự
    lines = [details, truncate(note, 120) if note else None, link]
    return truncate(job["title"], 100), "\n".join(line for line in lines if line)


class JobPager(discord.ui.View):
    """Danh sách tin chia trang bằng nút Trước/Sau. Giữ sẵn toàn bộ kết quả của một lần tìm."""

    def __init__(self, heading: str, jobs: list[dict], owner_id: int, *, total: int | None = None,
                 wanted: list[str] | None = None, updated: date | None = None) -> None:
        super().__init__(timeout=PAGER_TIMEOUT_SECONDS)
        self.total = len(jobs) if total is None else total
        self.wanted = wanted or []
        self.updated = updated
        self.heading = heading
        self.jobs = jobs
        self.owner_id = owner_id
        self.page = 0
        self.pages = page_count(len(jobs), PAGE_SIZE)
        self.message: discord.Message | None = None
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.previous.disabled = self.page == 0
        self.next.disabled = self.page >= self.pages - 1

    def embed(self) -> discord.Embed:
        start = self.page * PAGE_SIZE
        embed = discord.Embed(title=truncate(self.heading, 200), color=COLOR)
        count = f"{self.total} tin" + (f" (xem được {len(self.jobs)} tin đầu)" if self.total > len(self.jobs) else "")
        embed.set_footer(text=" • ".join(filter(None, [
            f"Trang {self.page + 1}/{self.pages}", count, self.updated and f"Dữ liệu {self.updated:%d/%m/%Y}"])))
        now = today()
        for number, job in enumerate(self.jobs[start:start + PAGE_SIZE], start + 1):
            name, value = job_field(job, self.wanted, now)
            embed.add_field(name=f"{number}. {name}", value=value, inline=False)
        # Link dài bất thường: bỏ link dài nhất (vẫn giữ tin) cho tới khi vừa, nếu không Discord từ chối cả trang
        while len(embed) > EMBED_MAX_CHARS:
            index, field = max(enumerate(embed.fields), key=lambda item: len(item[1].value))
            if "[Xem tin](" not in field.value:
                break
            embed.set_field_at(index, name=field.name, value=field.value.rsplit("\n", 1)[0], inline=False)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id == self.owner_id:
            return True
        await interaction.response.send_message("Chỉ người gõ lệnh mới lật trang được. Bạn gõ `/jobs` để tìm riêng nhé.",
                                                ephemeral=True)
        return False

    async def _go(self, interaction: discord.Interaction, step: int) -> None:
        self.page = min(max(self.page + step, 0), self.pages - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="◀ Trước", style=discord.ButtonStyle.secondary)
    async def previous(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._go(interaction, -1)

    @discord.ui.button(label="Sau ▶", style=discord.ButtonStyle.primary)
    async def next(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._go(interaction, 1)

    async def on_timeout(self) -> None:
        self.previous.disabled = self.next.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                log.info("Không khóa được nút lật trang (tin nhắn đã bị xóa hoặc hết hạn)")


VOCABULARY_MAX_AGE_SECONDS = 30 * 60
Text = app_commands.Range[str, 1, 60]
LongText = app_commands.Range[str, 1, 100]
MAX_SKILLS = 5
POSTED_CHOICES = {"Hôm nay": 0, "3 ngày qua": 3, "7 ngày qua": 7, "30 ngày qua": 30}


class VocabularyCache:
    """Giữ từ điển trong bộ nhớ: gợi ý khi đang gõ phải trả lời trong 3 giây, không kịp hỏi Trino mỗi phím."""

    def __init__(self) -> None:
        self.current = Vocabulary()
        self.loaded_at: float | None = None
        self._lock = asyncio.Lock()

    async def fresh(self) -> Vocabulary:
        async with self._lock:
            if self.loaded_at is None or time.monotonic() - self.loaded_at > VOCABULARY_MAX_AGE_SECONDS:
                self.current = await asyncio.to_thread(queries.load_vocabulary)
                self.loaded_at = time.monotonic()
                log.info("Đã nạp từ điển: %d kỹ năng, %d chức danh, %d tỉnh/thành", len(self.current.skills),
                         len(self.current.roles), len(self.current.cities))
        return self.current


class VietJobBot(discord.Client):
    def __init__(self) -> None:
        # Bot nhắc lại chữ người dùng gõ -> tắt mention để không ai lợi dụng bot gọi @everyone
        super().__init__(intents=discord.Intents.default(), allowed_mentions=discord.AllowedMentions.none())
        self.tree = app_commands.CommandTree(self)
        self.vocabulary = VocabularyCache()

    @tasks.loop(minutes=1)
    async def refresh_vocabulary(self) -> None:
        try:
            await self.vocabulary.fresh()
        except Exception as exc:  # Trino chưa sẵn sàng -> phút sau thử lại, tiếp tục dùng từ điển cũ
            log.warning("Chưa nạp được từ điển gợi ý: %s", exc)

    async def setup_hook(self) -> None:
        register_commands(self.tree, self.vocabulary)
        self.refresh_vocabulary.start()
        guild_id = os.environ.get("DISCORD_GUILD_ID")
        if guild_id:
            # Đồng bộ vào một server cụ thể: có hiệu lực ngay (đồng bộ toàn cục mất tới 1 giờ)
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("Đã đồng bộ %d slash command", len(synced))

    async def on_ready(self) -> None:
        log.info("Bot đã đăng nhập: %s", self.user)


async def run_query(interaction: discord.Interaction, func, *args):
    """Chạy truy vấn trong thread; lỗi -> báo người dùng một câu dễ hiểu, chi tiết ghi vào log."""
    try:
        if asyncio.iscoroutinefunction(func):
            return await func(*args)
        return await asyncio.to_thread(func, *args)
    except Exception:
        log.exception("Truy vấn lỗi: %s", func.__name__)
        await interaction.followup.send("⚠️ Không truy vấn được dữ liệu lúc này (Trino chưa sẵn sàng?). Thử lại sau.")
        return None


def choices(values: list[str]) -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=v[:100], value=v[:100]) for v in values]


def correction_note(typed: str, match: Match) -> str | None:
    if not match.corrected:
        return None
    return f"🔎 Không có “{discord.utils.escape_markdown(typed)}”, đang hiện kết quả cho **{match.value}**."


def not_understood(label: str, typed: str, match: Match) -> str:
    text = f"Không tìm thấy {label} **{discord.utils.escape_markdown(typed)}** trong các tin đang tuyển."
    if match.suggestions:
        text += f" Có phải bạn muốn tìm: {', '.join(match.suggestions)}?"
    return text


@dataclass
class Search:
    """Kết quả của lệnh /jobs. error: không hiểu từ khóa nào đó nên chưa tìm."""
    heading: str = ""
    notes: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    result: queries.SearchResult | None = None
    error: str | None = None


async def search_jobs(cache: VocabularyCache, title: str | None, skill: str | None, city: str | None,
                      level: str | None, posted: int | None) -> Search:
    vocab = await cache.fresh()
    found = Search()
    notes: list[str | None] = []
    cities: list[str] = []
    # So khớp gần đúng quét cả từ điển -> chạy trong thread để không làm khựng bot
    if title:
        match = await asyncio.to_thread(vocab.understand_title, title)
        if not match.value:
            return Search(error=not_understood("chức danh", title, match))
        notes.append(correction_note(title, match))
        title = match.value
        similar = [name for name in same_role_names(title)[1:] if vocab.count(name)]
        if similar:
            notes.append(f"➕ Tìm cả tên gọi tương tự: {', '.join(similar[:6])}{'…' if len(similar) > 6 else ''}")
    if skill:
        unknown = []
        for typed in split_list(skill, MAX_SKILLS):
            match = await asyncio.to_thread(vocab.understand_skill, typed)
            if match.value and match.value not in found.skills:
                notes.append(correction_note(typed, match))
                found.skills.append(match.value)
            elif not match.value:
                unknown.append(not_understood("kỹ năng", typed, match))
        if not found.skills:
            return Search(error="\n".join(unknown) or "Bạn chưa điền kỹ năng nào.")
        notes += unknown      # một kỹ năng gõ sai không làm hỏng cả lần tìm
    if city:
        cities, match = await asyncio.to_thread(vocab.understand_city, city)
        if not cities:
            return Search(error=not_understood("tỉnh/thành", city, match))
        notes.append(correction_note(city, match))
    since = None if posted is None else today() - timedelta(days=posted)
    since_label = next((name.lower() for name, days in POSTED_CHOICES.items() if days == posted), None)
    found.heading = " • ".join(filter(None, [title, ", ".join(found.skills), level, ", ".join(cities), since_label]))
    found.result = await asyncio.to_thread(queries.find_jobs, title, found.skills, cities, level, since)
    notes.append(stale_warning(found.result.latest, SOURCE_LABELS, today()))
    found.notes = [n for n in notes if n]
    return found


def register_commands(tree: app_commands.CommandTree, cache: VocabularyCache) -> None:
    @tree.command(name="jobs", description="Tìm việc theo chức danh, kỹ năng, nơi làm việc, cấp bậc, ngày đăng (điền ít nhất một ô)")
    @app_commands.describe(title="Chức danh, ví dụ: Data Engineer, Tester",
                           skill="Một hoặc nhiều kỹ năng, cách nhau bằng dấu phẩy: Python, SQL, AWS",
                           city="Nơi làm việc, ví dụ: hcm, Hà Nội, da nang", level="Cấp bậc", posted="Ngày đăng tin")
    @app_commands.choices(level=choices(["Intern", "Fresher", "Experienced", "Manager", "Director"]),
                          posted=[app_commands.Choice(name=n, value=v) for n, v in POSTED_CHOICES.items()])
    async def jobs(interaction: discord.Interaction, title: Text | None = None, skill: LongText | None = None,
                   city: Text | None = None, level: str | None = None, posted: int | None = None):
        if not any((title, skill, city, level)) and posted is None:
            await interaction.response.send_message(
                "Điền ít nhất một ô nhé, ví dụ: `/jobs title:Data Engineer city:hcm`", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        found = await run_query(interaction, search_jobs, cache, title, skill, city, level, posted)
        if found is None:
            return
        if found.error:
            await interaction.followup.send(truncate(found.error, 1900))
            return
        if not found.result.jobs:
            await interaction.followup.send(truncate("\n".join(
                [*found.notes, f"Không có tin nào thỏa mọi điều kiện: **{found.heading}**. Thử bỏ bớt một ô."]), 1900))
            return
        content = truncate("\n".join(found.notes), 1900) or discord.utils.MISSING
        pager = JobPager(found.heading, found.result.jobs, interaction.user.id, total=found.result.total,
                         wanted=found.skills, updated=max(found.result.latest.values(), default=None))
        if pager.pages == 1:
            await interaction.followup.send(content, embed=pager.embed())
            return
        pager.message = await interaction.followup.send(content, embed=pager.embed(), view=pager, wait=True)

    @jobs.autocomplete("title")
    async def title_suggestions(_: discord.Interaction, current: str):
        return choices(suggest(current, cache.current.roles))

    @jobs.autocomplete("skill")
    async def skills_suggestions(_: discord.Interaction, current: str):
        return choices(suggest_in_list(current, cache.current.skills))

    @jobs.autocomplete("city")
    async def city_suggestions(_: discord.Interaction, current: str):
        cities = cache.current.cities
        return choices(resolve_cities(current, cities)[:25] or suggest(current, cities))

    @tree.command(name="skill", description="Thống kê một kỹ năng: số tin đang tuyển, lương trung vị, thứ hạng")
    @app_commands.describe(skill="Tên kỹ năng, ví dụ: Python")
    async def skill(interaction: discord.Interaction, skill: str):
        await interaction.response.defer(thinking=True)
        vocab = await run_query(interaction, cache.fresh)
        if vocab is None:
            return
        match = await asyncio.to_thread(vocab.understand_skill, skill, True)
        # Không có trong từ điển vẫn thử nguyên văn: từ điển bỏ qua kỹ năng chỉ có 1 tin
        exact = await run_query(interaction, queries.skill_stats_or_empty, skill)
        if exact is None:
            return
        stats = exact or (match.value and await run_query(interaction, queries.skill_stats, match.value))
        if not stats:
            await interaction.followup.send(not_understood("kỹ năng", skill, match))
            return
        median = format_million(stats["median_salary_vnd"])
        embed = discord.Embed(title=f"Kỹ năng: {stats['skill_name']}", color=COLOR)
        embed.add_field(name="Tin đang tuyển", value=str(stats["active_jobs"]))
        embed.add_field(name="Xếp hạng nhu cầu", value=f"#{stats['demand_rank']}")
        embed.add_field(name="Lương trung vị",
                        value=f"{median} triệu/tháng" if median else "Chưa đủ dữ liệu",)
        embed.add_field(name="Số tin công khai lương", value=str(stats["jobs_with_salary"]))
        note = None if exact else correction_note(skill, match)
        await interaction.followup.send(note or discord.utils.MISSING, embed=footer(embed, cache.current.latest))

    @skill.autocomplete("skill")
    async def skill_suggestions(_: discord.Interaction, current: str):
        return choices(suggest(current, cache.current.skills))

    @tree.command(name="top-skills", description="Các kỹ năng được tuyển nhiều nhất")
    @app_commands.describe(n="Số kỹ năng (1–25), mặc định 10")
    async def top_skills(interaction: discord.Interaction, n: app_commands.Range[int, 1, 25] = 10):
        await interaction.response.defer(thinking=True)
        rows = await run_query(interaction, queries.top_skills, n)
        if rows is None:
            return
        lines = [
            f"**{i}. {r['skill_name']}** — {r['active_jobs']} tin"
            + (f" • trung vị {format_million(r['median_salary_vnd'])} triệu" if r["median_salary_vnd"] else "")
            for i, r in enumerate(rows, 1)
        ]
        embed = discord.Embed(title=f"Top {len(rows)} kỹ năng được tuyển nhiều nhất",
                              description="\n".join(lines), color=COLOR)
        await interaction.followup.send(embed=footer(embed, cache.current.latest))

    @tree.command(name="salary", description="Lương theo cấp bậc (triệu VND/tháng)")
    async def salary(interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        rows = await run_query(interaction, queries.salary_by_level)
        if rows is None:
            return
        lines = []
        for r in rows:
            if r["median_salary_vnd"]:
                lines.append(f"**{r['job_level']}**: {format_million(r['p25_salary_vnd'])} – "
                             f"**{format_million(r['median_salary_vnd'])}** – {format_million(r['p75_salary_vnd'])}"
                             f" ({r['jobs_with_salary']} tin có lương)")
            else:
                lines.append(f"**{r['job_level']}**: chưa đủ dữ liệu ({r['jobs_with_salary']} tin có lương)")
        embed = discord.Embed(title="Lương theo cấp bậc (P25 – trung vị – P75, triệu/tháng)",
                              description="\n".join(lines), color=COLOR)
        await interaction.followup.send(embed=footer(embed, cache.current.latest))

    @tree.command(name="stats", description="Tổng quan thị trường và từng nguồn dữ liệu")
    async def stats(interaction: discord.Interaction):
        await interaction.response.defer(thinking=True)
        data = await run_query(interaction, queries.overview)
        if data is None:
            return
        s = data["summary"]
        embed = discord.Embed(title="Tổng quan thị trường tuyển dụng IT", color=COLOR,
                              description=f"Dữ liệu tính đến {s.get('as_of_date')}")
        embed.add_field(name="Tin đang tuyển", value=f"{s.get('active_jobs')} (không trùng: {s.get('unique_active_jobs')})")
        embed.add_field(name="Công ty", value=str(s.get("companies_hiring")))
        embed.add_field(name="Công khai lương", value=f"{s.get('pct_with_salary')}%")
        for src in data["sources"]:
            embed.add_field(
                name=SOURCE_LABELS.get(src["source"], src["source"]),
                value=f"{src['active_jobs']} tin • {src['pct_with_salary']}% có lương\n"
                      f"{src['also_on_other_sources']} tin cũng có ở nguồn khác",
            )
        await interaction.followup.send(embed=footer(embed, cache.current.latest))
