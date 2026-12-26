"""Kho crawl trên GitHub: vẫn có dữ liệu cho những ngày máy local tắt.

    GitHub Actions (hằng ngày)                 Máy local (DAG vietjob_daily)
    crawl -> kiểm tra -> nén + MÃ HÓA  ──►  Release "crawl-YYYY-MM"  ──►  tải ngày còn thiếu -> landing

Vì sao mã hóa: repo công khai, mà nội dung tin tuyển dụng thuộc về các trang nguồn -> không đăng lại công khai.
Vì sao dùng Release: không giới hạn 90 ngày như artifact, không làm phình lịch sử git như commit dữ liệu,
và máy local tải về được mà không cần token GitHub.

Chạy tay:
    python -m crawlers.archive crawl --out archive/          # việc GitHub Actions làm
    python -m crawlers.archive new-key                       # tạo khóa CRAWL_ARCHIVE_KEY
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
from cryptography.fernet import Fernet, InvalidToken

from crawlers import CRAWLERS
from crawlers.validation import validate_records

log = logging.getLogger(__name__)

KEY_ENV = "CRAWL_ARCHIVE_KEY"
REPO_ENV = "CRAWL_ARCHIVE_REPO"
LOOKBACK_DAYS = 90
# ITviec trả 403 cho máy chủ của GitHub. Tôn trọng việc chặn này, không tìm cách lách:
# nguồn này chỉ được crawl khi máy local bật.
NOT_FROM_GITHUB = {"itviec"}
VIETNAM = timezone(timedelta(hours=7))
FILE_NAME = re.compile(r"^(?P<source>[a-z0-9]+)_(?P<day>\d{4}-\d{2}-\d{2})\.json\.gz\.enc$")


class ArchiveError(RuntimeError):
    pass


def file_name(source: str, day: str) -> str:
    return f"{source}_{day}.json.gz.enc"


def release_tag(day: str) -> str:
    return f"crawl-{day[:7]}"


def pack(source: str, day: str, records: list[dict], key: str) -> bytes:
    body = json.dumps({"source": source, "crawl_date": day, "records": records}, ensure_ascii=False).encode()
    return Fernet(key).encrypt(gzip.compress(body))


def unpack(blob: bytes, key: str, source: str, day: str) -> list[dict]:
    try:
        content = json.loads(gzip.decompress(Fernet(key).decrypt(blob)))
    except InvalidToken:
        raise ArchiveError(f"{file_name(source, day)}: sai {KEY_ENV} hoặc file đã bị sửa") from None
    # Tên file nằm ngoài phần mã hóa -> đối chiếu với nội dung để không nạp nhầm ngày
    if (content["source"], content["crawl_date"]) != (source, day):
        raise ArchiveError(f"{file_name(source, day)}: nội dung lại là {content['source']} {content['crawl_date']}")
    return content["records"]


# ------------------------------------------------------------------ phía GitHub Actions
def default_sources() -> list[str]:
    return [source for source in CRAWLERS if source not in NOT_FROM_GITHUB]


def crawl_to_files(out: Path, day: str, key: str, sources: list[str]) -> list[str]:
    """Crawl từng nguồn ra file mã hóa. Một nguồn lỗi không làm mất các nguồn khác. -> danh sách lỗi."""
    out.mkdir(parents=True, exist_ok=True)
    problems = []
    for source in sources:
        try:
            records = list(CRAWLERS[source]().fetch())
            result = validate_records(source, records)
            log.info("%s: %d tin, %d sai schema", source, result.total, len(result.invalid))
            if not result.valid or result.invalid_ratio > 0.2:
                raise ArchiveError(f"{result.total} tin, {result.invalid_ratio:.0%} sai schema")
            # Lưu cả bản ghi sai schema: máy local kiểm tra lại và đưa vào quarantine như crawl thường
            (out / file_name(source, day)).write_bytes(pack(source, day, records, key))
        except Exception as exc:
            log.exception("%s: crawl lỗi", source)
            problems.append(f"{source}: {type(exc).__name__}: {exc}")
    return problems


# ------------------------------------------------------------------ phía máy local
def list_archive(repo: str, first: date, last: date) -> dict[tuple[str, str], str]:
    """{(nguồn, ngày): link tải} của mọi file trong khoảng ngày."""
    found = {}
    month = first.replace(day=1)
    while month <= last:
        url = f"https://api.github.com/repos/{repo}/releases/tags/{release_tag(month.isoformat())}"
        response = requests.get(url, headers={"Accept": "application/vnd.github+json"}, timeout=30)
        if response.status_code != 404:      # 404: tháng đó chưa có dữ liệu
            response.raise_for_status()
            for asset in response.json()["assets"]:
                match = FILE_NAME.match(asset["name"])
                if match and first.isoformat() <= match["day"] <= last.isoformat() and match["source"] in CRAWLERS:
                    found[match["source"], match["day"]] = asset["browser_download_url"]
        month = (month + timedelta(days=32)).replace(day=1)
    return found


def sync(process_date: str, on_reject: Callable[[str], object] = log.error) -> list[str]:
    """Tải các ngày còn thiếu TRƯỚC process_date vào landing.

    Trả về mọi lô từ kho chưa nạp vào Bronze/Silver, dạng "nguồn=ngày" theo thứ tự ngày; gồm cả lô đã tải
    ở lần trước nhưng nạp lỗi, nên không lô nào bị bỏ quên.

    Lô không đạt chất lượng (thiếu tin, sai schema) bị loại vĩnh viễn và báo một lần qua `on_reject`; muốn thử lại
    thì xóa file _rejected.json của ngày đó trong bucket quarantine. Lỗi mạng hoặc sai khóa thì báo lỗi để thử lại sau.
    """
    from crawlers import pipeline  # import muộn: phía GitHub Actions không cần MinIO

    key, repo = os.environ.get(KEY_ENV, "").strip(), os.environ.get(REPO_ENV, "").strip()
    if not key or not repo:
        log.info("Chưa cấu hình %s / %s -> bỏ qua kho crawl", KEY_ENV, REPO_ENV)
        return []
    last = date.fromisoformat(process_date) - timedelta(days=1)
    have = {source: pipeline.landing_days(source) for source in CRAWLERS}
    problems = []
    for (source, day), url in sorted(list_archive(repo, last - timedelta(days=LOOKBACK_DAYS), last).items(),
                                     key=lambda item: item[0][1]):
        if day in have[source] or pipeline.is_rejected(source, day):
            continue
        try:
            response = requests.get(url, timeout=60)
            response.raise_for_status()
            pipeline.store_batch(source, day, unpack(response.content, key, source, day), {"origin": "archive"})
            log.info("Đã lấy %s ngày %s từ kho", source, day)
        except pipeline.DataQualityError as exc:
            pipeline.reject(source, day, str(exc))
            on_reject(f"{source} ngày {day}: {exc}")
        except Exception as exc:
            log.exception("%s %s: không lấy được từ kho", source, day)
            problems.append(f"{source} {day}: {exc}")
    if problems:
        raise ArchiveError("Một số ngày trong kho không nạp được:\n" + "\n".join(problems[:10]))
    return pending()


def pending() -> list[str]:
    from crawlers import pipeline

    return sorted((f"{source}={day}" for source in CRAWLERS for day, manifest in pipeline.landing_manifests(source).items()
                   if manifest.get("origin") == "archive" and not manifest.get("loaded")), key=lambda b: b.split("=")[1])


def mark_loaded(batches: list[str]) -> None:
    from crawlers import pipeline

    for batch in batches:
        source, day = batch.split("=")
        pipeline.update_manifest(source, day, loaded=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    crawl = commands.add_parser("crawl")
    crawl.add_argument("--out", type=Path, required=True)
    crawl.add_argument("--date", default=datetime.now(VIETNAM).date().isoformat())
    crawl.add_argument("--source", choices=sorted(CRAWLERS), action="append")
    commands.add_parser("new-key")
    args = parser.parse_args()
    if args.command == "new-key":
        print(Fernet.generate_key().decode())
        return 0
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        sys.exit(f"Thiếu {KEY_ENV}")
    problems = crawl_to_files(args.out, date.fromisoformat(args.date).isoformat(), key, args.source or default_sources())
    for problem in problems:
        # Cú pháp ::error:: của GitHub Actions -> lý do hiện ngay ở trang tóm tắt, không phải mở log
        print(f"::error title=Crawl lỗi::{problem}" if os.environ.get("GITHUB_ACTIONS") else f"LỖI {problem}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
