"""Chờ các container mà pipeline cần.

Khi mở Docker, Airflow thường bật xong trước Spark vài chục giây và chạy bù ngay lịch đã lỡ,
nên phải chờ thay vì kiểm tra một lần rồi báo lỗi.
"""

from __future__ import annotations

import logging
import subprocess
import time

log = logging.getLogger(__name__)

SERVICES = ["vietjob-minio-1", "vietjob-hive-metastore-1"]


def problem(container: str) -> str | None:
    """None nếu container đang chạy và healthy (hoặc không có healthcheck)."""
    template = "{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}"
    result = subprocess.run(["docker", "inspect", "--format", template, container],
                            capture_output=True, text=True, timeout=30)
    if result.returncode:
        return "chưa được tạo" if "No such" in result.stderr else result.stderr.strip()[:200]
    status, _, health = result.stdout.strip().partition(" ")
    if status != "running":
        return status
    return None if health in ("", "healthy") else health


def wait_for(containers: list[str], timeout: float = 300, interval: float = 5) -> None:
    deadline = time.monotonic() + timeout
    while True:
        waiting = {c: reason for c in containers if (reason := problem(c))}
        if not waiting:
            log.info("Sẵn sàng: %s", ", ".join(containers))
            return
        details = ", ".join(f"{c} ({reason})" for c, reason in waiting.items())
        if time.monotonic() >= deadline:
            raise RuntimeError(f"Sau {timeout:.0f} giây vẫn chưa sẵn sàng: {details}. "
                               "Bật bằng: docker compose --profile compute up -d")
        log.info("Đang chờ: %s", details)
        time.sleep(interval)
