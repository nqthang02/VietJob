"""Chạy job Spark trong container `spark` và báo lỗi kèm lý do."""

from __future__ import annotations

import subprocess
from collections import deque

from airflow.sdk import BaseOperator

from alerts import summarize_output


class SparkJobOperator(BaseOperator):
    """`docker exec <container> spark-submit spark_jobs/<job> <args>`.

    Khác BashOperator ở chỗ thông báo lỗi chứa output cuối của job, thay vì chỉ "exit code 1"
    -> đọc cảnh báo Discord là biết ngay hỏng gì.
    """

    template_fields = ("job_args",)

    def __init__(self, *, container: str, job: str, job_args: list[str], **kwargs) -> None:
        super().__init__(**kwargs)
        self.container = container
        self.job = job
        self.job_args = job_args

    def execute(self, context) -> None:
        # Truyền dạng danh sách, không qua shell: giá trị param không thể chèn thêm lệnh
        command = ["docker", "exec", self.container, "spark-submit", f"spark_jobs/{self.job}", *self.job_args]
        self.log.info("Chạy: %s", " ".join(command))
        tail: deque[str] = deque(maxlen=400)
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   encoding="utf-8", errors="replace")
        try:
            for line in process.stdout:
                self.log.info(line.rstrip())
                tail.append(line)
            process.wait()
        except BaseException:   # quá giờ hoặc bị hủy: dừng cả job trong container, không để chạy ngầm chiếm RAM
            process.kill()
            subprocess.run(["docker", "exec", self.container, "pkill", "-f", f"spark_jobs/{self.job}"], check=False)
            raise
        if process.returncode:
            raise RuntimeError(f"{self.job} lỗi (mã {process.returncode})\n{summarize_output(list(tail))}")
