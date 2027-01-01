from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from harness.common.hashing import sha256_file
from tools.cnc_sender.gui.job_tools import (
    GeneratedIsolation,
    JobToolError,
    default_tool_id,
    generate_board_nc,
    generate_isolation_job,
    has_approved_routing,
    isolation_side,
    list_isolation_tools,
    outline_tool_kind,
    supports_height_map,
)


def _write_inventory(repo: Path, text: str) -> None:
    path = repo / "lib" / "machine" / "test" / "inventory.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")


def _board(repo: Path, board_id: str = "alpha", *, machine: str = "test") -> Path:
    board = repo / "boards" / board_id
    board.mkdir(parents=True)
    (board / "board.yaml").write_text(f"machine: {machine}\n", encoding="utf-8")
    return board


_INVENTORY = """\
mills:
  - id: vbit_60_0.1
    type: V-bit
    angle_deg: 60
    tip_mm: 0.1
    use: isolation
    default: true
  - id: vbit_30_0.1
    type: V-bit
    angle_deg: 30
    tip_mm: 0.1
    use: isolation
  - id: corn_0.8
    type: endmill
    diameter_mm: 0.8
    use: outline
drills:
  - diameter_mm: 0.8
"""


def test_lists_only_isolation_vbits_in_inventory_order(tmp_path: Path) -> None:
    _board(tmp_path)
    _write_inventory(tmp_path, _INVENTORY)
    tools = list_isolation_tools(tmp_path, "alpha")
    assert [tool.id for tool in tools] == ["vbit_60_0.1", "vbit_30_0.1"]
    assert tools[0].label == "60° · 0.1 мм"
    assert tools[0].is_default
    assert not tools[1].is_default
    assert default_tool_id(tools) == "vbit_60_0.1"


def test_single_isolation_tool_is_the_default(tmp_path: Path) -> None:
    _board(tmp_path)
    _write_inventory(
        tmp_path,
        _INVENTORY.replace("    default: true\n", "").replace(
            "  - id: vbit_30_0.1\n"
            "    type: V-bit\n"
            "    angle_deg: 30\n"
            "    tip_mm: 0.1\n"
            "    use: isolation\n",
            "",
        ),
    )
    tools = list_isolation_tools(tmp_path, "alpha")
    assert [tool.id for tool in tools] == ["vbit_60_0.1"]
    assert default_tool_id(tools) == "vbit_60_0.1"


def test_multiple_tools_without_default_have_no_default(tmp_path: Path) -> None:
    _board(tmp_path)
    _write_inventory(tmp_path, _INVENTORY.replace("    default: true\n", ""))
    tools = list_isolation_tools(tmp_path, "alpha")
    assert default_tool_id(tools) is None


@pytest.mark.parametrize(
    ("board_id", "machine"),
    [("missing", "test"), ("alpha", "missing"), ("../alpha", "test")],
)
def test_missing_board_machine_or_bad_id_lists_nothing(
    tmp_path: Path, board_id: str, machine: str
) -> None:
    _board(tmp_path, machine=machine)
    _write_inventory(tmp_path, _INVENTORY)
    assert list_isolation_tools(tmp_path, board_id) == ()


def test_missing_or_malformed_inventory_lists_nothing(tmp_path: Path) -> None:
    _board(tmp_path)
    assert list_isolation_tools(tmp_path, "alpha") == ()
    _write_inventory(tmp_path, "mills: not-a-list\n")
    assert list_isolation_tools(tmp_path, "alpha") == ()


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("01_isolation_top.nc", "top"),
        ("02_isolation_back.nc", "back"),
        ("isolation.nc", "top"),
        ("01_drill.nc", None),
        ("07_outline.nc", None),
    ],
)
def test_isolation_side(name: str, expected: str | None) -> None:
    assert isolation_side(Path(name)) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("01_isolation_top.nc", True),
        ("02_isolation_back.nc", True),
        ("02_drill_3.nc", False),
        ("08_outline.nc", False),
    ],
)
def test_supports_height_map(name: str, expected: bool) -> None:
    assert supports_height_map(Path(name)) is expected


def _run_result(stdout: str = "", stderr: str = "", returncode: int = 0) -> Any:
    return subprocess.CompletedProcess(["cmd"], returncode, stdout, stderr)


def _write_g5_approval(board: Path, pcbs_sha: str, *, approved: bool = True) -> None:
    path = board / "spec" / "decisions.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "```yaml\n"
        "gate: G5\n"
        f"approved: {str(approved).lower()}\n"
        "date: 2026-01-01\n"
        "actor: operator\n"
        "rationale: test approval\n"
        f"board_sha256: {pcbs_sha}\n"
        "```\n",
        encoding="utf-8",
    )


def test_has_approved_routing_matches_g5_and_current_board(tmp_path: Path) -> None:
    board = _board(tmp_path)
    pcb = board / "design" / "board.kicad_pcb"
    pcb.parent.mkdir(parents=True)
    pcb.write_text("v1\n", encoding="utf-8")
    assert not has_approved_routing(tmp_path, "alpha")
    _write_g5_approval(board, sha256_file(pcb))
    assert has_approved_routing(tmp_path, "alpha")
    pcb.write_text("v2\n", encoding="utf-8")
    assert not has_approved_routing(tmp_path, "alpha")


