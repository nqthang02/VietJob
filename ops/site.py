"""Đưa bản web tĩnh lên GitHub Pages (nhánh gh-pages).

Trang tĩnh do container `web` xuất ra (web/export.py) và chỉ gồm số liệu tổng hợp. Không dịch vụ nào trong
Docker phải mở ra Internet: máy này chỉ đẩy file đi, không nhận kết nối nào vào.

Mỗi lần xuất bản là một commit duy nhất ghi đè nhánh gh-pages, nên repo không phình ra theo từng ngày.

    python -m ops.site              chạy trên máy, dùng tài khoản Git đã đăng nhập sẵn
    SITE_DEPLOY_TOKEN=...           chạy trong Airflow, nơi không có tài khoản Git nào
"""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)

BRANCH = "gh-pages"     # cố định: lệnh push ở đây ghi đè nhánh, không được phép trỏ vào nhánh mã nguồn
REQUIRED = ["index.html", ".nojekyll", "data/overview.json", "data/system.json", "data/roles.json"]


class SiteError(RuntimeError):
    pass


def repository() -> str:
    repo = (os.environ.get("SITE_REPO") or os.environ.get("CRAWL_ARCHIVE_REPO") or "").strip()
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
        raise SiteError("Chưa đặt SITE_REPO (dạng chủ-repo/tên-repo)")
    return repo


def export() -> bytes:
    container = os.environ.get("WEB_CONTAINER", "vietjob-web-1")
    result = subprocess.run(["docker", "exec", container, "python", "-m", "web.export", "--tar"], capture_output=True)
    if result.returncode:
        raise SiteError(f"Không xuất được trang web: {result.stderr.decode(errors='replace').strip()[-500:]}")
    return result.stdout


def unpack(archive: bytes, folder: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        tar.extractall(folder, filter="data")
    missing = [name for name in REQUIRED if not (folder / name).is_file()]
    if missing:
        raise SiteError(f"Bản xuất thiếu file: {', '.join(missing)}")


def git_env(token: str) -> dict[str, str]:
    """Token đi qua biến môi trường, không nằm trong tham số lệnh hay URL nên không lọt vào log."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if token:
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env |= {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://github.com/.extraheader",
                "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}"}
    return env


def push(folder: Path, remote: str, token: str = "") -> None:
    env = git_env(token)

    def git(*args: str) -> None:
        result = subprocess.run(["git", *args], cwd=folder, env=env, capture_output=True)
        if result.returncode:
            raise SiteError(f"git {args[0]} lỗi: {result.stderr.decode(errors='replace').strip()[-500:]}")

    git("init", "--quiet", "--initial-branch", BRANCH)
    git("config", "user.name", "VietJob")
    git("config", "user.email", "site@vietjob.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.autocrlf", "false")
    git("add", "--all")
    git("commit", "--quiet", "--message", "Cập nhật trang số liệu")
    git("push", "--quiet", "--force", remote, f"HEAD:refs/heads/{BRANCH}")


def publish() -> str:
    repo = repository()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        unpack(export(), Path(folder))
        push(Path(folder), f"https://github.com/{repo}.git", os.environ.get("SITE_DEPLOY_TOKEN", "").strip())
    owner, name = repo.split("/")
    url = f"https://{owner.lower()}.github.io/{name}/"
    log.info("Đã đưa lên %s (GitHub Pages cần khoảng một phút để cập nhật)", url)
    return url


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    publish()
