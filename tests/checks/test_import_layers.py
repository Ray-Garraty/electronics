from __future__ import annotations

from pathlib import Path

from scripts.checks.import_layers import check_source

FIXTURES = Path(__file__).parent / "fixtures" / "import_layers"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_upward_absolute_import() -> None:
    findings = check_source("harness/schemas/model.py", _read("bad_upward.py.txt"))
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_upward_relative_import() -> None:
    findings = check_source("harness/gates/model.py", "from ..stages import thing\n")
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_from_package_import_of_upper_layer() -> None:
    findings = check_source("harness/gates/model.py", "from harness import stages\n")
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_unregistered_layer() -> None:
    findings = check_source("harness/gates/model.py", _read("bad_unregistered.py.txt"))
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_accepts_downward_import() -> None:
    assert check_source("harness/stages/model.py", _read("good_downward.py.txt")) == []


def test_accepts_same_layer_import() -> None:
    assert check_source("harness/gates/model.py", _read("good_same_layer.py.txt")) == []


def test_accepts_downward_relative_import() -> None:
    assert check_source("harness/stages/model.py", "from ..schemas import thing\n") == []


def test_accepts_common_layer_import() -> None:
    assert check_source("harness/gates/model.py", "from harness.common import hashing\n") == []


def test_rejects_common_importing_upper_layer() -> None:
    findings = check_source("harness/common/model.py", "from harness.gates import thing\n")
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_tools_importing_harness_gate() -> None:
    findings = check_source("tools/cnc_sender/events.py", _read("bad_tools_harness_gate.py.txt"))
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_accepts_tools_importing_harness_common() -> None:
    assert (
        check_source("tools/cnc_sender/events.py", _read("good_tools_harness_common.py.txt")) == []
    )


def test_rejects_harness_importing_tools() -> None:
    findings = check_source("harness/gates/model.py", "from tools.cnc_sender import events\n")
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_core_importing_adapter() -> None:
    findings = check_source("tools/cnc_sender/events.py", _read("bad_tools_adapter.py.txt"))
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_rejects_core_relative_importing_adapter() -> None:
    findings = check_source("tools/cnc_sender/events.py", "from . import cli\n")
    assert findings
    assert findings[0].rule == "ARCH-004"


def test_accepts_adapter_importing_core() -> None:
    assert check_source("tools/cnc_sender/cli.py", "from tools.cnc_sender import events\n") == []
