from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / ".opencode" / "skills" / "pcb-routing-review" / "scripts"
FIXTURE = Path(__file__).parents[1] / "fixtures" / "workspace"


def _load(name: str) -> Any:
    module_name = f"pcb_routing_review_{name}"
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


route_parallel = _load("route_parallel")
render_review = _load("render_review")


def test_route_parallel_requires_explicit_budget_and_question_tool(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert route_parallel.main(["--board", "synth_board"]) == 2
    err = capsys.readouterr().err
    assert "--budget-min" in err
    assert "Question Tool" in err
    assert route_parallel.main(["--board", "synth_board", "--budget-min", "0"]) == 2


def test_parameter_validation_and_distinct_matrix() -> None:
    assert route_parallel._parse_passes("20,40,20") == (20, 40)
    assert route_parallel._parse_selections("sequential,prioritized") == (
        "sequential",
        "prioritized",
    )
    with pytest.raises(route_parallel.RouteParallelError, match=">= 1"):
        route_parallel._parse_passes("0")
    with pytest.raises(route_parallel.RouteParallelError, match="unknown Freerouting selection"):
        route_parallel._parse_selections("random")
    with pytest.raises(route_parallel.RouteParallelError, match="at least two distinct"):
        route_parallel._parameter_pairs((20,), ("sequential",))
    assert route_parallel._parse_configs(
        "20:sequential,20:prioritized,40:sequential,40:prioritized,60:prioritized"
    ) == [
        (20, "sequential"),
        (20, "prioritized"),
        (40, "sequential"),
        (40, "prioritized"),
        (60, "prioritized"),
    ]
    with pytest.raises(route_parallel.RouteParallelError, match="PASSES:SELECTION"):
        route_parallel._parse_configs("20:sequential,40")
    with pytest.raises(route_parallel.RouteParallelError, match="at least two distinct"):
        route_parallel._parse_configs("20:sequential")


def test_build_jobs_runs_distinct_parameter_combinations_and_sources(tmp_path: Path) -> None:
    sources = [
        route_parallel.SourceInfo("keep", "/src/board.kicad_pcb", "/run/keep.kicad_pcb", 7),
        route_parallel.SourceInfo("alt", "/src/alt.kicad_pcb", "/run/alt.kicad_pcb", 0),
    ]
    jobs = route_parallel._build_jobs(
        sources,
        (20, 40),
        ("sequential", "prioritized"),
        run_dir=tmp_path / "run",
        board_root=tmp_path / "board",
        repo_root=tmp_path,
        local_parts=("J3",),
        threads=1,
        optimize=True,
        optimize_budget=16,
        cache=False,
        allow_bcu=True,
        allow_vias=True,
    )
    assert len(jobs) == 8
    assert len({job["label"] for job in jobs}) == 8
    for source in sources:
        source_jobs = [job for job in jobs if job["source_label"] == source.label]
        assert len(source_jobs) == 4
        assert len({(job["passes"], job["selection"]) for job in source_jobs}) == 4
    assert all(job["cache"] is False for job in jobs)
    assert all(job["threads"] == 1 for job in jobs)
    assert jobs[0]["label"] == "keep_p20_sequential_o16"

    timed = route_parallel._build_jobs(
        sources[:1],
        (20, 40),
        ("sequential",),
        run_dir=tmp_path / "run2",
        board_root=tmp_path / "board",
        repo_root=tmp_path,
        local_parts=(),
        threads=1,
        optimize=False,
        optimize_budget=16,
        cache=False,
        allow_bcu=True,
        allow_vias=True,
        timeout_seconds=3720,
    )
    assert all(job["timeout_seconds"] == 3720 for job in timed)


def test_execute_jobs_runs_workers_concurrently(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = [{"label": f"job_{index}"} for index in range(4)]
    now = [0.0]
    active: set[str] = set()
    peak = [0]

    class FakeProc:
        def __init__(self, started: float) -> None:
            self.started = started

        def poll(self) -> int | None:
            return 0 if now[0] >= self.started + 1.0 else None

    def launch(job: dict[str, Any], run_dir: Path) -> FakeProc:
        del run_dir
        active.add(str(job["label"]))
        peak[0] = max(peak[0], len(active))
        return FakeProc(now[0])

    def finish(job: dict[str, Any], proc: Any, run_dir: Path) -> dict[str, Any]:
        del proc, run_dir
        active.discard(str(job["label"]))
        return {"label": job["label"], "status": "ok"}

    def advance(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(route_parallel, "_launch_worker", launch)
    monkeypatch.setattr(route_parallel, "_finish_worker", finish)
    monkeypatch.setattr(route_parallel, "_terminate_process", lambda proc: pytest.fail("killed"))
    records = route_parallel._execute_jobs(
        jobs,
        workers=2,
        deadline=100.0,
        run_dir=tmp_path,
        clock=lambda: now[0],
        sleep=advance,
    )
    assert peak[0] == 2
    assert [record["status"] for record in records] == ["ok", "ok", "ok", "ok"]


def test_execute_jobs_enforces_budget_and_skips_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs = [{"label": f"job_{index}"} for index in range(4)]
    now = [0.0]
    terminated: list[int] = []

    class NeverDone:
        def poll(self) -> None:
            return None

    def launch(job: dict[str, Any], run_dir: Path) -> NeverDone:
        del job, run_dir
        return NeverDone()

    def finish(job: dict[str, Any], proc: Any, run_dir: Path) -> dict[str, Any]:
        del job, proc, run_dir
        raise AssertionError("unfinished job must not finish")

    def terminate(proc: Any) -> None:
        del proc
        terminated.append(1)

    def timeout(job: dict[str, Any], proc: Any, run_dir: Path) -> dict[str, Any]:
        del proc, run_dir
        return {"label": job["label"], "status": "timeout"}

    def skipped(job: dict[str, Any]) -> dict[str, Any]:
        return {"label": job["label"], "status": "budget_skipped"}

    def advance(seconds: float) -> None:
        del seconds
        now[0] = 1.0

    monkeypatch.setattr(route_parallel, "_launch_worker", launch)
    monkeypatch.setattr(route_parallel, "_finish_worker", finish)
    monkeypatch.setattr(route_parallel, "_terminate_process", terminate)
    monkeypatch.setattr(route_parallel, "_timeout_worker", timeout)
    monkeypatch.setattr(route_parallel, "_skipped_worker", skipped)
    records = route_parallel._execute_jobs(
        jobs,
        workers=2,
        deadline=1.0,
        run_dir=tmp_path,
        clock=lambda: now[0],
        sleep=advance,
    )
    assert [record["status"] for record in records] == [
        "timeout",
        "timeout",
        "budget_skipped",
        "budget_skipped",
    ]
    assert len(terminated) == 2


def test_preflight_failure_requires_explicit_operator_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingReport:
        passed = False

        def payload(self) -> dict[str, object]:
            return {
                "passed": False,
                "findings": [{"message": "U3 escape pitch 0.5 mm below 0.506 mm"}],
            }

    import harness.layout.preflight as preflight_module

    monkeypatch.setattr(preflight_module, "preflight_board", lambda board_root: FailingReport())
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with pytest.raises(route_parallel.RouteParallelError, match="preflight failed"):
        route_parallel._preflight_gate(tmp_path, run_dir, allow_findings=False, reason=None)
    assert (run_dir / "preflight.json").is_file()
    with pytest.raises(route_parallel.RouteParallelError, match="requires --preflight-reason"):
        route_parallel._preflight_gate(tmp_path, run_dir, allow_findings=True, reason=None)
    assert not (run_dir / "preflight_override.json").exists()
    payload = route_parallel._preflight_gate(
        tmp_path,
        run_dir,
        allow_findings=True,
        reason="operator authorized a local U3 exception",
    )
    assert payload["passed"] is False
    override = json.loads((run_dir / "preflight_override.json").read_text(encoding="utf-8"))
    assert override["reason"] == "operator authorized a local U3 exception"


def _fake_renderer(calls: list[Path], root: Path):
    def render(
        board_root: Path,
        views: list[Any],
        *,
        output_dir: Path | None = None,
        **kwargs: Any,
    ) -> list[Any]:
        del views, kwargs
        calls.append(Path(board_root))
        assert (Path(board_root) / "design" / "board.kicad_pcb").is_file()
        assert (Path(board_root) / "design" / "board.kicad_pro").is_file()
        target = Path(output_dir or (Path(board_root) / "output" / "renders"))
        target.mkdir(parents=True, exist_ok=True)
        pngs = []
        for side in ("top", "bottom"):
            png = target / f"board_{side}.png"
            png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            pngs.append(SimpleNamespace(side=side, png=png))
        (target / "board_topology.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        return pngs

    return render


def test_render_review_filters_clean_and_writes_one_flat_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    monkeypatch.setattr(render_review, "ROOT", root)
    run_dir = root / "boards" / "synth_board" / "output" / "routing-review" / "run1"
    candidates = run_dir / "candidates"
    candidates.mkdir(parents=True)
    boards = {}
    for label in ("keep_p40_seq_o16", "bad_route", "v0_p20_prio_o16"):
        board = candidates / f"{label}.kicad_pcb"
        board.write_text("(kicad_pcb)", encoding="utf-8")
        boards[label] = board
    summary = {
        "results": [
            {
                "label": "keep_p40_seq_o16",
                "status": "ok",
                "clean": True,
                "rank": 1,
                "vias": 14,
                "track_length_mm": 345.663,
                "bends": 104,
                "passes": 40,
                "selection": "sequential",
                "candidate": str(boards["keep_p40_seq_o16"]),
            },
            {
                "label": "bad_route",
                "status": "ok",
                "clean": False,
                "rank": None,
                "vias": 20,
                "track_length_mm": 500.0,
                "bends": 200,
                "candidate": str(boards["bad_route"]),
            },
            {
                "label": "v0_p20_prio_o16",
                "status": "ok",
                "clean": True,
                "rank": 2,
                "vias": 15,
                "track_length_mm": 418.417,
                "bends": 135,
                "passes": 20,
                "selection": "prioritized",
                "candidate": str(boards["v0_p20_prio_o16"]),
            },
        ]
    }
    (run_dir / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    calls: list[Path] = []
    monkeypatch.setattr(
        "harness.render.layout_views.render_layout_views", _fake_renderer(calls, root)
    )
    assert render_review.main(["--board", "synth_board", "--run-dir", str(run_dir)]) == 0
    out = run_dir / "review"
    assert (out / "keep_p40_seq_o16_topology.png").is_file()
    assert (out / "keep_p40_seq_o16_top.png").is_file()
    assert (out / "keep_p40_seq_o16_bottom.png").is_file()
    assert not (out / "bad_route_topology.png").exists()
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    entries = manifest["entries"]
    assert [entry["label"] for entry in entries] == [
        "keep_p40_seq_o16",
        "v0_p20_prio_o16",
    ]
    assert entries[0]["primary_png"].endswith("keep_p40_seq_o16_topology.png")
    assert (
        entries[0]["board_sha256"]
        == hashlib.sha256(boards["keep_p40_seq_o16"].read_bytes()).hexdigest()
    )
    assert len(calls) == 2
    assert render_review.main(["--board", "synth_board", "--run-dir", str(run_dir)]) == 1
    calls.clear()
    assert (
        render_review.main(
            ["--board", "synth_board", "--run-dir", str(run_dir), "--force", "--all"]
        )
        == 0
    )
    assert len(calls) == 3
    assert (out / "bad_route_topology.png").is_file()


def test_render_review_accepts_explicit_candidates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURE, root)
    monkeypatch.setattr(render_review, "ROOT", root)
    candidate = tmp_path / "my candidate.kicad_pcb"
    candidate.write_text("(kicad_pcb)", encoding="utf-8")
    output = tmp_path / "review"
    calls: list[Path] = []
    monkeypatch.setattr(
        "harness.render.layout_views.render_layout_views", _fake_renderer(calls, root)
    )
    assert (
        render_review.main(
            [
                "--board",
                "synth_board",
                "--candidate",
                str(candidate),
                "--output-dir",
                str(output),
            ]
        )
        == 0
    )
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["entries"][0]["label"] == "my_candidate"
    assert (output / "my_candidate_top.png").is_file()
