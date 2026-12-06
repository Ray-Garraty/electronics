from __future__ import annotations

from pathlib import Path

from scripts.checks.configs import check_files, check_schema, check_syntax

FIXTURES = Path(__file__).parent / "fixtures" / "configs"


def _read(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_rejects_invalid_json() -> None:
    data, finding = check_syntax("config.json", _read("bad.json.txt"))
    assert data is None
    assert finding is not None
    assert finding.rule == "CFG-001"


def test_accepts_valid_json() -> None:
    data, finding = check_syntax("config.json", _read("good.json.txt"))
    assert finding is None
    assert data == {"a": 1}


def test_rejects_invalid_yaml() -> None:
    data, finding = check_syntax("config.yaml", _read("bad.yaml.txt"))
    assert data is None
    assert finding is not None
    assert finding.rule == "CFG-001"


def test_reports_schema_violation() -> None:
    schema = {
        "type": "object",
        "required": ["a"],
        "properties": {"a": {"type": "integer"}},
    }
    findings = check_schema("config.json", {"a": "not-an-int"}, schema)
    assert findings
    assert findings[0].rule == "CFG-002"


def test_accepts_schema_valid_data() -> None:
    schema = {
        "type": "object",
        "required": ["a"],
        "properties": {"a": {"type": "integer"}},
    }
    assert check_schema("config.json", {"a": 1}, schema) == []


def test_registry_applies_schema(tmp_path: Path) -> None:
    (tmp_path / "schema.json").write_text('{"type": "object", "required": ["a"]}', encoding="utf-8")
    (tmp_path / "registry.toml").write_text(
        '[[mapping]]\npattern = "*.json"\nschema = "schema.json"\n',
        encoding="utf-8",
    )
    target = tmp_path / "config.json"
    target.write_text('{"b": 1}', encoding="utf-8")
    findings = check_files([str(target)], tmp_path / "registry.toml")
    assert findings
    assert findings[0].rule == "CFG-002"


def test_registry_exclude_skips_matching_file(tmp_path: Path) -> None:
    (tmp_path / "schema.json").write_text('{"type": "object", "required": ["a"]}', encoding="utf-8")
    (tmp_path / "registry.toml").write_text(
        '[[mapping]]\npattern = "*.yaml"\nexclude = ["*/params.yaml"]\nschema = "schema.json"\n',
        encoding="utf-8",
    )
    excluded = tmp_path / "params.yaml"
    excluded.write_text("b: 1\n", encoding="utf-8")
    checked = tmp_path / "config.yaml"
    checked.write_text("b: 1\n", encoding="utf-8")
    findings = check_files(
        [str(excluded), str(checked)],
        tmp_path / "registry.toml",
    )
    assert len(findings) == 1
    assert findings[0].path == str(checked)
    assert findings[0].rule == "CFG-002"
