from __future__ import annotations

import pytest

from harness.common.toolchain import require_tool


class GateError(Exception):
    pass


def test_require_tool_returns_which_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harness.common.toolchain.shutil.which", lambda name: f"/bin/{name}")
    assert require_tool("kicad-cli", GateError, "install KiCad") == "/bin/kicad-cli"


def test_require_tool_raises_the_gate_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harness.common.toolchain.shutil.which", lambda name: None)
    hint = "install KiCad with system.sh"
    with pytest.raises(GateError) as excinfo:
        require_tool("kicad-cli", GateError, hint)
    assert str(excinfo.value) == hint
