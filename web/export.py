"""Xuất trang web thành file tĩnh để đưa lên GitHub Pages (miễn phí, không cần máy chủ).

Bản công khai CHỈ gồm số liệu tổng hợp: không có danh sách việc, tiêu đề hay link tin, vì đó là nội dung của
các trang tuyển dụng. Mục Tìm việc chỉ có ở bản chạy trên máy.

    python -m web.export thu-muc      ghi ra thư mục
    python -m web.export --tar        ghi file tar ra stdout (cho `docker exec`)
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import sys
import tarfile
import tempfile
from datetime import date
from pathlib import Path

from fastapi.encoders import jsonable_encoder

from bot.roles import role_group
from bot.text import strip_accents, today
from web import insights
from web.snapshot import Snapshot, load

STATIC = Path(__file__).parent / "static"
# GitHub Pages không cho đặt HTTP header, nên CSP nằm trong trang
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; img-src 'self'; "
       "connect-src 'self'; base-uri 'none'; form-action 'none'")


def slug(name: str) -> str:
    return "-".join("".join(ch if ch.isalnum() else " " for ch in strip_accents(name)).split())


def build(snapshot: Snapshot, now: date, out: Path) -> None:
    shutil.copytree(STATIC, out, dirs_exist_ok=True)
    page = (out / "index.html").read_text(encoding="utf-8")
    page = page.replace('<html lang="vi">', '<html lang="vi" data-mode="static">', 1).replace(
        '<meta charset="utf-8">', f'<meta charset="utf-8">\n  <meta http-equiv="Content-Security-Policy" content="{CSP}">', 1)
    (out / "index.html").write_text(page, encoding="utf-8")
    (out / ".nojekyll").touch()     # Pages phục vụ nguyên file, không chạy Jekyll

    names = list(insights.role_members(snapshot))
    write(out / "data/overview.json", insights.overview(snapshot, now))
    write(out / "data/system.json", insights.system(snapshot, now))
    write(out / "data/roles.json", [{"name": n, "slug": slug(n), "names": role_group(n)} for n in names])
    for name in names:
        write(out / f"data/roles/{slug(name)}.json", insights.role(snapshot, name))


def write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(jsonable_encoder(data), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Xuất trang web tĩnh, chỉ gồm số liệu tổng hợp")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("out", nargs="?", type=Path)
    target.add_argument("--tar", action="store_true")
    args = parser.parse_args()
    if args.out:
        build(load(), today(), args.out)
        return
    with tempfile.TemporaryDirectory() as folder:
        build(load(), today(), Path(folder))
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
            tar.add(folder, arcname=".")
    sys.stdout.buffer.write(buffer.getvalue())


if __name__ == "__main__":
    main()
