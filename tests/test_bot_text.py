import pytest

from bot.text import format_salary, resolve_cities, strip_accents, truncate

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
