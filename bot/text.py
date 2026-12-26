"""Hàm xử lý chữ thuần túy (không phụ thuộc Discord/Trino) -> dễ test."""

from __future__ import annotations

import re
import unicodedata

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
