"""Nhận ra tin IT qua tiêu đề, cho những trang xếp lẫn tin ngành khác vào mục IT.

Mục "CNTT - Phần mềm" của CareerLink có rất nhiều tin bán hàng (kinh doanh, tư vấn phần mềm) và thiết kế cơ khí. Thà bỏ sót vài tin tiêu đề mơ hồ còn hơn để số liệu thị trường IT bị lệch.
"""

from __future__ import annotations

import re

IT_TITLE = re.compile(r"""
      \bdata\s+(engineer|engineering|analyst|analytics|analysis|scientist|science|architect|platform|warehouse)
    | (kỹ\s+sư|phân\s+tích|khoa\s+học|quản\s+trị|kiến\s+trúc)\s+dữ\s+liệu | \bbig\s+data\b
    | \b(machine\s+learning|deep\s+learning|ai\s+engineer|ai/ml|llm)\b | kỹ\s+sư\s+ai\b
    | \bbusiness\s+analyst\b | phân\s+tích\s+nghiệp\s+vụ
    | \bsoftware\b | phần\s+mềm
    | \b(back|front)[\s-]?end\b | \bfull[\s-]?stack\b | lập\s+trình\s+viên
    | \b(java|php|python|golang|web|mobile|android|ios|flutter|react|node(\.?js)?|\.?net|odoo|sap|erp|abap)\s+(developer|engineer)\b
    | \bdev(sec)?ops\b | \bsysops\b | \bcloud(ops)?\b | \bsite\s+reliability\b
    | \b(it|software|automation|manual|game)\s+(tester|test\s+engineer)\b | ^tester\b | \btester\s*\(
    | \bcyber\s?security\b | \binformation\s+security\b | an\s+ninh\s+mạng | an\s+toàn\s+thông\s+tin
    | \b(thực\s+tập\s+sinh|tts|fresher|trưởng\s+phòng|trưởng\s+nhóm|phó\s+phòng|quản\s+lý\s+dự\s+án|kỹ\s+sư|giám\s+đốc)\s+(it|cntt|công\s+nghệ\s+thông\s+tin)\b
    | (nhân|chuyên)\s+viên\s+(cntt|công\s+nghệ\s+thông\s+tin) | \bit\s+(intern|fresher|senior\s+manager|project\s+manager|pm)\b
    | \bbrse\b | kỹ\s+sư\s+cầu\s+nối | trí\s+tuệ\s+nhân\s+tạo | \bai\s+agent | lập\s+trình\s+(web|mobile|game|app|java|php)
    | \bui/ux\b | \bux/ui\b | \bdata\s+&\s+analytics\b | \bhelpdesk\b | \bqa\s+(intern|engineer|automation|tester)\b | \bfirmware\b | \bembedded\b
    | \b(it|network|system|database)\s+(admin(istrator)?|engineer|support|helpdesk|help\s+desk|manager|leader|staff|executive|officer|specialist)\b
    | quản\s+trị\s+(mạng|hệ\s+thống|cơ\s+sở\s+dữ\s+liệu) | nhân\s+viên\s+it\b | chuyên\s+viên\s+it\b
""", re.IGNORECASE | re.VERBOSE)
# Nghề khác dùng chung từ với IT: máy CNC, tự động hóa nhà máy, tài chính, bán hàng
NOT_IT_TITLE = re.compile(r"\b(plc|cnc|cam|scada|mep|hvac)\b|\bfinance\s+business\s+analyst|\b(sales?|kinh\s+doanh|bán\s+hàng)\b"
                          r"|tư\s+vấn(\s+viên)?\s+(giải\s+pháp|phần\s+mềm)"
                          r"|quality\s+system\s+engineer|\bqms\b", re.IGNORECASE)


def is_it_title(title: str | None) -> bool:
    return bool(title and IT_TITLE.search(title) and not NOT_IT_TITLE.search(title))
