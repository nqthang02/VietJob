"""Sao lưu và khôi phục toàn bộ dữ liệu VietJob ra một thư mục trên máy host.

Mỗi bản gồm: 4 database Postgres (metastore, serving, superset, airflow) + 3 bucket MinIO + manifest (kích thước, SHA-256).

Chạy được khi hệ thống đang hoạt động: Iceberg không bao giờ sửa file đã ghi, nên chỉ cần dump metastore TRƯỚC rồi
mới chép file. Mọi file mà metastore trỏ tới đều đã có mặt; file ghi thêm sau đó chỉ là file thừa, vô hại.
(Việc duy nhất xóa file là spark_jobs/maintenance.py, và nó chạy sau bước này trong cùng DAG.)

    python -m ops.backup create  /backup
    python -m ops.backup verify  /backup/vietjob-20261226-0800
    python -m ops.backup restore /backup/vietjob-20261226-0800     # xem docs/setup.md trước khi chạy

Bản sao lưu chứa mật khẩu đã băm của Airflow/Superset -> không đưa lên nơi công khai.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

from crawlers.storage import s3_client

log = logging.getLogger(__name__)
# MinIO trả header hơi khác chuẩn khi tải file lên; urllib3 in cả stack trace dù đã thành công
logging.getLogger("urllib3.connection").setLevel(logging.ERROR)
logging.getLogger("urllib3.connectionpool").setLevel(logging.ERROR)

DATABASES = ["metastore", "serving", "superset", "airflow"]   # metastore phải đứng đầu, trước khi chép MinIO
BUCKETS = ["landing", "quarantine", "lakehouse"]
PREFIX = "vietjob-"
KEEP = 4
VIETNAM = timezone(timedelta(hours=7))


class BackupError(RuntimeError):
    pass


def postgres(command: str, stdin=None, stdout=subprocess.PIPE) -> bytes:
    """Chạy lệnh trong container Postgres: luôn đúng phiên bản pg_dump, và không cần mật khẩu."""
    container = os.environ.get("POSTGRES_CONTAINER", "vietjob-postgres-1")
    result = subprocess.run(["docker", "exec", "-i", container, "sh", "-c", command],
                            stdin=stdin, stdout=stdout, stderr=subprocess.PIPE)
    if result.returncode:
        raise BackupError(f"Postgres lỗi: {result.stderr.decode(errors='replace').strip()[-500:]}")
    return result.stdout or b""


def object_keys(bucket: str) -> Iterator[str]:
    for page in s3_client().get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            yield item["Key"]


def sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


# ------------------------------------------------------------------ tạo
def dump_bucket(bucket: str, path: Path) -> int:
    count = 0
    with tarfile.open(path, "w:gz", compresslevel=3) as tar:
        for key in object_keys(bucket):
            body = s3_client().get_object(Bucket=bucket, Key=key)["Body"].read()
            entry = tarfile.TarInfo(key)
            entry.size = len(body)
            tar.addfile(entry, io.BytesIO(body))
            count += 1
    return count


def create(root: Path, keep: int = KEEP, now: datetime | None = None) -> Path:
    name = f"{PREFIX}{now or datetime.now(VIETNAM):%Y%m%d-%H%M}"
    partial, final = root / f".partial-{name}", root / name
    if final.exists():
        raise BackupError(f"Đã có bản {final}")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir(parents=True)
    try:
        for database in DATABASES:
            with (partial / f"{database}.dump").open("wb") as file:
                postgres(f'exec pg_dump -U "$POSTGRES_USER" --format=custom {database}', stdout=file)
        objects = {bucket: dump_bucket(bucket, partial / f"{bucket}.tar.gz") for bucket in BUCKETS}
        files = {p.name: {"bytes": p.stat().st_size, "sha256": sha256(p)} for p in sorted(partial.iterdir())}
        manifest = {"created_at": datetime.now(VIETNAM).isoformat(timespec="seconds"), "objects": objects, "files": files}
        (partial / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        verify(partial)
        partial.rename(final)          # chỉ mang tên chính thức khi đã đủ và đọc lại được
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    prune(root, keep)
    size = sum(f["bytes"] for f in files.values()) / 1e6
    log.info("Đã sao lưu %s: %.1f MB, %s", final, size, objects)
    return final


def prune(root: Path, keep: int) -> list[str]:
    """Giữ `keep` bản mới nhất. Chỉ đụng tới thư mục do chính công cụ này tạo (đúng tên và có manifest)."""
    mine = sorted(p for p in root.glob(f"{PREFIX}*") if p.is_dir() and (p / "manifest.json").is_file())
    old = mine[:-keep] if keep > 0 else []
    for path in old:
        shutil.rmtree(path)
        log.info("Đã xóa bản cũ %s", path.name)
    return [p.name for p in old]


# ------------------------------------------------------------------ kiểm tra
def verify(folder: Path) -> dict:
    """Đọc lại toàn bộ: đủ file, đúng SHA-256, mở được. Bản sao lưu chưa đọc thử thì chưa thể tin."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    expected = {f"{d}.dump" for d in DATABASES} | {f"{b}.tar.gz" for b in BUCKETS}
    if set(manifest["files"]) != expected:
        raise BackupError(f"Thiếu hoặc thừa file: {sorted(set(manifest['files']) ^ expected)}")
    for name, info in manifest["files"].items():
        path = folder / name
        if not path.is_file() or path.stat().st_size != info["bytes"] or sha256(path) != info["sha256"]:
            raise BackupError(f"{name} bị thiếu hoặc hỏng")
    for bucket, count in manifest["objects"].items():
        with tarfile.open(folder / f"{bucket}.tar.gz") as tar:
            if (found := sum(1 for _ in tar)) != count:
                raise BackupError(f"{bucket}: có {found} file, manifest ghi {count}")
    for database in DATABASES:
        with (folder / f"{database}.dump").open("rb") as file:
            postgres("cat > /tmp/verify.dump && pg_restore --list /tmp/verify.dump > /dev/null; s=$?; "
                     "rm -f /tmp/verify.dump; exit $s", stdin=file)
    return manifest


# ------------------------------------------------------------------ khôi phục
def restore(folder: Path, force: bool = False) -> None:
    verify(folder)
    used = [bucket for bucket in BUCKETS if next(object_keys(bucket), None)]
    if used and not force:
        raise BackupError(f"Bucket {used} đang có dữ liệu. Chỉ khôi phục vào hệ thống trống, hoặc thêm --force để ghi đè")
    for bucket in BUCKETS:
        with tarfile.open(folder / f"{bucket}.tar.gz") as tar:
            for entry in tar:
                s3_client().put_object(Bucket=bucket, Key=entry.name, Body=tar.extractfile(entry).read())
    for database in DATABASES:
        with (folder / f"{database}.dump").open("rb") as file:
            postgres(f'exec pg_restore -U "$POSTGRES_USER" --clean --if-exists --exit-on-error --single-transaction '
                     f'-d {database}', stdin=file)
        log.info("Đã khôi phục database %s", database)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["create", "verify", "restore"])
    parser.add_argument("path", type=Path)
    parser.add_argument("--keep", type=int, default=KEEP, help="Số bản giữ lại")
    parser.add_argument("--force", action="store_true", help="Khôi phục đè lên dữ liệu đang có")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        if args.command == "create":
            create(args.path, args.keep)
        elif args.command == "verify":
            print("Bản sao lưu tốt:", verify(args.path)["objects"])
        else:
            restore(args.path, args.force)
    except BackupError as exc:
        sys.exit(f"LỖI: {exc}")


if __name__ == "__main__":
    main()
