"""Crawl -> validate -> ghi landing / quarantine cho một nguồn, một ngày.

Bố cục trên MinIO:
    s3://landing/{source}/dt={YYYY-MM-DD}/part-0000.jsonl      bản ghi hợp lệ (nguyên trạng)
    s3://landing/{source}/dt={YYYY-MM-DD}/_manifest.json       thống kê lần chạy
    s3://quarantine/{source}/dt={YYYY-MM-DD}/part-0000.jsonl   bản ghi sai schema + lý do

Idempotent: chạy lại cùng ngày sẽ xóa và ghi đè partition của ngày đó.
Lần crawl hỏng (rỗng, sai schema nhiều, thiếu tin bất thường) KHÔNG được thay thế dữ liệu landing đã có.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timezone

from crawlers import CRAWLERS
from crawlers.storage import delete_prefix, get_json, list_keys, put_json, put_jsonl
from crawlers.validation import ValidationResult, validate_records

log = logging.getLogger(__name__)

LANDING_BUCKET = os.environ.get("LANDING_BUCKET", "landing")
QUARANTINE_BUCKET = os.environ.get("QUARANTINE_BUCKET", "quarantine")
# Quá ngưỡng này nhiều khả năng nguồn đã đổi cấu trúc (schema drift) -> dừng pipeline để người kiểm tra.
MAX_INVALID_RATIO = float(os.environ.get("MAX_INVALID_RATIO", "0.2"))
# Số tin tụt dưới tỷ lệ này so với lần crawl tốt gần nhất -> coi là crawl thiếu. Nếu để lọt xuống Silver,
# mọi tin vắng mặt sẽ bị hiểu nhầm là đã đóng.
MIN_VOLUME_RATIO = float(os.environ.get("MIN_VOLUME_RATIO", "0.5"))


class DataQualityError(RuntimeError):
    pass


def landing_keys(source: str) -> dict[str, str]:
    """{ngày: khóa manifest}. Có manifest nghĩa là lô ngày đó đã ghi trọn vẹn."""
    return {key.split("/dt=")[1].split("/")[0]: key for key in list_keys(LANDING_BUCKET, f"{source}/dt=")
            if key.endswith("/_manifest.json")}


def landing_days(source: str) -> set[str]:
    return set(landing_keys(source))


def landing_manifests(source: str) -> dict[str, dict]:
    return {day: get_json(LANDING_BUCKET, key) for day, key in landing_keys(source).items()}


def update_manifest(source: str, crawl_date: str, **changes) -> None:
    key = f"{source}/dt={crawl_date}/_manifest.json"
    put_json(LANDING_BUCKET, key, {**get_json(LANDING_BUCKET, key), **changes})


def reject(source: str, crawl_date: str, reason: str) -> None:
    put_json(QUARANTINE_BUCKET, f"{source}/dt={crawl_date}/_rejected.json", {"reason": reason})


def is_rejected(source: str, crawl_date: str) -> bool:
    return bool(list_keys(QUARANTINE_BUCKET, f"{source}/dt={crawl_date}/_rejected.json"))


def previous_volume(source: str, crawl_date: str) -> tuple[str, int] | None:
    """(ngày, số tin hợp lệ) của lần crawl thành công gần nhất TRƯỚC ngày này; None nếu chưa có."""
    keys = {day: key for day, key in landing_keys(source).items() if day < crawl_date}
    if not keys:
        return None
    day = max(keys)
    return day, int(get_json(LANDING_BUCKET, keys[day])["valid"])


def check_batch(source: str, crawl_date: str, result: ValidationResult, allow_volume_drop: bool) -> None:
    if result.total == 0:
        raise DataQualityError(f"{source}: không lấy được bản ghi nào")
    if result.invalid_ratio > MAX_INVALID_RATIO:
        raise DataQualityError(
            f"{source}: {result.invalid_ratio:.1%} bản ghi sai schema (> {MAX_INVALID_RATIO:.0%}). "
            f"Xem s3://{QUARANTINE_BUCKET}/{source}/dt={crawl_date}/"
        )
    previous = previous_volume(source, crawl_date)
    if previous and len(result.valid) < previous[1] * MIN_VOLUME_RATIO:
        message = f"{source}: chỉ có {len(result.valid)} tin, lần crawl {previous[0]} có {previous[1]} tin"
        if not allow_volume_drop:
            raise DataQualityError(f"{message}. Nếu đúng là nguồn giảm tin, chạy lại DAG với allow_volume_drop = true")
        log.warning("%s (được cho phép)", message)


def store_batch(source: str, crawl_date: str, records: list[dict], extra: dict,
                allow_volume_drop: bool = False) -> dict:
    """Kiểm tra một lô bản ghi thô rồi ghi landing / quarantine. Dùng cho cả crawl trực tiếp lẫn lô lấy từ kho."""
    result = validate_records(source, records)

    # Quarantine ghi trước khi kiểm tra để có dữ liệu mà điều tra khi lỗi
    prefix = f"{source}/dt={crawl_date}/"
    delete_prefix(QUARANTINE_BUCKET, prefix)
    if result.invalid:
        put_jsonl(QUARANTINE_BUCKET, prefix + "part-0000.jsonl", result.invalid)

    # Landing chỉ bị thay khi lô mới đạt yêu cầu: crawl lại bị lỗi không làm mất dữ liệu tốt đã có trong ngày
    check_batch(source, crawl_date, result, allow_volume_drop)
    delete_prefix(LANDING_BUCKET, prefix)
    put_jsonl(LANDING_BUCKET, prefix + "part-0000.jsonl", result.valid)

    stats = {
        "source": source,
        "crawl_date": crawl_date,
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "total": result.total,
        "valid": len(result.valid),
        "invalid": len(result.invalid),
        "invalid_ratio": round(result.invalid_ratio, 4),
        **extra,
    }
    put_json(LANDING_BUCKET, prefix + "_manifest.json", stats)
    log.info("Crawl stats: %s", stats)
    return stats


def run(source: str, crawl_date: str, allow_volume_drop: bool = False) -> dict:
    date.fromisoformat(crawl_date)  # kiểm tra định dạng YYYY-MM-DD
    if source not in CRAWLERS:
        raise ValueError(f"Nguồn không hỗ trợ: {source}. Có: {sorted(CRAWLERS)}")
    crawler = CRAWLERS[source]()
    started_at = datetime.now(timezone.utc)
    records = list(crawler.fetch())
    extra = {"origin": "crawl", "started_at": started_at.isoformat(), "http_requests": crawler.requests_made}
    return store_batch(source, crawl_date, records, extra, allow_volume_drop)
