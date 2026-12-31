from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender.gui import __main__ as gui_main
from tools.cnc_sender.gui.single_instance import (
    InstanceLockError,
    instance_lock_path,
    single_instance_lock,
)


def test_single_instance_lock_rejects_second_acquisition_and_releases(tmp_path: Path) -> None:
    lock = tmp_path / "gui.instance.lock"
    with (
        single_instance_lock(lock),
        pytest.raises(InstanceLockError, match="already running"),
    ):
        assert lock.read_text(encoding="utf-8").strip()
        with single_instance_lock(lock):
            pass
    with single_instance_lock(lock):
        pass


def test_main_refuses_to_start_when_instance_lock_is_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    lock = tmp_path / "gui.instance.lock"
    monkeypatch.setenv("PCB_SENDER_GUI_INSTANCE_LOCK", str(lock))
    assert instance_lock_path() == lock
    with single_instance_lock(lock):
        assert gui_main.main([]) == 1
    assert "already running" in capsys.readouterr().err
