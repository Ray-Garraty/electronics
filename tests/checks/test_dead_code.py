from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.checks import dead_code, gate

FIXTURES = Path(__file__).parent / "fixtures" / "dead_code"
CONFIG = (
    "[tool.vulture]\n"
    "min_confidence = 60\n"
    'paths = ["pkg"]\n'
    'ignore_decorators = ["@pytest.fixture*"]\n'
)


def _project(tmp_path: Path, fixture: str) -> Path:
    target = tmp_path / "pkg" / fixture.removesuffix(".py.txt").replace(".", "_")
    destination = target.with_suffix(".py")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text((FIXTURES / fixture).read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(CONFIG, encoding="utf-8")
    return destination


def _allowlist(tmp_path: Path, entries: list[dict[str, str]]) -> None:
    path = tmp_path / dead_code.ALLOWLIST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entries), encoding="utf-8")


def test_rejects_unused_function(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _project(tmp_path, "bad_unused.py.txt")
    assert dead_code.main(["--root", str(tmp_path)]) == 1
    output = capsys.readouterr().err
    assert "STY-009" in output
    assert "unused_helper" in output
    assert path.relative_to(tmp_path).as_posix() in output


def test_accepts_used_code_dataclass_enum_and_fixture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path, "good_live.py.txt")
    assert dead_code.main(["--root", str(tmp_path)]) == 0
    assert capsys.readouterr().err == ""


def test_allowlist_suppresses_reviewed_finding(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = _project(tmp_path, "bad_unused.py.txt")
    relative = path.relative_to(tmp_path).as_posix()
    _allowlist(
        tmp_path,
        [{"file": relative, "symbol": "unused_helper", "rule": "STY-009", "reason": "legacy"}],
    )
    assert dead_code.main(["--root", str(tmp_path)]) == 0
    assert capsys.readouterr().err == ""


def test_allowlist_requires_a_reason(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path, "good_live.py.txt")
    _allowlist(
        tmp_path,
        [
            {
                "file": "pkg/good_live.py",
                "symbol": "gone",
                "rule": "STY-009",
                "reason": "",
            }
        ],
    )
    assert dead_code.main(["--root", str(tmp_path)]) == 1
    assert "reason" in capsys.readouterr().err


def test_stale_allowlist_entry_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _project(tmp_path, "good_live.py.txt")
    _allowlist(
        tmp_path,
        [{"file": "pkg/good_live.py", "symbol": "gone", "rule": "STY-009", "reason": "legacy"}],
    )
    assert dead_code.main(["--root", str(tmp_path)]) == 1
    assert "stale allowlist entry" in capsys.readouterr().err


def test_gate_runs_sty_009(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        gate,
        "_run_check",
        lambda label, argv, root: calls.append(label),
    )
    gate._run_python_checks(gate.classify(["harness/a.py"]), tmp_path)
    assert "STY-009" in calls


def test_staged_file_filter_reports_only_selected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = _project(tmp_path, "bad_unused.py.txt")
    good = _project(tmp_path, "good_live.py.txt")
    other = tmp_path / "pkg" / "other_bad.py"
    other.write_text("def other_unused() -> int:\n    return 3\n", encoding="utf-8")
    assert dead_code.main(["--root", str(tmp_path), bad.relative_to(tmp_path).as_posix()]) == 1
    output = capsys.readouterr().err
    assert bad.name in output
    assert other.name not in output

    assert dead_code.main(["--root", str(tmp_path), good.relative_to(tmp_path).as_posix()]) == 0


def test_stale_allowlist_is_scoped_to_selected_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = _project(tmp_path, "good_live.py.txt")
    _allowlist(
        tmp_path,
        [
            {
                "file": "pkg/good_live.py",
                "symbol": "gone",
                "rule": "STY-009",
                "reason": "stale",
            }
        ],
    )
    assert dead_code.main(["--root", str(tmp_path), good.relative_to(tmp_path).as_posix()]) == 1
    assert "stale allowlist entry" in capsys.readouterr().err
    _allowlist(
        tmp_path,
        [
            {
                "file": "pkg/other.py",
                "symbol": "gone",
                "rule": "STY-009",
                "reason": "stale",
            }
        ],
    )
    assert dead_code.main(["--root", str(tmp_path), good.relative_to(tmp_path).as_posix()]) == 0
