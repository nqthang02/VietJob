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
from bot.alerts import MAX_ALERTS_PER_USER, MAX_MATCHES, AlertStore, JobAlert, TooManyAlerts
from bot.roles import same_role_names
from bot.search import Match, Vocabulary, suggest, suggest_in_list
from bot.text import (
    SOURCE_LABELS,
    VIETNAM,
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


def jobs_embed(heading: str, jobs: list[dict], wanted: list[str], footer_text: str, start: int = 1) -> discord.Embed:
    embed = discord.Embed(title=truncate(heading, 200), color=COLOR)
    embed.set_footer(text=footer_text)
    now = today()
    for number, job in enumerate(jobs, start):
        name, value = job_field(job, wanted, now)
        embed.add_field(name=f"{number}. {name}", value=value, inline=False)
    # Link dài bất thường: bỏ link dài nhất (vẫn giữ tin) cho tới khi vừa, nếu không Discord từ chối cả trang
    while len(embed) > EMBED_MAX_CHARS:
        index, field_ = max(enumerate(embed.fields), key=lambda item: len(item[1].value))
        if "[Xem tin](" not in field_.value:
            break
        embed.set_field_at(index, name=field_.name, value=field_.value.rsplit("\n", 1)[0], inline=False)
    return embed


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
        count = f"{self.total} tin" + (f" (xem được {len(self.jobs)} tin đầu)" if self.total > len(self.jobs) else "")
        footer_text = " • ".join(filter(None, [
            f"Trang {self.page + 1}/{self.pages}", count, self.updated and f"Dữ liệu {self.updated:%d/%m/%Y}"]))
        return jobs_embed(self.heading, self.jobs[start:start + PAGE_SIZE], self.wanted, footer_text, start + 1)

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
LEVELS = ["Intern", "Fresher", "Experienced", "Manager", "Director"]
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
        self.alerts = AlertStore()

    @tasks.loop(minutes=5)
    async def notify_new_jobs(self) -> None:
        try:
            await send_new_jobs(self, self.alerts)
        except Exception as exc:  # Postgres hoặc Trino chưa sẵn sàng -> 5 phút sau thử lại
            log.warning("Chưa kiểm tra được việc mới: %s", exc)

    @notify_new_jobs.before_loop
    async def wait_for_login(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(minutes=1)
    async def refresh_vocabulary(self) -> None:
        try:
            await self.vocabulary.fresh()
        except Exception as exc:  # Trino chưa sẵn sàng -> phút sau thử lại, tiếp tục dùng từ điển cũ
            log.warning("Chưa nạp được từ điển gợi ý: %s", exc)

    async def setup_hook(self) -> None:
        register_commands(self.tree, self.vocabulary)
        register_alert_commands(self.tree, self.vocabulary, self.alerts)
        self.refresh_vocabulary.start()
        self.notify_new_jobs.start()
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
    title: str | None = None
    cities: list[str] = field(default_factory=list)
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
    found.title, found.cities = title, cities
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
    @app_commands.choices(level=choices(LEVELS),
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


async def send_new_jobs(client: discord.Client, store: AlertStore) -> None:
    """Gửi tin mới cho từng điều kiện chưa được so với bản publish hiện tại."""
    version = await asyncio.to_thread(store.published_version)
    if version is None:
        return
    for alert in await asyncio.to_thread(store.waiting, version):
        try:
            result = await asyncio.to_thread(queries.find_jobs, alert.title, alert.skills, alert.cities, alert.level)
            new = await asyncio.to_thread(store.unsent, alert, result.jobs)
            if new:
                await client.get_partial_messageable(alert.channel_id).send(
                    f"🔔 <@{alert.user_id}> có **{len(new)} việc mới** khớp **{discord.utils.escape_markdown(alert.label)}**"
                    + (f", dưới đây là {PAGE_SIZE} tin đầu. Xem đủ bằng `/jobs`." if len(new) > PAGE_SIZE else ""),
                    embed=jobs_embed(f"Việc mới: {alert.label}", new[:PAGE_SIZE], alert.skills,
                                     f"Dữ liệu {max(result.latest.values()):%d/%m/%Y} • Tắt bằng /alert remove"),
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(alert.user_id)]))
        except (discord.Forbidden, discord.NotFound):
            # Kênh đã xóa hoặc bot mất quyền: không ghi là đã gửi, chờ lần publish sau thử lại
            log.warning("Không gửi được vào kênh của điều kiện #%d", alert.id)
            new = []
        except Exception:         # lỗi tạm thời của một điều kiện không được chặn các điều kiện khác
            log.exception("Chưa xử lý được điều kiện #%d, sẽ thử lại", alert.id)
            continue
        await asyncio.to_thread(store.mark_checked, alert, version, [j["canonical_job_key"] for j in new])
        log.info("Điều kiện #%d: %d việc mới", alert.id, len(new))


def register_alert_commands(tree: app_commands.CommandTree, cache: VocabularyCache, store: AlertStore) -> None:
    group = app_commands.Group(name="alert", description="Tự báo khi có việc mới khớp điều kiện của bạn")

    @group.command(name="add", description="Báo vào kênh này mỗi khi có việc mới khớp (cần chức danh hoặc kỹ năng)")
    @app_commands.describe(title="Chức danh, ví dụ: Data Engineer", skill="Kỹ năng, cách nhau bằng dấu phẩy",
                           city="Nơi làm việc, ví dụ: hcm, Hà Nội", level="Cấp bậc")
    @app_commands.choices(level=choices(LEVELS))
    async def add(interaction: discord.Interaction, title: Text | None = None, skill: LongText | None = None,
                  city: Text | None = None, level: str | None = None):
        if not (title or skill):
            await interaction.response.send_message("Điền chức danh hoặc kỹ năng nhé, ví dụ: `/alert add title:Data Engineer city:hcm`",
                                                    ephemeral=True)
            return
        permissions = interaction.app_permissions
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            await interaction.response.send_message("Bot chưa có quyền gửi tin vào kênh này. Hãy cấp quyền Send Messages và "
                                                    "Embed Links, hoặc gõ lệnh ở kênh khác.", ephemeral=True)
            return
        await interaction.response.defer(thinking=True)
        # Đọc phiên bản TRƯỚC khi tìm: nếu publish xen giữa thì lần kiểm tra sau vẫn so lại, không sót tin
        version = await run_query(interaction, store.published_version)
        if version is None:
            return
        found = await run_query(interaction, search_jobs, cache, title, skill, city, level, None)
        if found is None:
            return
        if found.error:
            await interaction.followup.send(truncate(found.error, 1900))
            return
        if found.result.total > MAX_MATCHES:
            await interaction.followup.send(f"Điều kiện này đang khớp {found.result.total} việc, sẽ báo quá nhiều. "
                                            "Thêm chức danh hoặc nơi làm việc để thu hẹp nhé.")
            return
        alert = JobAlert(interaction.user.id, interaction.channel_id, found.title, found.skills, found.cities, level, version)
        try:
            await asyncio.to_thread(store.add, alert, [j["canonical_job_key"] for j in found.result.jobs])
        except TooManyAlerts:
            await interaction.followup.send(f"Bạn đã có {MAX_ALERTS_PER_USER} điều kiện. Xóa bớt bằng `/alert remove`.")
            return
        except Exception:
            log.exception("Không lưu được điều kiện báo việc")
            await interaction.followup.send("⚠️ Chưa lưu được điều kiện, thử lại sau nhé.")
            return
        await interaction.followup.send(truncate("\n".join([
            *found.notes,
            f"✅ Đã bật báo việc mới cho **{discord.utils.escape_markdown(alert.label)}** ở kênh này.",
            f"Hiện có {found.result.total} việc khớp, xem bằng `/jobs`. Từ lần cập nhật sau, bot chỉ báo việc chưa có trong số này."]), 1900))

    @add.autocomplete("title")
    async def title_suggestions(_: discord.Interaction, current: str):
        return choices(suggest(current, cache.current.roles))

    @add.autocomplete("skill")
    async def skill_suggestions(_: discord.Interaction, current: str):
        return choices(suggest_in_list(current, cache.current.skills))

    @add.autocomplete("city")
    async def city_suggestions(_: discord.Interaction, current: str):
        cities = cache.current.cities
        return choices(resolve_cities(current, cities)[:25] or suggest(current, cities))

    @group.command(name="list", description="Xem các điều kiện báo việc của bạn")
    async def list_alerts(interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        alerts = await run_query(interaction, store.of_user, interaction.user.id)
        if alerts is None:
            return
        lines = [f"**{a.label}** ở <#{a.channel_id}>, kiểm tra gần nhất {a.checked_version.astimezone(VIETNAM):%H:%M %d/%m}"
                 if a.checked_version else f"**{a.label}** ở <#{a.channel_id}>, chưa kiểm tra lần nào" for a in alerts]
        await interaction.followup.send("\n".join(lines) or "Bạn chưa có điều kiện nào. Tạo bằng `/alert add`.", ephemeral=True)

    @group.command(name="remove", description="Tắt một điều kiện báo việc")
    @app_commands.describe(alert="Chọn điều kiện cần tắt")
    async def remove(interaction: discord.Interaction, alert: int):
        await interaction.response.defer(ephemeral=True, thinking=True)
        removed = await run_query(interaction, store.remove, alert, interaction.user.id)
        if removed is not None:
            await interaction.followup.send("Đã tắt." if removed else "Không thấy điều kiện đó.", ephemeral=True)

    @remove.autocomplete("alert")
    async def own_alerts(interaction: discord.Interaction, current: str):
        alerts = await asyncio.to_thread(store.of_user, interaction.user.id)
        return [app_commands.Choice(name=a.label[:100], value=a.id) for a in alerts if current.lower() in a.label.lower()]

    tree.add_command(group)
