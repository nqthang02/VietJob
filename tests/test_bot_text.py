from datetime import date

import pytest

from bot.text import format_salary, posted_ago, resolve_cities, split_list, stale_warning, strip_accents, truncate

CITIES = ["Hà Nội", "Hồ Chí Minh", "Đà Nẵng", "Bà Rịa - Vũng Tàu", "Khác"]


def test_strip_accents():
    assert strip_accents("  Hồ   Chí Minh ") == "ho chi minh"
    assert strip_accents("Đà Nẵng") == "da nang"


@pytest.mark.parametrize(
    "user_input, expected",
    [
        ("hcm", ["Hồ Chí Minh"]),
        ("TP.HCM", ["Hồ Chí Minh"]),
        ("sai gon", ["Hồ Chí Minh"]),
        ("ha noi", ["Hà Nội"]),
        ("Hà Nội", ["Hà Nội"]),
        ("da nang", ["Đà Nẵng"]),
        ("vung tau", ["Bà Rịa - Vũng Tàu"]),   # khớp một phần
        ("paris", []),
        ("", []),
    ],
)
def test_resolve_cities(user_input, expected):
    assert resolve_cities(user_input, CITIES) == expected


@pytest.mark.parametrize(
    "low, high, expected",
    [
        (20_000_000, 50_000_000, "20–50 triệu"),
        (None, 45_000_000, "Đến 45 triệu"),
        (12_000_000, None, "Từ 12 triệu"),
        (13_500_000, 13_500_000, "13.5 triệu"),
        (None, None, "Không công khai"),
    ],
)
def test_format_salary(low, high, expected):
    assert format_salary(low, high) == expected


def test_truncate():
    assert truncate("abcdef", 4) == "abc…"
    assert truncate(None, 4) == ""


NOW = date(2026, 12, 26)


@pytest.mark.parametrize("key, expected", [
    (20261226, "đăng hôm nay"), (20261227, "đăng hôm nay"), (20261225, "đăng hôm qua"), (20261130, "đăng 26 ngày trước"), (None, None)])
def test_posted_ago(key, expected):
    assert posted_ago(key, NOW) == expected


def test_stale_warning():
    fresh, old, older = date(2026, 12, 25), date(2026, 12, 12), date(2026, 12, 10)
    labels = {"itviec": "ITviec"}
    assert stale_warning({"itviec": fresh, "careerviet": NOW}, labels, NOW) is None
    assert "14 ngày trước" in stale_warning({"itviec": old, "careerviet": old}, labels, NOW)
    partial = stale_warning({"itviec": older, "careerviet": NOW}, labels, NOW)
    assert "ITviec (10/12)" in partial and "careerviet" not in partial
    assert stale_warning({}, labels, NOW) is None


def test_split_list():
    assert split_list(" Python , SQL;python,, C# ", 5) == ["Python", "SQL", "C#"]
    assert split_list("a,b,c", 2) == ["a", "b"] and split_list(" , ", 5) == []
