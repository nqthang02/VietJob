"""Các tên gọi khác nhau của cùng một nghề, để tìm một tên là ra hết.

Chỉ gộp tên cùng nghĩa, không gộp nghề gần nhau (Data Engineer khác Data Analyst).
Mỗi tên được khớp nguyên cụm trong tiêu đề tin, nên không dùng từ quá chung ("developer", "dữ liệu").
Thêm nghề: thêm một dòng, tên đầu tiên là tên chính.
"""

from __future__ import annotations

import re

from bot.text import strip_accents, whole_word_pattern

ROLE_GROUPS: list[list[str]] = [
    ["Data Engineer", "Data Engineering", "Kỹ sư dữ liệu", "Data Platform Engineer", "Big Data Engineer",
     "ETL Developer", "ETL Engineer", "Data Warehouse Engineer", "Data Warehouse Developer"],
    ["Data Analyst", "Data Analysis", "Phân tích dữ liệu"],
    ["BI Developer", "BI Analyst", "BI Engineer", "Business Intelligence"],
    ["Data Scientist", "Data Science", "Khoa học dữ liệu"],
    ["AI Engineer", "Kỹ sư AI", "Kỹ sư trí tuệ nhân tạo", "Machine Learning Engineer", "ML Engineer",
     "AI/ML Engineer", "AI Developer"],
    ["Business Analyst", "Business Analysis", "Phân tích nghiệp vụ"],
    ["Tester", "Kiểm thử", "Kiểm thử phần mềm", "QC Engineer", "QA Engineer", "Test Engineer", "Software Tester",
     "Manual Tester", "Automation Tester"],
    ["Backend Developer", "Backend Engineer", "Back-end Developer", "Back-end Engineer", "Back end Developer",
     "Lập trình viên Backend", "Kỹ sư Backend"],
    ["Frontend Developer", "Frontend Engineer", "Front-end Developer", "Front-end Engineer", "Front end Developer",
     "Lập trình viên Frontend", "Kỹ sư Frontend"],
    ["Fullstack Developer", "Fullstack Engineer", "Full-stack Developer", "Full-stack Engineer",
     "Full stack Developer", "Full stack Engineer", "Lập trình viên Fullstack"],
    ["Software Engineer", "Software Developer", "Kỹ sư phần mềm", "Lập trình viên", "Phát triển phần mềm"],
    ["Mobile Developer", "Mobile Engineer", "Mobile Application Developer", "Lập trình viên Mobile",
     "Android Developer", "iOS Developer", "Flutter Developer", "React Native Developer"],
    ["DevOps Engineer", "DevOps", "Kỹ sư DevOps", "Site Reliability Engineer", "SRE", "DevSecOps Engineer",
     "DevSecOps"],
    ["Cloud Engineer", "Kỹ sư Cloud", "Cloud Operation", "Kỹ sư điện toán đám mây"],
    ["System Administrator", "System Admin", "Systems Administrator", "System Engineer", "Systems Engineer",
     "Quản trị hệ thống", "Kỹ sư hệ thống"],
    ["Network Engineer", "Kỹ sư mạng", "Quản trị mạng", "Network Administrator"],
    ["Database Administrator", "DBA", "Quản trị cơ sở dữ liệu", "Database Engineer"],
    ["Security Engineer", "Cyber Security", "Cybersecurity", "An ninh mạng", "An toàn thông tin", "Bảo mật thông tin",
     "Information Security", "Penetration Tester", "Pentester", "Pentest", "Security Tester",
     "Kiểm thử xâm nhập"],
    ["IT Support", "IT Helpdesk", "IT Help Desk", "Helpdesk", "Hỗ trợ kỹ thuật", "Nhân viên IT", "Technical Support"],
    ["Project Manager", "Quản lý dự án", "Quản trị dự án", "IT Project Manager"],
    ["Product Owner", "Chủ sản phẩm"],
    ["Product Manager", "Quản lý sản phẩm", "Quản trị sản phẩm"],
    ["Solution Architect", "Kiến trúc sư giải pháp", "Kiến trúc giải pháp"],
    ["Embedded Engineer", "Embedded Software Engineer", "Embedded Developer", "Kỹ sư nhúng", "Lập trình nhúng"],
    ["UX/UI Designer", "UI/UX Designer", "UI/UX", "UX/UI", "Product Designer"],
    ["Bridge System Engineer", "BrSE", "Kỹ sư cầu nối"],
]

_BY_NAME = {strip_accents(name): group for group in ROLE_GROUPS for name in group}


def role_group(text: str) -> list[str] | None:
    """Nhóm nghề chứa tên này (không phân biệt hoa/thường, có dấu hay không); None nếu không thuộc nhóm nào."""
    return _BY_NAME.get(strip_accents(text))


def same_role_names(text: str) -> list[str]:
    """Mọi tên cần tìm: tên người dùng gõ trước, rồi tới các tên cùng nghĩa."""
    group = role_group(text)
    if not group:
        return [text]
    return sorted(group, key=lambda name: strip_accents(name) != strip_accents(text))


# "Product Owner - Phòng Quản Trị Dự Án": tên phòng ban không cho biết nghề của tin
DEPARTMENT_PREFIXES = ("- phòng ", "- khối ", "- ban ", "- trung tâm ")


def _foreign_prefixes(name: str, group: list[str]) -> list[str]:
    """Phần đứng trước khiến cụm này thành nghề KHÁC: 'bridge ' + 'System Engineer', 'penetration ' + 'Tester'."""
    ending = f" {name.lower()}"
    return [other.lower()[: -len(name)] for others in ROLE_GROUPS if others is not group
            for other in others if other.lower().endswith(ending)]


def _foreign_suffixes(name: str, group: list[str]) -> list[str]:
    """Phần đứng sau khiến cụm này thành nghề KHÁC: 'Lập trình viên' + ' backend', 'Kiểm thử' + ' xâm nhập'."""
    start = f"{name.lower()} "
    return [other.lower()[len(name):] for others in ROLE_GROUPS if others is not group
            for other in others if other.lower().startswith(start)]


def role_pattern(text: str) -> str:
    """Regex (cú pháp Trino) khớp mọi tên gọi của nghề này và loại các nghề khác chứa tên này."""
    group = role_group(text) or []
    options = []
    for name in same_role_names(text):
        blocked = [*DEPARTMENT_PREFIXES, *_foreign_prefixes(name, group)]
        options.append("".join(f"(?<!{re.escape(p)})" for p in blocked) + whole_word_pattern(name)
                       + "".join(f"(?!{re.escape(s)})" for s in _foreign_suffixes(name, group)))
    return "|".join(options)


def python_role_pattern(text: str) -> str:
    r"""Như role_pattern nhưng theo cú pháp Python: module `re` không có \p{L} (chữ) và \p{N} (số)."""
    return (role_pattern(text).replace(r"[\p{L}\p{N}#+]", r"(?:[^\W_]|[#+])")
            .replace(r"[\p{L}\p{N}]", r"[^\W_]"))


# Cấp bậc nhận ra được từ tiêu đề, cho các nguồn không ghi cấp bậc (ITviec, phần lớn CareerViet)
LEVEL_TITLE_PATTERNS = {
    "Intern": r"\bintern(ship)?s?\b|thực tập",
    "Fresher": r"\bfreshers?\b|mới tốt nghiệp",
}
