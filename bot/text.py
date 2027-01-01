"""Hàm xử lý chữ thuần túy (không phụ thuộc Discord/Trino) -> dễ test."""

from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone

SOURCE_LABELS = {"vietnamworks": "VietnamWorks", "itviec": "ITviec", "careerviet": "CareerViet",
                 "careerlink": "CareerLink"}

# Viết tắt người dùng hay gõ -> dạng không dấu để so khớp với tên tỉnh/thành
CITY_SHORTCUTS = {
    "hcm": "ho chi minh",
    "tphcm": "ho chi minh",
    "sg": "ho chi minh",
    "saigon": "ho chi minh",
    "sai gon": "ho chi minh",
    "hn": "ha noi",
    "hanoi": "ha noi",
    "dn": "da nang",
    "danang": "da nang",
}


def strip_accents(text: str) -> str:
    """'Hồ Chí Minh' -> 'ho chi minh' (bỏ dấu, viết thường, gộp khoảng trắng)."""
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", text)
    plain = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(plain.lower().split())


def resolve_cities(user_input: str, known_cities: list[str]) -> list[str]:
    """Tìm tên tỉnh/thành trong dữ liệu khớp với chữ người dùng gõ (không cần dấu, chấp nhận viết tắt)."""
    query = strip_accents(user_input)
    query = CITY_SHORTCUTS.get(query.replace(".", "").replace(" ", ""), CITY_SHORTCUTS.get(query, query))
    if not query:
        return []
    exact = [c for c in known_cities if strip_accents(c) == query]
    return exact or [c for c in known_cities if query in strip_accents(c)]


def format_million(amount: float | None) -> str | None:
    if amount is None:
        return None
    millions = amount / 1_000_000
    return f"{millions:.0f}" if millions == int(millions) else f"{millions:.1f}"


def format_salary(low: float | None, high: float | None) -> str:
    lo, hi = format_million(low), format_million(high)
    if lo and hi:
        return f"{lo}–{hi} triệu" if lo != hi else f"{lo} triệu"
    if hi:
        return f"Đến {hi} triệu"
    if lo:
        return f"Từ {lo} triệu"
    return "Không công khai"


def truncate(text: str | None, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[: limit - 1] + "…"


def whole_word_pattern(text: str) -> str:
    """Regex khớp nguyên từ: "Java" không khớp "JavaScript", "C" không khớp "C#" hay "C++"."""
    return rf"(?<![\p{{L}}\p{{N}}]){re.escape(text.strip().lower())}(?![\p{{L}}\p{{N}}#+])"


def page_count(total: int, page_size: int) -> int:
    return max(1, -(-total // page_size))


VIETNAM = timezone(timedelta(hours=7))
STALE_AFTER_DAYS = 2   # pipeline chạy mỗi sáng: lệch 1 ngày (chưa tới giờ chạy) là bình thường


def today() -> date:
    return datetime.now(VIETNAM).date()


def from_key(date_key: int | None) -> date | None:
    """20261226 -> date(2026, 12, 26)."""
    return datetime.strptime(str(date_key), "%Y%m%d").date() if date_key else None


def posted_ago(date_key: int | None, now: date) -> str | None:
    posted = from_key(date_key)
    if posted is None:
        return None
    days = (now - posted).days
    return "đăng hôm nay" if days <= 0 else "đăng hôm qua" if days == 1 else f"đăng {days} ngày trước"


def stale_warning(latest: dict[str, date], labels: dict[str, str], now: date) -> str | None:
    """Cảnh báo khi dữ liệu cũ: tin có thể đã đóng mà bot chưa biết. latest: {nguồn: ngày cập nhật gần nhất}."""
    old = {source: day for source, day in latest.items() if (now - day).days >= STALE_AFTER_DAYS}
    if not old:
        return None
    if len(old) == len(latest) and len(set(old.values())) == 1:
        day = next(iter(old.values()))
        return f"⚠️ Dữ liệu từ **{(now - day).days} ngày trước** ({day:%d/%m}), một số tin có thể đã đóng."
    names = ", ".join(f"{labels.get(s, s)} ({day:%d/%m})" for s, day in sorted(old.items()))
    return f"⚠️ Nguồn lâu chưa cập nhật: {names}. Tin từ đó có thể đã đóng."


def split_list(text: str, limit: int) -> list[str]:
    """'Python, SQL; python' -> ['Python', 'SQL']."""
    unique: dict[str, str] = {}
    for part in re.split(r"[,;]", text):
        value = " ".join(part.split())
        if value:
            unique.setdefault(value.lower(), value)
    return list(unique.values())[:limit]
