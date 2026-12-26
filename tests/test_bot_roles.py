import re

import pytest

from bot.roles import ROLE_GROUPS, role_pattern, same_role_names
from bot.text import strip_accents


def matches(typed: str, title: str) -> bool:
    # \p{L} là cú pháp của Trino, đổi sang cú pháp Python tương đương để test
    pattern = role_pattern(typed).replace(r"[\p{L}\p{N}]", r"[^\W_]").replace(
        r"[\p{L}\p{N}#+]", r"(?:[^\W_]|[#+])")
    return re.search(pattern, title.lower()) is not None


def test_each_name_belongs_to_one_group():
    names = [strip_accents(n) for group in ROLE_GROUPS for n in group]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("typed", ["Data Engineer", "kỹ sư dữ liệu", "ky su du lieu", "data platform engineer"])
@pytest.mark.parametrize("title", ["Senior Data Engineer (AWS)", "Kỹ Sư Dữ Liệu (DE)", "Data Engineering Intern",
                                   "Kỹ sư Nền tảng Dữ liệu (Senior Data Platform Engineer)"])
def test_any_name_finds_the_whole_group(typed, title):
    assert matches(typed, title)


@pytest.mark.parametrize("typed, title", [
    ("Data Engineer", "Data Analyst"), ("Data Engineer", "Nhập dữ liệu"), ("Tester", "Backend Developer"),
    ("Backend Developer", "Senior Data Engineer"), ("Data Engineer", "Backend Developer (Java)"),
    ("Tester", "Penetration Tester"), ("Tester", "Chuyên Viên Kiểm Thử Xâm Nhập (Pentest)"), ("System Administrator", "Bridge System Engineer"),
    ("Product Manager", "Product Owner"), ("Project Manager", "Product Owner - Phòng Quản Trị Dự Án"),
])
def test_different_roles_stay_apart(typed, title):
    assert not matches(typed, title)


def test_no_role_name_is_found_when_searching_another_role():
    """Mọi cặp nghề: tìm nghề này không được ra tên của nghề kia."""
    mixed = [(a[0], name) for a in ROLE_GROUPS for b in ROLE_GROUPS if a is not b for name in b if matches(a[0], name)]
    assert not mixed


def test_department_head_still_counts():
    assert matches("Data Scientist", "Trưởng phòng Khoa học dữ liệu")


def test_unknown_title_is_searched_as_typed():
    assert same_role_names("Scrum Master") == ["Scrum Master"]
