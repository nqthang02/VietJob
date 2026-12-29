"""Xuất bản trang tĩnh: chỉ ghi vào gh-pages, không để lộ token, không đẩy bản xuất hỏng."""

import io
import subprocess
import tarfile

import pytest

from ops import site


def archive(files: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buffer.getvalue()


def git(folder, *args) -> str:
    return subprocess.run(["git", *args], cwd=folder, check=True, capture_output=True, encoding="utf-8").stdout.strip()


@pytest.fixture
def remote(tmp_path):
    folder = tmp_path / "remote.git"
    folder.mkdir()
    git(folder, "init", "--quiet", "--bare")
    return folder


def publish_version(tmp_path, remote, text):
    folder = tmp_path / text
    folder.mkdir()
    site.unpack(archive({**dict.fromkeys(site.REQUIRED, "{}"), "index.html": text}), folder)
    site.push(folder, str(remote))


def test_each_publish_replaces_the_branch_with_one_commit(tmp_path, remote):
    publish_version(tmp_path, remote, "cu")
    publish_version(tmp_path, remote, "moi")
    assert git(remote, "for-each-ref", "--format=%(refname)") == "refs/heads/gh-pages"
    assert git(remote, "rev-list", "--count", "gh-pages") == "1"
    assert git(remote, "show", "gh-pages:index.html") == "moi"


def test_commit_does_not_carry_the_owners_identity(tmp_path, remote):
    publish_version(tmp_path, remote, "x")
    assert git(remote, "log", "-1", "--format=%an %ae %cn %ce", "gh-pages") == "VietJob site@vietjob.invalid VietJob site@vietjob.invalid"


def test_incomplete_export_is_rejected(tmp_path):
    with pytest.raises(site.SiteError, match="data/overview.json"):
        site.unpack(archive({"index.html": "x"}), tmp_path)


def test_export_cannot_write_outside_its_folder(tmp_path):
    with pytest.raises(tarfile.TarError):
        site.unpack(archive({"../ngoai.txt": "x"}), tmp_path / "trong")


def test_token_never_reaches_command_line_or_error(tmp_path, monkeypatch):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs["env"]))
        return subprocess.CompletedProcess(args, int(args[1] == "push"), b"", b"bi tu choi")

    monkeypatch.setattr(site.subprocess, "run", run)
    with pytest.raises(site.SiteError) as error:
        site.push(tmp_path, "https://github.com/a/b.git", "bi-mat-123")
    assert "bi-mat-123" not in str(error.value) and all("bi-mat-123" not in " ".join(args) for args, _ in calls)
    assert calls[-1][1]["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"


@pytest.mark.parametrize("value", ["", "khong-co-chu", "a/b/c", "--force/x y"])
def test_bad_repository_name_is_rejected(monkeypatch, value):
    monkeypatch.setenv("SITE_REPO", value)
    monkeypatch.delenv("CRAWL_ARCHIVE_REPO", raising=False)
    with pytest.raises(site.SiteError):
        site.repository()
