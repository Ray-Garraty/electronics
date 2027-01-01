from __future__ import annotations

from pathlib import Path

import pytest

from firmware.grbl_cnc3020 import firmware_flash as tool
from firmware.grbl_cnc3020.grbl_build import BuildResult


def _result(tmp_path: Path, *, build_id: str = "abc12345") -> BuildResult:
    return BuildResult(
        hex_path=tmp_path / "grbl.hex",
        bin_path=tmp_path / "grbl.bin",
        version=f"1.1f.{build_id}",
        build_id=build_id,
        patched=True,
        patches_count=9,
        hex_sha256="hexdigest",
        bin_sha256="bindigest",
        bin_bytes=30698,
        bootloader_start=30720,
    )


def _free(_port: str) -> None:
    return None


def _info(version: str) -> list[str]:
    return [f"[VER:{version}:]", "[OPT:V,15,128]", "ok"]


def test_parse_version_handles_legacy_and_build_id_lines() -> None:
    assert tool.parse_version(["[VER:1.1f.20170801:]"]) == "1.1f.20170801"
    assert tool.parse_version(["[VER:1.1f.abc12345:]"]) == "1.1f.abc12345"
    assert tool.parse_version(["[VER:1.1f.abc12345:build info]"]) == "1.1f.abc12345"
    assert tool.parse_version(["[OPT:V,15,128]"]) is None


def test_freshness_compares_the_embedded_build_id() -> None:
    assert tool.freshness("1.1f.abc12345", "1.1f.abc12345") == "CURRENT"
    assert tool.freshness("1.1f.20170801", "1.1f.abc12345") == "OUTDATED"
    assert tool.freshness(None, "1.1f.abc12345") == "UNKNOWN"