def test_has_approved_routing_rejects_unapproved_and_malformed(tmp_path: Path) -> None:
    board = _board(tmp_path)
    pcb = board / "design" / "board.kicad_pcb"
    pcb.parent.mkdir(parents=True)
    pcb.write_text("v1\n", encoding="utf-8")
    _write_g5_approval(board, sha256_file(pcb), approved=False)
    assert not has_approved_routing(tmp_path, "alpha")
    (board / "spec" / "decisions.md").write_text("```yaml\nnot: [valid\n```\n", encoding="utf-8")
    assert not has_approved_routing(tmp_path, "alpha")


def test_generate_board_nc_invokes_gcode_cli_and_returns_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = _board(tmp_path)
    gcode = board / "gcode"
    gcode.mkdir()
    expected = gcode / "01_isolation_top.nc"
    expected.write_text("G0\n", encoding="utf-8")
    calls: list[tuple[list[str], Path]] = []

    def fake_run(command: list[str], **kwargs: Any) -> Any:
        calls.append((command, kwargs["cwd"]))
        return _run_result(stdout="PASS: G7\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    files = generate_board_nc(tmp_path, "alpha")
    assert files == (expected.resolve(),)
    command, cwd = calls[0]
    assert command[1:4] == ["-m", "harness.cli.main", "gcode"]
    assert command[4:6] == ["--board", "alpha"]
    assert "--reason" in command
    assert cwd == tmp_path.resolve()


def test_generate_board_nc_requires_generated_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _board(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: _run_result(stdout="PASS\n"))
    with pytest.raises(JobToolError, match="не создал"):
        generate_board_nc(tmp_path, "alpha")


def test_generate_board_nc_surfaces_cli_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _board(tmp_path)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _run_result(stderr="FAIL: G7\n", returncode=1),
    )
    with pytest.raises(JobToolError, match="G7"):
        generate_board_nc(tmp_path, "alpha")


def test_generate_invokes_harness_cli_and_resolves_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    board = _board(tmp_path)
    top = board / "output" / "jobs" / "vbit_alt" / "isolation_top.nc"
    back = board / "output" / "jobs" / "vbit_alt" / "isolation_back.nc"
    top.parent.mkdir(parents=True)
    top.write_text("G0\n", encoding="utf-8")
    back.write_text("G0\n", encoding="utf-8")
    calls: list[tuple[list[str], Path]] = []

    def fake_run(command: list[str], **kwargs: Any) -> Any:
        calls.append((command, kwargs["cwd"]))
        return _run_result(
            json.dumps(
                {
                    "board": "alpha",
                    "tool": "vbit_alt",
                    "effective_diameter_mm": 0.1643,
                    "isolation_top": top.relative_to(tmp_path).as_posix(),
                    "isolation_back": back.relative_to(tmp_path).as_posix(),
                }
            )
        )

    monkeypatch.setattr(subprocess, "run", fake_run)
    result = generate_isolation_job(tmp_path, "alpha", "vbit_alt")
    assert calls[0][0][1:6] == ["-m", "harness.cli.main", "job-nc", "--board", "alpha"]
    assert calls[0][0][6:] == ["--tool", "vbit_alt"]
    assert calls[0][1] == tmp_path.resolve()
    assert result == GeneratedIsolation(
        board_id="alpha",
        tool_id="vbit_alt",
        effective_diameter_mm=0.1643,
        top_path=top.resolve(),
        back_path=back.resolve(),
    )


def test_generate_surfaces_cli_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _run_result(stderr="FAIL: no tool\n", returncode=1),
    )
    with pytest.raises(JobToolError, match="no tool"):
        generate_isolation_job(tmp_path, "alpha", "vbit_alt")


def test_generate_rejects_bad_payload_and_missing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: _run_result(stdout="not json"))
    with pytest.raises(JobToolError, match="JSON"):
        generate_isolation_job(tmp_path, "alpha", "vbit_alt")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: _run_result(
            stdout=json.dumps(
                {
                    "board": "alpha",
                    "tool": "vbit_alt",
                    "effective_diameter_mm": 0.2,
                    "isolation_top": "missing.nc",
                    "isolation_back": None,
                }
            )
        ),
    )
    with pytest.raises(JobToolError, match="не найден"):
        generate_isolation_job(tmp_path, "alpha", "vbit_alt")


@pytest.mark.parametrize(("board_id", "tool_id"), [("../bad", "vbit"), ("alpha", "../bad")])
def test_generate_rejects_invalid_ids(tmp_path: Path, board_id: str, tool_id: str) -> None:
    with pytest.raises(JobToolError):
        generate_isolation_job(tmp_path, board_id, tool_id)


def test_outline_tool_kind_matches_outline_endmill_by_diameter(tmp_path: Path) -> None:
    _board(tmp_path)
    _write_inventory(tmp_path, _INVENTORY)
    assert outline_tool_kind(tmp_path, "alpha", 0.8) == "endmill"
    assert outline_tool_kind(tmp_path, "alpha", 2.0) is None
    assert outline_tool_kind(tmp_path, "missing", 0.8) is None
