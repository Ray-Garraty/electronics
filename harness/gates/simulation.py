from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

from harness.common.hashing import sha256_bytes, sha256_file
from harness.gates.decisions import Decision, DecisionError, require_approval
from harness.gates.netlist import NetlistError, load_netlist
from harness.gates.schematic import SCHEMATIC_PATH
from harness.resolve.context import Context
from harness.schemas.manifest import (
    PARSED_SCHEMA,
    ManifestError,
    validate_document,
)

GATE = "G4"
PARSED_PATH = Path("spec") / "parsed.json"
TS_PATH = Path("spec") / "ts.md"
SIM_DIR = Path("sim")
LOG_PATH = Path("sim") / "sim.log"
VERDICT_PATH = Path("sim") / "verdict.md"
TIMEOUT_SECONDS = 120

ANALYSES = frozenset({"dc", "ac", "tran", "noise"})

_MEASURE_LINE = re.compile(
    r"^\s*\.?meas(?:ure)?\s+(dc|ac|tran)\s+([A-Za-z_][A-Za-z0-9_]*)",
    re.IGNORECASE,
)
_ECHO_LINE = re.compile(r'^\s*echo\s+"?([A-Za-z_][A-Za-z0-9_]*)\s*=')
_ANALYSIS_LINE = re.compile(r"^\s*\.?(dc|ac|tran|noise)\b", re.IGNORECASE)
_MEASURE_RESULT = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
    r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)"
)
_ERROR_LINE = re.compile(r"^\s*Error\b", re.IGNORECASE)
_FAILED_MEASURE = re.compile(r"^\s*meas\b.*\bfailed!", re.IGNORECASE)
_TS_HEADING = re.compile(r"^#{1,6}\s+(?:§\s*)?([0-9]+(?:\.[0-9]+)*)\b", re.MULTILINE)
_TS_CLAUSE = re.compile(r"^\s*(?:TS\s*)?§?\s*([0-9]+(?:\.[0-9]+)*)\b")
_FENCE = re.compile(r"^```(?P<info>[^\n]*)$")


class SimulationError(Exception):
    """The Stage 4 simulation plan or its G4 verdict cannot be produced."""


@dataclass(frozen=True)
class Metric:
    id: str
    ts_clause: str
    statement: str
    analysis: str
    measure: str
    minimum: float | None
    maximum: float | None
    unit: str


@dataclass(frozen=True)
class SimulationPlan:
    testbench: Path
    metrics: tuple[Metric, ...]


@dataclass(frozen=True)
class MetricResult:
    metric: Metric
    measured: float
    passed: bool
    detail: str


@dataclass(frozen=True)
class G4Result:
    plan: SimulationPlan
    results: tuple[MetricResult, ...]
    verdict_path: Path
    schematic_sha256: str
    netlist_sha256: str
    testbench_sha256: str
    approval: Decision


@dataclass(frozen=True)
class Testbench:
    analyses: frozenset[str]
    measurements: Mapping[str, str]
    emitted: frozenset[str]


def _parsed_spec_blocks(text: str) -> list[str]:
    lines = text.splitlines()
    blocks: list[str] = []
    index = 0
    while index < len(lines):
        match = _FENCE.match(lines[index])
        if match is None:
            index += 1
            continue
        info = match.group("info").strip()
        body: list[str] = []
        index += 1
        while index < len(lines) and lines[index].strip() != "```":
            body.append(lines[index])
            index += 1
        index += 1
        tokens = info.split()
        if "yaml" in tokens and "parsed-spec" in tokens:
            blocks.append("\n".join(body))
    return blocks