def test_check_reports_current_firmware(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")
    monkeypatch.setattr(tool, "expected_version", lambda: ("abc12345", "1.1f.abc12345"))
    monkeypatch.setattr(tool, "ensure_port_free", _free)
    monkeypatch.setattr(tool, "_serial_baud", lambda: 115200)
    monkeypatch.setattr(tool, "read_firmware_info", lambda port, baud: _info("1.1f.abc12345"))

    code = tool.run_check("/dev/fake")

    assert code == 0
    assert "FIRMWARE: CURRENT version=1.1f.abc12345" in capsys.readouterr().out


def test_check_reports_outdated_firmware(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")
    monkeypatch.setattr(tool, "expected_version", lambda: ("abc12345", "1.1f.abc12345"))
    monkeypatch.setattr(tool, "ensure_port_free", _free)
    monkeypatch.setattr(tool, "_serial_baud", lambda: 115200)
    monkeypatch.setattr(tool, "read_firmware_info", lambda port, baud: _info("1.1f.20170801"))

    code = tool.run_check("/dev/fake")

    assert code == 3
    out = capsys.readouterr().out
    assert "FIRMWARE: OUTDATED machine=1.1f.20170801 latest=1.1f.abc12345" in out


def test_check_refuses_a_busy_port(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")
    monkeypatch.setattr(tool, "expected_version", lambda: ("abc12345", "1.1f.abc12345"))

    def busy(_port: str) -> None:
        raise tool.FirmwareToolError("serial port /dev/fake is busy (holder pid 42)")

    monkeypatch.setattr(tool, "ensure_port_free", busy)

    assert tool.main(["check", "--port", "/dev/fake"]) == 1
    assert "is busy" in capsys.readouterr().err


def test_flash_refuses_a_busy_port_before_building(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")

    def busy(_port: str) -> None:
        raise tool.FirmwareToolError("serial port /dev/fake is busy")

    def fail_build(_out: Path) -> BuildResult:
        raise AssertionError("build must not run while the port is busy")

    monkeypatch.setattr(tool, "ensure_port_free", busy)
    monkeypatch.setattr(tool, "build_latest", fail_build)

    assert tool.main(["flash", "--port", "/dev/fake"]) == 1
    assert "is busy" in capsys.readouterr().err


def test_flash_skips_when_controller_already_runs_the_latest_build(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")
    monkeypatch.setattr(tool, "ensure_port_free", _free)
    monkeypatch.setattr(tool, "expected_version", lambda: ("abc12345", "1.1f.abc12345"))
    monkeypatch.setattr(tool, "_serial_baud", lambda: 115200)
    monkeypatch.setattr(tool, "read_firmware_info", lambda port, baud: _info("1.1f.abc12345"))
    monkeypatch.setattr(
        tool,
        "build_latest",
        lambda out: (_ for _ in ()).throw(AssertionError("build must be skipped")),
    )

    code = tool.run_flash("/dev/fake")

    assert code == 0
    assert "flash skipped" in capsys.readouterr().out


def test_flash_builds_backs_up_writes_and_verifies(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    result = _result(tmp_path)
    events: list[str] = []
    monkeypatch.setattr(tool, "_port", lambda explicit: "/dev/fake")
    monkeypatch.setattr(tool, "ensure_port_free", _free)
    monkeypatch.setattr(tool, "expected_version", lambda: ("abc12345", "1.1f.abc12345"))
    monkeypatch.setattr(tool, "_serial_baud", lambda: 115200)
    monkeypatch.setattr(tool, "read_firmware_info", lambda port, baud: _info("1.1f.20170801"))

    def build(out: Path) -> BuildResult:
        events.append(f"build:{out}")
        return result

    def backup(port: str, backup_dir: Path) -> Path:
        events.append(f"backup:{port}:{backup_dir}")
        return backup_dir / "backup.hex"

    def flash(port: str, built: BuildResult) -> str:
        events.append(f"flash:{port}:{built.build_id}")
        return "30698 bytes of flash verified"

    monkeypatch.setattr(tool, "build_latest", build)
    monkeypatch.setattr(tool, "backup_flash", backup)
    monkeypatch.setattr(tool, "flash_image", flash)

    code = tool.run_flash(
        "/dev/fake",
        out_dir=tmp_path / "out",
        backup_dir=tmp_path / "backups",
    )

    assert code == 0
    assert events == [
        f"build:{tmp_path / 'out'}",
        f"backup:/dev/fake:{tmp_path / 'backups'}",
        "flash:/dev/fake:abc12345",
    ]
    out = capsys.readouterr().out
    assert "BACKUP:" in out
    assert "FLASH: 30698 bytes of flash verified" in out
    assert "FLASH: DONE version=1.1f.abc12345" in out


def test_flash_image_requires_a_matching_verified_byte_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    result = _result(tmp_path)
    captured: list[list[str]] = []
    monkeypatch.setattr(tool, "_which", lambda name: name)

    def run(argv: list[str]) -> str:
        captured.append(list(argv))
        return "avrdude: 30698 bytes of flash verified"

    monkeypatch.setattr(tool, "_run", run)

    assert tool.flash_image("/dev/fake", result) == "30698 bytes of flash verified"
    assert captured[0][0] == "avrdude"
    assert "-P" in captured[0] and "/dev/fake" in captured[0]
    assert "-b" in captured[0] and "57600" in captured[0]
    assert any(arg.startswith("flash:w:") for arg in captured[0])
    assert any(arg.startswith("flash:v:") for arg in captured[0])

    monkeypatch.setattr(tool, "_run", lambda argv: "avrdude: 30720 bytes of flash verified")
    with pytest.raises(tool.FirmwareToolError, match="verified 30720 bytes"):
        tool.flash_image("/dev/fake", result)


def test_backup_flash_creates_a_pre_flash_hex(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured: list[list[str]] = []
    monkeypatch.setattr(tool, "_which", lambda name: name)

    def run(argv: list[str]) -> str:
        captured.append(list(argv))
        spec = next(arg for arg in argv if arg.startswith("flash:r:"))
        path = Path(spec.split(":", 3)[2])
        path.write_text(":00000001FF\n", encoding="utf-8")
        return "avrdude done"

    monkeypatch.setattr(tool, "_run", run)

    path = tool.backup_flash("/dev/fake", tmp_path / "backups")

    assert path.is_file()
    assert path.parent == tmp_path / "backups"
    assert path.name.startswith("grbl_pre_flash_")
    assert path.suffix == ".hex"
    assert captured[0][captured[0].index("-P") + 1] == "/dev/fake"
    assert "57600" in captured[0]
