"""Báo lỗi pipeline vào một kênh Discord qua webhook.

Dùng webhook thay vì bot: vẫn báo được khi bot hoặc Trino đang tắt, và gửi vào kênh riêng của người vận hành.
Gửi thông báo lỗi thì chỉ ghi log, không bao giờ làm hỏng thêm pipeline.
"""

from __future__ import annotations

import logging
import os
import re

import requests

log = logging.getLogger(__name__)

WEBHOOK_ENV = "DISCORD_ALERT_WEBHOOK_URL"
RED = 0xC53030


def send(title: str, description: str, url: str | None = None) -> bool:
    webhook = os.environ.get(WEBHOOK_ENV, "").strip()
    if not webhook:
        log.warning("Chưa đặt %s -> bỏ qua thông báo: %s", WEBHOOK_ENV, title)
        return False
    embed = {"title": title[:250], "description": description[:2000], "color": RED}
    if url:
        embed["url"] = url
    try:
        response = requests.post(webhook, timeout=10, json={
            "username": "VietJob pipeline", "embeds": [embed],
            "allowed_mentions": {"parse": []},  # nội dung lỗi có thể chứa @everyone
        })
    except requests.RequestException as exc:
        # Không in exc: thông báo lỗi của requests chứa cả URL webhook, mà URL này là bí mật
        log.error("Không gửi được thông báo Discord: %s", type(exc).__name__)
        return False
    if not response.ok:
        log.error("Discord từ chối thông báo: HTTP %s", response.status_code)
    return response.ok


def summarize_output(lines: list[str], limit: int = 12) -> str:
    """Vài dòng cuối có ý nghĩa trong output của một job Spark (bỏ log Spark và stack trace)."""
    noise = re.compile(r"^\s*$|^\s+at |^\s+File |^\d\d/\d\d/\d\d \d\d:|^Traceback|^\s*\.\.\. \d+ more|log level|setLogLevel")
    return "\n".join([line.rstrip()[:300] for line in lines if not noise.search(line)][-limit:])


def task_failed(context: dict) -> None:
    """on_failure_callback của task: chỉ chạy khi đã hết số lần thử lại, nên không báo lỗi thoáng qua."""
    ti = context["ti"]
    error = str(context.get("exception") or "không rõ").strip()
    send(
        title=f"❌ {ti.task_id} bị lỗi",
        description=f"**DAG:** {ti.dag_id}\n**Run:** {ti.run_id}\n**Số lần đã thử:** {ti.try_number}\n"
                    f"```\n{error[:1000].replace('```', '')}\n```",
        url=getattr(ti, "log_url", None),
    )


def run_failed(context: dict) -> None:
    """on_failure_callback của DAG: chỉ báo run bị treo quá giờ. Lỗi thường đã có task_failed báo rồi."""
    if context.get("reason") == "timed_out":
        run = context["dag_run"]
        send(title=f"⏱️ {run.dag_id} chạy quá giờ và đã bị dừng", description=f"**Run:** {run.run_id}")
