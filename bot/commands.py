"""Slash command của Discord bot.

Truy vấn Trino là I/O đồng bộ -> chạy trong thread (asyncio.to_thread) để không chặn event loop của bot.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time

import discord
from discord import app_commands
from discord.ext import tasks

from bot import queries
from bot.roles import same_role_names
from bot.search import Match, Vocabulary, suggest
from bot.text import format_million, format_salary, page_count, resolve_cities, truncate

log = logging.getLogger(__name__)

COLOR = discord.Color.from_rgb(43, 108, 176)
SOURCE_LABELS = {"vietnamworks": "VietnamWorks", "itviec": "ITviec", "careerviet": "CareerViet"}


def footer(embed: discord.Embed) -> discord.Embed:
    embed.set_footer(text="VietJob • dữ liệu cập nhật mỗi sáng 7h")
    return embed


PAGE_SIZE = 10
# Discord chỉ cho sửa tin nhắn trả lời lệnh trong 15 phút -> khóa nút trước mốc đó
PAGER_TIMEOUT_SECONDS = 14 * 60
EMBED_MAX_CHARS = 6000


def job_field(job: dict) -> tuple[str, str]:
    details = " • ".join(filter(None, [
        truncate(job["company_name"], 60) or "Ẩn danh",
        truncate(job["cities"], 60),
        format_salary(job["salary_min_vnd"], job["salary_max_vnd"]),
        SOURCE_LABELS.get(job["source"], job["source"]),
    ]))
    return truncate(job["title"], 100), f"{details}\n[Xem tin]({job['job_url']})"


class JobPager(discord.ui.View):
    """Danh sách tin chia trang bằng nút Trước/Sau. Giữ sẵn toàn bộ kết quả của một lần tìm."""

    def __init__(self, heading: str, jobs: list[dict], owner_id: int) -> None:
        super().__init__(timeout=PAGER_TIMEOUT_SECONDS)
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
        embed.set_footer(text=f"Trang {self.page + 1}/{self.pages} • {len(self.jobs)} tin • VietJob")
        for number, job in enumerate(self.jobs[start:start + PAGE_SIZE], start + 1):
            name, value = job_field(job)
            embed.add_field(name=f"{number}. {name}", value=value, inline=False)
        # Link dài bất thường: bỏ link dài nhất (vẫn giữ tin) cho tới khi vừa, nếu không Discord từ chối cả trang
        while len(embed) > EMBED_MAX_CHARS:
            index, field = max(enumerate(embed.fields), key=lambda item: len(item[1].value))
            if "\n" not in field.value:
                break
            embed.set_field_at(index, name=field.name, value=field.value.split("\n")[0], inline=False)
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


async def search_jobs(cache: VocabularyCache, title: str | None, skill: str | None, city: str | None,
                      level: str | None) -> tuple[str | None, list[dict], list[str]]:
    """-> (tiêu đề kết quả hoặc None nếu không hiểu từ khóa, danh sách tin, các dòng thông báo)."""
    vocab = await cache.fresh()
    notes, cities = [], []
    # So khớp gần đúng quét cả từ điển -> chạy trong thread để không làm khựng bot
    if title:
        match = await asyncio.to_thread(vocab.understand_title, title)
        if not match.value:
            return None, [], [not_understood("chức danh", title, match)]
        notes.append(correction_note(title, match))
        title = match.value
        similar = [name for name in same_role_names(title)[1:] if vocab.count(name)]
        if similar:
            notes.append(f"➕ Tìm cả tên gọi tương tự: {', '.join(similar[:6])}{'…' if len(similar) > 6 else ''}")
    if skill:
        match = await asyncio.to_thread(vocab.understand_skill, skill)
        if not match.value:
            return None, [], [not_understood("kỹ năng", skill, match)]
        notes.append(correction_note(skill, match))
        skill = match.value
    if city:
        cities, match = await asyncio.to_thread(vocab.understand_city, city)
        if not cities:
            return None, [], [not_understood("tỉnh/thành", city, match)]
        notes.append(correction_note(city, match))
    heading = " • ".join(filter(None, [title, skill, level, ", ".join(cities)]))
    jobs = await asyncio.to_thread(queries.find_jobs, title, skill, cities, level)
    return heading, jobs, [n for n in notes if n]


def register_commands(tree: app_commands.CommandTree, cache: VocabularyCache) -> None:
    @tree.command(name="jobs", description="Tìm việc theo chức danh, kỹ năng, nơi làm việc, cấp bậc (điền ít nhất một ô)")
    @app_commands.describe(title="Chức danh, ví dụ: Data Engineer, Tester", skill="Kỹ năng, ví dụ: Python, SQL",
                           city="Nơi làm việc, ví dụ: hcm, Hà Nội, da nang", level="Cấp bậc")
    @app_commands.choices(level=choices(["Intern", "Fresher", "Experienced", "Manager", "Director"]))
    async def jobs(interaction: discord.Interaction, title: Text | None = None, skill: Text | None = None,
                   city: Text | None = None, level: str | None = None):
        if not any((title, skill, city, level)):
            await interaction.response.send_message(
                "Điền ít nhất một ô nhé, ví dụ: `/jobs title:Data Engineer city:hcm`", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        result = await run_query(interaction, search_jobs, cache, title, skill, city, level)
        if result is None:
            return
        heading, found, notes = result
        if heading is None:
            await interaction.followup.send(notes[0])
            return
        if not found:
            await interaction.followup.send("\n".join(
                [*notes, f"Không có tin nào thỏa mọi điều kiện: **{heading}**. Thử bỏ bớt một ô."]))
            return
        content = "\n".join(notes) or discord.utils.MISSING
        pager = JobPager(heading, found, interaction.user.id)
        if pager.pages == 1:
            await interaction.followup.send(content, embed=pager.embed())
            return
        pager.message = await interaction.followup.send(content, embed=pager.embed(), view=pager, wait=True)

    @jobs.autocomplete("title")
    async def title_suggestions(_: discord.Interaction, current: str):
        return choices(suggest(current, cache.current.roles))

    @jobs.autocomplete("skill")
    async def skill_suggestions(_: discord.Interaction, current: str):
        return choices(suggest(current, cache.current.skills))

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
        await interaction.followup.send(note or discord.utils.MISSING, embed=footer(embed))

    skill.autocomplete("skill")(skill_suggestions)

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
        await interaction.followup.send(embed=footer(embed))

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
        await interaction.followup.send(embed=footer(embed))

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
        await interaction.followup.send(embed=footer(embed))
