"""Sao lưu -> kiểm tra -> khôi phục, với Postgres và MinIO giả."""

import io
import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from ops import backup


class FakeS3:
    def __init__(self):
        self.data = {bucket: {} for bucket in backup.BUCKETS}

    def get_paginator(self, _):
        return SimpleNamespace(paginate=lambda Bucket: [{"Contents": [{"Key": k} for k in sorted(self.data[Bucket])]}, {}])

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.data[Bucket][Key])}

    def put_object(self, Bucket, Key, Body):
        self.data[Bucket][Key] = Body


@pytest.fixture
def world(monkeypatch):
    s3 = FakeS3()
    s3.data["landing"]["itviec/dt=2026-12-26/part-0000.jsonl"] = "{\"title\": \"Kỹ sư\"}".encode()
    s3.data["lakehouse"].update({"warehouse/silver.db/a.parquet": b"PAR1" * 1000, "warehouse/empty": b""})
    state = SimpleNamespace(s3=s3, databases={d: f"dump {d}".encode() for d in backup.DATABASES}, order=[], fail=None)
    monkeypatch.setattr(backup, "s3_client", lambda: s3)
    real_dump = backup.dump_bucket
    monkeypatch.setattr(backup, "dump_bucket", lambda b, p: state.order.append(b) or real_dump(b, p))

    def postgres(command, stdin=None, stdout=None):
        name = command.split()[-1]
        if "pg_dump" in command:
            state.order.append(name)
            if state.fail == name:
                raise backup.BackupError("hết dung lượng")
            stdout.write(state.databases[name])
        elif "--list" in command:
            assert stdin.read().startswith(b"dump ")
        else:
            state.databases[name] = stdin.read()
    monkeypatch.setattr(backup, "postgres", postgres)
    return state


def at(day):
    return datetime(2026, 12, day, 9, 0)


def test_restore_gives_back_exactly_what_was_saved(world, tmp_path):
    folder = backup.create(tmp_path, now=at(1))
    assert folder.name == "vietjob-20261201-0900"
    saved = ({b: dict(v) for b, v in world.s3.data.items()}, dict(world.databases))
    world.s3.data = {bucket: {} for bucket in backup.BUCKETS}
    world.databases = {}
    backup.restore(folder)
    assert (world.s3.data, world.databases) == saved


def test_metastore_is_dumped_before_files(world, tmp_path):
    backup.create(tmp_path, now=at(1))
    assert world.order[0] == "metastore" and world.order.index("metastore") < world.order.index("lakehouse")


def test_failed_backup_leaves_nothing_behind(world, tmp_path):
    world.fail = "superset"
    with pytest.raises(backup.BackupError, match="hết dung lượng"):
        backup.create(tmp_path, now=at(1))
    assert list(tmp_path.iterdir()) == []


def test_damage_is_detected(world, tmp_path):
    folder = backup.create(tmp_path, now=at(1))
    target = folder / "lakehouse.tar.gz"
    good = target.read_bytes()
    target.write_bytes(good[:-1] + bytes([good[-1] ^ 1]))
    with pytest.raises(backup.BackupError, match="lakehouse.tar.gz bị thiếu hoặc hỏng"):
        backup.verify(folder)
    target.write_bytes(good)
    manifest = json.loads((folder / "manifest.json").read_text())
    del manifest["files"]["landing.tar.gz"]
    (folder / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(backup.BackupError, match="landing.tar.gz"):
        backup.verify(folder)


def test_restore_refuses_to_overwrite_live_data(world, tmp_path):
    folder = backup.create(tmp_path, now=at(1))
    with pytest.raises(backup.BackupError, match="đang có dữ liệu"):
        backup.restore(folder)
    backup.restore(folder, force=True)


def test_only_own_old_backups_are_removed(world, tmp_path):
    (tmp_path / "vietjob-anh-chup").mkdir()          # thư mục của người dùng, trùng tiền tố
    (tmp_path / "ghi-chu.txt").write_text("giữ lại", encoding="utf-8")
    for day in range(1, 7):
        backup.create(tmp_path, keep=4, now=at(day))
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "ghi-chu.txt", *(f"vietjob-2026120{d}-0900" for d in range(3, 7)), "vietjob-anh-chup"]
