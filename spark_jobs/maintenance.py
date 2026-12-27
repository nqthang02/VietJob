"""Bảo trì bảng Iceberg hằng tuần.

Mỗi lần ghi, Iceberg tạo file mới và giữ file cũ để time travel. Không dọn thì kho phình mãi và truy vấn chậm dần.
1. rewrite_data_files   gộp nhiều file nhỏ thành ít file lớn.
2. expire_snapshots     bỏ snapshot cũ và file chỉ snapshot đó dùng. Luôn giữ KEEP_SNAPSHOTS bản gần nhất.
3. remove_orphan_files  xóa file không thuộc snapshot nào (job chết giữa chừng để lại). Chỉ xóa file quá 3 ngày,
                        để không đụng file của job đang chạy.
Dữ liệu hiện tại của bảng không đổi; job tự kiểm tra lại số dòng sau khi dọn.

Chạy: spark-submit spark_jobs/maintenance.py --keep-days 14
"""

import argparse
from datetime import datetime, timedelta

from spark_jobs.common.spark import get_spark

NAMESPACES = ["bronze", "silver", "gold", "quality"]
KEEP_SNAPSHOTS = 5
MIN_FILES_TO_COMPACT = 5


def measure(spark, table: str) -> dict[str, int]:
    """Số liệu của MỌI file mà các snapshot còn giữ, không chỉ snapshot hiện tại."""
    files = spark.sql(
        f"SELECT count(*) AS n, coalesce(sum(file_size_in_bytes), 0) AS bytes FROM "
        f"(SELECT DISTINCT file_path, file_size_in_bytes FROM {table}.all_data_files)").first()
    return {"rows": spark.table(table).count(), "files": files["n"], "kb": files["bytes"] // 1024,
            "snapshots": spark.table(f"{table}.snapshots").count()}


def maintain(spark, table: str, expire_before: datetime, remove_orphans: bool = True) -> tuple[dict, dict]:
    before = measure(spark, table)
    spark.sql(f"CALL lakehouse.system.rewrite_data_files(table => '{table}', "
              f"options => map('min-input-files', '{MIN_FILES_TO_COMPACT}'))")
    spark.sql(f"CALL lakehouse.system.expire_snapshots(table => '{table}', "
              f"older_than => TIMESTAMP '{expire_before:%Y-%m-%d %H:%M:%S}', retain_last => {KEEP_SNAPSHOTS})")
    if remove_orphans:
        spark.sql(f"CALL lakehouse.system.remove_orphan_files(table => '{table}')")
    spark.catalog.refreshTable(table)
    after = measure(spark, table)
    if after["rows"] != before["rows"]:
        raise SystemExit(f"[maintenance] {table}: số dòng đổi từ {before['rows']} thành {after['rows']}")
    return before, after


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-days", type=int, default=14, help="Giữ snapshot trong bao nhiêu ngày để time travel")
    args = parser.parse_args()
    spark = get_spark("iceberg-maintenance")
    expire_before = datetime.now() - timedelta(days=args.keep_days)
    existing = {row["namespace"] for row in spark.sql("SHOW NAMESPACES").collect()}
    for namespace in (n for n in NAMESPACES if n in existing):
        for row in spark.sql(f"SHOW TABLES IN {namespace}").collect():
            table = f"{namespace}.{row['tableName']}"
            before, after = maintain(spark, table, expire_before)
            print(f"[maintenance] {table}: {before['rows']} dòng | snapshot {before['snapshots']} -> {after['snapshots']}"
                  f" | file {before['files']} -> {after['files']} | {before['kb']} -> {after['kb']} KB")
    spark.stop()


if __name__ == "__main__":
    main()
