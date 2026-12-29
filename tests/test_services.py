"""Chờ dịch vụ khi máy vừa bật, với docker và đồng hồ giả."""

from types import SimpleNamespace

import pytest

from dags import services


@pytest.fixture
def docker(monkeypatch):
    """states[container] = danh sách trạng thái lần lượt theo từng lần hỏi (giữ trạng thái cuối)."""
    world = SimpleNamespace(states={}, clock=0.0)

    def run(command, **_):
        states = world.states.get(command[-1])
        if not states:
            return SimpleNamespace(returncode=1, stdout="", stderr="Error: No such object")
        return SimpleNamespace(returncode=0, stdout=(states.pop(0) if len(states) > 1 else states[0]) + "\n", stderr="")
    monkeypatch.setattr(services.subprocess, "run", run)
    monkeypatch.setattr(services.time, "monotonic", lambda: world.clock)
    monkeypatch.setattr(services.time, "sleep", lambda s: setattr(world, "clock", world.clock + s))
    return world


def test_waits_for_slow_start(docker):
    docker.states = {"spark": ["exited", "exited", "running "], "hms": ["running starting", "running healthy"]}
    services.wait_for(["spark", "hms"])
    assert docker.clock == 10


def test_ready_services_do_not_wait(docker):
    docker.states = {"spark": ["running "], "hms": ["running healthy"]}
    services.wait_for(["spark", "hms"])
    assert docker.clock == 0


def test_gives_up_with_a_clear_reason(docker):
    docker.states = {"spark": ["exited"], "hms": ["running unhealthy"]}
    with pytest.raises(RuntimeError, match=r"spark \(exited\), hms \(unhealthy\), minio \(chưa được tạo\)"):
        services.wait_for(["spark", "hms", "minio"], timeout=30)
    assert docker.clock == 30
