from __future__ import annotations

from pathlib import Path

import pytest

from tools.cnc_sender import runtime
from tools.cnc_sender.serial_config import SerialConfigError

REPO_ROOT = Path(__file__).parents[2]


def test_open_session_requires_a_positive_validated_baud(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened: list[tuple[str | None, int]] = []

    class _FakeSession:
        def __init__(self, journal: Path, *, repo_root: Path) -> None:
            self.journal = journal
            self.repo_root = repo_root
            self.released = False

        def open(self, port: str | None, baud: int) -> None:
            opened.append((port, baud))

        def release(self) -> None:
            self.released = True

    monkeypatch.setattr(runtime, "Session", _FakeSession)
    for baud in (0, -1):
        with (
            pytest.raises(SerialConfigError, match="positive"),
            runtime.open_session(
                tmp_path / f"{baud}.jsonl", port="fake", baud=baud, repo_root=REPO_ROOT
            ),
        ):
            pass
    assert opened == []


def test_open_session_passes_a_validated_baud_and_releases(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    opened: list[tuple[str | None, int]] = []
    released: list[bool] = []

    class _FakeSession:
        def __init__(self, journal: Path, *, repo_root: Path) -> None:
            self.repo_root = repo_root

        def open(self, port: str | None, baud: int) -> None:
            opened.append((port, baud))

        def release(self) -> None:
            released.append(True)

    monkeypatch.setattr(runtime, "Session", _FakeSession)
    with runtime.open_session(
        tmp_path / "journal.jsonl", port="fake", baud=57600, repo_root=REPO_ROOT
    ) as session:
        assert session.repo_root == REPO_ROOT
    assert opened == [("fake", 57600)]
    assert released == [True]


def test_open_session_has_no_silent_default_baud() -> None:
    with pytest.raises(TypeError):
        runtime.open_session(Path("journal.jsonl"), port="fake")  # type: ignore[call-arg]
