"""Tin nhắn Discord khi một lượt chạy kết thúc: dữ liệu ngày nào đã xong, và đã tắt máy được chưa.

Gửi từ callback của DAG chứ không phải từ một task cuối: callback chỉ chạy sau khi Airflow đã ghi nhận lượt chạy
kết thúc, nên người dùng thấy tin rồi tắt Docker ngay cũng không làm dở lượt nào.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from datetime import date, datetime, timedelta, timezone

from alerts import AMBER, GREEN, RED, send

log = logging.getLogger(__name__)

VIETNAM = timezone(timedelta(hours=7))
DAY_STARTS_AT = 7   # giờ chạy của vietjob_daily
SOURCE_NAMES = {"vietnamworks": "VietnamWorks", "itviec": "ITviec", "careerviet": "CareerViet",
                "careerlink": "CareerLink"}
DAG_NAMES = {"vietjob_daily": "lấy dữ liệu", "vietjob_maintenance": "sao lưu và dọn dẹp"}

PUBLISHED_SQL = """
SELECT json_build_object(
  'day', s.as_of_date, 'published_at', s.published_at,
  'sources', (SELECT json_object_agg(source, json_build_array(active, fresh)) FROM (
      SELECT source, count(*) FILTER (WHERE is_active) AS active,
             count(*) FILTER (WHERE first_seen_date_key = to_char(s.as_of_date, 'YYYYMMDD')::int) AS fresh
      FROM analytics.fact_job_posting GROUP BY source) t))
FROM serving_meta.state s"""
ACTIVE_SQL = "SELECT coalesce(json_agg(DISTINCT dag_id), '[]') FROM dag_run WHERE state IN ('queued', 'running')"


def data_day(now: datetime | None = None) -> date:
    """Ngày dữ liệu hiện tại, tính từ 7h sáng đến 7h sáng hôm sau. Mở máy lúc 1h đêm vẫn là lấy cho hôm trước."""
    return ((now or datetime.now(VIETNAM)).astimezone(VIETNAM) - timedelta(hours=DAY_STARTS_AT)).date()


def query(database: str, sql: str):
    """None nếu không hỏi được: thiếu số liệu thì tin nhắn ngắn hơn, chứ không được mất tin nhắn."""
    container = os.environ.get("POSTGRES_CONTAINER", "vietjob-postgres-1")
    try:
        result = subprocess.run(["docker", "exec", "-i", container, "sh", "-c", f'psql -U "$POSTGRES_USER" -d {database} -tA'],
                                input=sql, capture_output=True, encoding="utf-8", timeout=30, check=True)
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        log.error("Không đọc được %s: %s", database, type(exc).__name__)
        return None


def run_day(context: dict) -> date | None:
    """Ngày mà lượt chạy này xử lý (cùng cách tính với PROCESS_DATE trong vietjob_daily)."""
    chosen = (context.get("params") or {}).get("process_date")
    run = context.get("dag_run")
    if chosen:
        return date.fromisoformat(str(chosen))
    return run.run_after.astimezone(VIETNAM).date() if run else None


def can_stop(day: date | None, waits_for_today: bool) -> tuple[bool, str]:
    active = query("airflow", ACTIVE_SQL)
    if active:
        names = ", ".join(DAG_NAMES.get(d, d) for d in active)
        return False, f"⏳ **Chưa nên tắt:** còn đang {names}. Chờ thêm một tin nữa."
    if waits_for_today and day and day < data_day():
        return False, "⏳ **Chưa nên tắt:** đây là lượt còn dở của ngày trước, lượt hôm nay chạy ngay sau đó."
    if active is None:
        return False, "Không kiểm tra được còn việc nào đang chạy không. Xem tại http://localhost:8081 trước khi tắt."
    return True, "👍 **Tắt VietJob được rồi.**"


def source_lines(published: dict) -> list[str]:
    return [f"- {SOURCE_NAMES.get(source, source)}: {active} tin đang tuyển, {fresh} tin mới"
            for source, (active, fresh) in sorted((published.get("sources") or {}).items())]


def daily_finished(context: dict, ok: bool = True) -> None:
    day = run_day(context)
    label = f"ngày {day:%d/%m/%Y}" if day else "mới nhất"
    published = query("serving", PUBLISHED_SQL)
    run = context.get("dag_run")
    fresh = bool(published and run and run.start_date
                 and datetime.fromisoformat(published["published_at"]) >= run.start_date)
    stop_ok, stop_text = can_stop(day, waits_for_today=not (context.get("params") or {}).get("process_date"))
    if ok:
        title, color = f"✅ Đã lấy xong dữ liệu {label}", GREEN if stop_ok else AMBER
        lines = source_lines(published) if fresh else []
    elif fresh:
        title, color = f"⚠️ Dữ liệu {label} đã lên, nhưng có bước bị lỗi", AMBER
        lines = ["Xem tin báo lỗi ngay phía trên để biết bước nào.", *source_lines(published)]
    else:
        title, color = f"❌ Chưa lấy được dữ liệu {label}", RED
        lines = ["Web và bot vẫn giữ số liệu lần trước. Xem tin báo lỗi phía trên để biết lý do."]
    send(title, "\n".join([*lines, "", stop_text]).strip(), color=color)


def daily_failed(context: dict) -> None:
    if context.get("reason") == "timed_out":
        interrupted(context)
    else:
        daily_finished(context, ok=False)


def maintenance_finished(context: dict) -> None:
    stop_ok, text = can_stop(None, waits_for_today=False)
    send("✅ Đã sao lưu và dọn dẹp xong", text, color=GREEN if stop_ok else AMBER)


def maintenance_failed(context: dict) -> None:
    if context.get("reason") == "timed_out":
        interrupted(context)
    else:
        send("❌ Sao lưu hằng tuần bị lỗi", "Dữ liệu hằng ngày không bị ảnh hưởng. Xem tin báo lỗi phía trên.\n\n"
             + can_stop(None, waits_for_today=False)[1])


def interrupted(context: dict) -> None:
    """Lượt chạy bị bỏ dở quá lâu, gần như luôn vì máy đã tắt giữa chừng."""
    run = context.get("dag_run")
    when = f" ngày {run_day(context):%d/%m/%Y}" if run else ""
    dag_id = run.dag_id if run else "vietjob_daily"
    send(f"⏹️ Đã bỏ lượt {DAG_NAMES.get(dag_id, dag_id)}{when} còn dở",
         "Lượt này chưa xong từ hôm trước, thường vì máy tắt giữa chừng. Lượt mới sẽ tự chạy theo lịch, bạn không cần làm gì.",
         color=AMBER)