def parse_parsed_spec(text: str, source: str = "spec/ts.md") -> dict[str, object]:
    blocks = _parsed_spec_blocks(text)
    if not blocks:
        raise SimulationError(
            f"{GATE}: {source} has no fenced yaml parsed-spec block; add one parsed-spec block"
        )
    if len(blocks) > 1:
        raise SimulationError(
            f"{GATE}: {source} has {len(blocks)} parsed-spec blocks; keep exactly one"
        )
    try:
        raw = cast(object, yaml.safe_load(blocks[0]))
    except yaml.YAMLError as exc:
        raise SimulationError(
            f"{GATE}: {source} parsed-spec block is not valid YAML: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise SimulationError(f"{GATE}: {source} parsed-spec block must contain a mapping")
    document = cast(dict[str, object], raw)
    try:
        validate_document(document, PARSED_SCHEMA, f"{source} parsed-spec block")
    except ManifestError as exc:
        raise SimulationError(f"{GATE}: {exc}") from exc
    return document


def render_parsed_spec(document: Mapping[str, object]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def _expected_parsed(board_root: Path) -> dict[str, object]:
    path = board_root / TS_PATH
    if not path.is_file():
        raise SimulationError(
            f"{GATE}: technical specification '{path}' is missing; it owns the parsed-spec block"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SimulationError(f"{GATE}: technical specification cannot be read: {exc}") from exc
    return parse_parsed_spec(text, str(TS_PATH))


def _load_parsed(board_root: Path) -> dict[str, object]:
    path = board_root / PARSED_PATH
    if not path.is_file():
        raise SimulationError(
            f"{GATE}: spec/parsed.json is missing; Stage 0 must record the parsed TS first"
        )
    try:
        raw = cast(object, json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError) as exc:
        raise SimulationError(f"{GATE}: spec/parsed.json cannot be read: {exc}") from exc
    try:
        validate_document(raw, PARSED_SCHEMA, str(path))
    except ManifestError as exc:
        raise SimulationError(f"{GATE}: {exc}") from exc
    if not isinstance(raw, dict):
        raise SimulationError(f"{GATE}: spec/parsed.json must be a mapping")
    document = cast(dict[str, object], raw)
    expected = _expected_parsed(board_root)
    if document != expected:
        raise SimulationError(
            f"{GATE}: STALE spec/parsed.json differs from the parsed-spec block in spec/ts.md; "
            "run pcb spec parse"
        )
    return document


def _number(value: object, label: str) -> float | None:
    if value is None:
        return None
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise SimulationError(f"{GATE}: {label} must be a number or null")
    return float(value)


def _text(record: Mapping[str, object], key: str, label: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value:
        raise SimulationError(f"{GATE}: {label}.{key} must be a non-empty string")
    return value


def _metric(record: Mapping[str, object], index: int) -> Metric:
    label = f"simulation.metrics[{index}]"
    analysis = _text(record, "analysis", label)
    if analysis not in ANALYSES:
        raise SimulationError(f"{GATE}: {label}.analysis '{analysis}' must be one of dc, ac, tran")
    minimum = _number(record.get("min"), f"{label}.min")
    maximum = _number(record.get("max"), f"{label}.max")
    if minimum is None and maximum is None:
        raise SimulationError(f"{GATE}: {label} needs a min or max bound")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise SimulationError(f"{GATE}: {label}.min exceeds its max")
    return Metric(
        id=_text(record, "id", label),
        ts_clause=_text(record, "ts_clause", label),
        statement=_text(record, "statement", label),
        analysis=analysis,
        measure=_text(record, "measure", label),
        minimum=minimum,
        maximum=maximum,
        unit=_text(record, "unit", label),
    )


def _clauses(board_root: Path) -> set[str]:
    path = board_root / TS_PATH
    if not path.is_file():
        raise SimulationError(
            f"{GATE}: technical specification '{path}' is missing; simulation metrics cite it"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SimulationError(f"{GATE}: technical specification cannot be read: {exc}") from exc
    return {match.group(1) for match in _TS_HEADING.finditer(text)}


def _validate_clause(metric: Metric, headings: set[str]) -> None:
    match = _TS_CLAUSE.match(metric.ts_clause)
    if match is None:
        raise SimulationError(
            f"{GATE}: metric {metric.id} has ts_clause {metric.ts_clause!r}; cite a numbered "
            "clause such as 'TS §4.1'"
        )
    number = match.group(1)
    if number not in headings:
        available = ", ".join(sorted(headings)) or "<none>"
        raise SimulationError(
            f"{GATE}: metric {metric.id} cites TS §{number}, but spec/ts.md has no such "
            f"clause heading (found: {available})"
        )


def _testbench_path(board_root: Path, relative: str) -> Path:
    candidate = (board_root / relative).resolve()
    sim_root = (board_root / SIM_DIR).resolve()
    if not candidate.is_relative_to(sim_root):
        raise SimulationError(f"{GATE}: testbench '{relative}' must live under sim/")
    if not candidate.is_file():
        raise SimulationError(
            f"{GATE}: testbench '{relative}' is missing; commit the Stage 4 SPICE deck"
        )
    return candidate


def load_plan(board_root: Path) -> SimulationPlan:
    document = _load_parsed(board_root)
    raw_simulation = document.get("simulation")
    if not isinstance(raw_simulation, dict):
        raise SimulationError(
            f"{GATE}: spec/parsed.json has no simulation plan; record the Stage 4 "
            "testbench and target metrics"
        )
    simulation = cast(dict[str, object], raw_simulation)
    raw_metrics = simulation.get("metrics")
    if not isinstance(raw_metrics, list) or not raw_metrics:
        raise SimulationError(f"{GATE}: simulation.metrics must be a non-empty list")
    metrics: list[Metric] = []
    for index, item in enumerate(cast(list[object], raw_metrics)):
        if not isinstance(item, dict):
            raise SimulationError(f"{GATE}: simulation.metrics[{index}] must be a mapping")
        metrics.append(_metric(cast(dict[str, object], item), index))
    identifiers = [metric.id for metric in metrics]
    if len(set(identifiers)) != len(identifiers):
        raise SimulationError(f"{GATE}: simulation.metrics repeats an id")
    measures = [metric.measure for metric in metrics]
    if len(set(measures)) != len(measures):
        raise SimulationError(f"{GATE}: simulation.metrics repeats a measurement name")
    headings = _clauses(board_root)
    for metric in metrics:
        _validate_clause(metric, headings)
    relative = _text(simulation, "testbench", "simulation")
    return SimulationPlan(
        testbench=_testbench_path(board_root, relative),
        metrics=tuple(metrics),
    )


def parse_testbench(text: str) -> Testbench:
    analyses: set[str] = set()
    measurements: dict[str, str] = {}
    emitted: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("*"):
            continue
        measure = _MEASURE_LINE.match(stripped)
        if measure is not None:
            kind = measure.group(1).lower()
            name = measure.group(2)
            previous = measurements.get(name)
            if previous is not None and previous != kind:
                raise SimulationError(
                    f"{GATE}: testbench measures '{name}' as both {previous} and {kind}"
                )
            measurements[name] = kind
            continue
        echo = _ECHO_LINE.match(stripped)
        if echo is not None:
            emitted.add(echo.group(1))
            continue
        analysis = _ANALYSIS_LINE.match(stripped)
        if analysis is not None:
            analyses.add(analysis.group(1).lower())
    return Testbench(
        analyses=frozenset(analyses),
        measurements=measurements,
        emitted=frozenset(emitted),
    )


def _validate_testbench(plan: SimulationPlan, testbench: Testbench) -> None:
    for metric in plan.metrics:
        if metric.analysis not in testbench.analyses:
            raise SimulationError(
                f"{GATE}: metric {metric.id} needs a '{metric.analysis}' analysis, but the "
                "testbench has none"
            )
        if metric.analysis == "noise":
            if metric.measure not in testbench.emitted:
                raise SimulationError(
                    f"{GATE}: metric {metric.id} expects the noise analysis to emit "
                    f"'{metric.measure} = <value>' from its .control block"
                )
            continue
        kind = testbench.measurements.get(metric.measure)
        if kind is None:
            raise SimulationError(
                f"{GATE}: metric {metric.id} expects measurement '{metric.measure}', but the "
                "testbench does not declare it"
            )
        if kind != metric.analysis:
            raise SimulationError(
                f"{GATE}: metric {metric.id} expects a {metric.analysis} measurement, but the "
                f"testbench declares '{metric.measure}' as {kind}"
            )


def _ngspice() -> str:
    binary = shutil.which("ngspice")
    if binary is None:
        raise SimulationError(
            f"{GATE}: ngspice is missing; install KiCad/ngspice with "
            "scripts/provision/dev_pc/system.sh"
        )
    return binary


def run_ngspice(board_root: Path, testbench: Path) -> str:
    log_path = board_root / LOG_PATH
    log_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = subprocess.run(  # noqa: S603  # G4: explicit argv, trusted ngspice binary
            [_ngspice(), "-b", "-o", str(log_path), str(testbench)],
            cwd=board_root,
            capture_output=True,
            text=True,
            check=False,
            timeout=TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise SimulationError(
            f"{GATE}: ngspice exceeded the {TIMEOUT_SECONDS} s limit; shorten the analyses"
        ) from exc
    if result.returncode != 0:
        detail = _error_line(board_root / LOG_PATH) or result.stderr.strip() or "unknown error"
        raise SimulationError(f"{GATE}: ngspice failed: {detail}")
    try:
        return log_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SimulationError(f"{GATE}: ngspice log cannot be read: {exc}") from exc


def _error_line(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        if _ERROR_LINE.match(line):
            return line.strip()
    return next((line.strip() for line in lines if line.strip()), "")


def _measurements(log: str) -> dict[str, float]:
    for line in log.splitlines():
        if _ERROR_LINE.match(line):
            raise SimulationError(f"{GATE}: ngspice reported: {line.strip()}")
        if _FAILED_MEASURE.match(line):
            raise SimulationError(f"{GATE}: ngspice measurement failed: {line.strip()}")
    values: dict[str, float] = {}
    for line in log.splitlines():
        match = _MEASURE_RESULT.match(line)
        if match is None:
            continue
        value = float(match.group(2))
        if not math.isfinite(value):
            raise SimulationError(f"{GATE}: measurement '{match.group(1)}' is not a finite number")
        values[match.group(1)] = value
    return values


def _format_number(value: float) -> str:
    return format(value, ".12g")


def _cell(value: str) -> str:
    return value.replace("|", "\\|").replace("\n", " ")


def _evaluate(plan: SimulationPlan, measurements: Mapping[str, float]) -> tuple[MetricResult, ...]:
    results: list[MetricResult] = []
    for metric in plan.metrics:
        if metric.measure not in measurements:
            raise SimulationError(
                f"{GATE}: ngspice produced no measurement '{metric.measure}' for {metric.id}"
            )
        measured = measurements[metric.measure]
        detail = "within tolerance"
        passed = True
        if metric.minimum is not None and measured < metric.minimum:
            passed = False
            detail = f"measured {_format_number(measured)} < min {_format_number(metric.minimum)}"
        elif metric.maximum is not None and measured > metric.maximum:
            passed = False
            detail = f"measured {_format_number(measured)} > max {_format_number(metric.maximum)}"
        results.append(MetricResult(metric=metric, measured=measured, passed=passed, detail=detail))
    return tuple(results)


def _loop_to_g3(detail: str) -> str:
    return f"{detail}; revise the schematic and re-run pcb erc (loop to G3)"


def _write_verdict(
    board_root: Path,
    board_id: str,
    plan: SimulationPlan,
    results: tuple[MetricResult, ...] | None,
    error: str | None,
    schematic_sha: str,
    netlist_sha: str,
    testbench_sha: str,
) -> Path:
    verdict = "PASS" if error is None else "FAIL"
    lines = [
        "# G4 simulation verdict",
        "",
        f"- board: {board_id}",
        "- gate: G4",
        f"- verdict: {verdict}",
        f"- testbench: {plan.testbench.relative_to(board_root.resolve()).as_posix()}",
        f"- schematic_sha256: {schematic_sha}",
        f"- netlist_sha256: {netlist_sha}",
        f"- testbench_sha256: {testbench_sha}",
        "",
        "| id | statement | analysis | measure | measured | min | max | unit | result |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for result in results or ():
        metric = result.metric
        minimum = "-" if metric.minimum is None else _format_number(metric.minimum)
        maximum = "-" if metric.maximum is None else _format_number(metric.maximum)
        lines.append(
            f"| {metric.id} | {_cell(metric.statement)} | {metric.analysis} | "
            f"{metric.measure} | {_format_number(result.measured)} | {minimum} | {maximum} | "
            f"{metric.unit} | {'PASS' if result.passed else 'FAIL'} |"
        )
    lines.extend(
        [
            "",
            "## Diff report",
            "",
            error if error is not None else "All target metrics are within spec.",
            "",
        ]
    )
    path = board_root / VERDICT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text("\n".join(lines), encoding="utf-8")
    except OSError as exc:
        raise SimulationError(f"{GATE}: cannot write sim/verdict.md: {exc}") from exc
    return path


def _approval(board_root: Path, schematic_sha: str, netlist_sha: str) -> Decision:
    try:
        return require_approval(
            board_root,
            "G3",
            {"schematic_sha256": schematic_sha, "netlist_sha256": netlist_sha},
            GATE,
            labels={
                "schematic_sha256": "design/schematic.kicad_sch hash",
                "netlist_sha256": "design/netlist.net hash",
            },
        )
    except DecisionError as exc:
        raise SimulationError(str(exc)) from exc


def check_g4(_repo_root: Path, context: Context) -> G4Result:
    board_root = context.root
    try:
        netlist = load_netlist(board_root)
    except NetlistError as exc:
        raise SimulationError(str(exc)) from exc
    netlist_sha = sha256_bytes(netlist.canonical().encode("utf-8"))
    schematic_path = board_root / SCHEMATIC_PATH
    if not schematic_path.is_file():
        raise SimulationError(f"{GATE}: design/schematic.kicad_sch is missing; run pcb erc first")
    try:
        schematic_sha = sha256_file(schematic_path)
    except OSError as exc:
        raise SimulationError(f"{GATE}: cannot hash '{schematic_path}': {exc}") from exc
    approval = _approval(board_root, schematic_sha, netlist_sha)
    plan = load_plan(board_root)
    try:
        text = plan.testbench.read_text(encoding="utf-8")
    except OSError as exc:
        raise SimulationError(f"{GATE}: testbench cannot be read: {exc}") from exc
    testbench_sha = sha256_bytes(text.encode("utf-8"))
    try:
        testbench = parse_testbench(text)
        _validate_testbench(plan, testbench)
        results = _evaluate(plan, _measurements(run_ngspice(board_root, plan.testbench)))
    except SimulationError as exc:
        _write_verdict(
            board_root,
            context.board_id,
            plan,
            None,
            str(exc),
            schematic_sha,
            netlist_sha,
            testbench_sha,
        )
        raise
    failed = [result for result in results if not result.passed]
    if failed:
        details = "; ".join(
            f"{result.metric.id} {result.metric.measure}: {result.detail}" for result in failed
        )
        error = _loop_to_g3(f"{GATE}: target metric(s) out of spec: {details}")
        _write_verdict(
            board_root,
            context.board_id,
            plan,
            results,
            error,
            schematic_sha,
            netlist_sha,
            testbench_sha,
        )
        raise SimulationError(error)
    verdict_path = _write_verdict(
        board_root,
        context.board_id,
        plan,
        results,
        None,
        schematic_sha,
        netlist_sha,
        testbench_sha,
    )
    return G4Result(
        plan=plan,
        results=results,
        verdict_path=verdict_path,
        schematic_sha256=schematic_sha,
        netlist_sha256=netlist_sha,
        testbench_sha256=testbench_sha,
        approval=approval,
    )


__all__ = [
    "GATE",
    "LOG_PATH",
    "PARSED_PATH",
    "SIM_DIR",
    "VERDICT_PATH",
    "G4Result",
    "Metric",
    "MetricResult",
    "SimulationError",
    "SimulationPlan",
    "Testbench",
    "check_g4",
    "load_plan",
    "parse_testbench",
    "run_ngspice",
]
