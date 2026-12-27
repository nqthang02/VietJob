"""Chạy bot:            python -m bot
Kiểm tra truy vấn:   python -m bot --check   (không cần token Discord, chỉ cần Trino)
"""

from __future__ import annotations

import argparse
import logging
import os
import threading

from bot import queries
from bot.text import format_million, format_salary


def check() -> None:
    """Chạy thử từng truy vấn của bot và in kết quả -> xác nhận kết nối Trino + dữ liệu Gold."""
    summary = queries.overview()
    print("stats:", summary["summary"])
    for src in summary["sources"]:
        print("  ", src)
    print("top-skills:", [(r["skill_name"], r["active_jobs"]) for r in queries.top_skills(5)])
    print("skill SQL:", queries.skill_stats("sql"))
    print("salary:", [(r["job_level"], format_million(r["median_salary_vnd"])) for r in queries.salary_by_level()])
    vocab = queries.load_vocabulary()
    print(f"từ điển: {len(vocab.skills)} kỹ năng, {len(vocab.roles)} chức danh, {len(vocab.cities)} tỉnh/thành")
    title, (cities, _) = vocab.understand_title("data ennnginer"), vocab.understand_city("hcm")
    found = queries.find_jobs(title=title.value, skills=["Python", "SQL"], cities=cities)
    jobs = found.jobs
    print(f"jobs 'data ennnginer' @ hcm -> {title.value} @ {cities}: {found.total} tin, dữ liệu {found.latest}")
    for job in jobs[:5]:
        print("  ", job["title"], "|", job["company_name"], "|",
              format_salary(job["salary_min_vnd"], job["salary_max_vnd"]), "|", job["source"], "|", job["matched_skills"], job["posted_date_key"])
    print("SQL injection thử:", queries.skill_stats("x' OR '1'='1"))  # phải trả về None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Chạy thử truy vấn, không khởi động bot")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.check:
        check()
        return

    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        # Đứng chờ thay vì thoát, để Docker không khởi động lại liên tục khi chưa cấu hình
        logging.warning("Chưa có DISCORD_BOT_TOKEN trong .env -> bot không khởi động. Xem docs/setup.md.")
        threading.Event().wait()

    from bot.commands import VietJobBot  # import muộn: chế độ --check không cần thư viện discord

    VietJobBot().run(token, log_handler=None)


if __name__ == "__main__":
    main()
