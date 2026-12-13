from __future__ import annotations

from pathlib import Path

import pytest

import harness.layout.route as route_module
from harness.layout import ses_cache


def _fake_router(calls: list[int]):
    def run(dsn: Path, ses: Path, passes: int, log: Path) -> tuple[int, int]:
        calls.append(passes)
        ses.parent.mkdir(parents=True, exist_ok=True)
        ses.write_text("(session fake)\n", encoding="utf-8")
        log.write_text("fake router\n", encoding="utf-8")
        return 0, 0

    return run


def _root(tmp_path: Path) -> Path:
    root = tmp_path / "board_root"
    root.mkdir()
    return root


def _key(dsn: Path, passes: int) -> str:
    return ses_cache.cache_key(
        route_module._dsn_sha256(dsn),
        passes,
        "sequential",
        route_module.ROUTE_TRANSFORM_VERSION,
        "",
    )


def _cached(
    root: Path, key: str, dsn: Path, tmp_path: Path, passes: int, cache: bool = True
) -> tuple[int, int, bool]:
    return route_module._route_cached(
        root,
        key,
        dsn,
        tmp_path / "board.ses",
        tmp_path / "freerouting.log",
        passes,
        cache,
    )


def test_cache_hit_avoids_the_router(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(route_module, "run_freerouting", _fake_router(calls))
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb board)\n", encoding="utf-8")
    root = _root(tmp_path)
    key = _key(dsn, 10)

    first = _cached(root, key, dsn, tmp_path, 10)
    second = _cached(root, key, dsn, tmp_path, 10)

    assert calls == [10]
    assert first[2] is False
    assert second[2] is True


def test_config_change_invalidates_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(route_module, "run_freerouting", _fake_router(calls))
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb board)\n", encoding="utf-8")
    root = _root(tmp_path)

    _cached(root, _key(dsn, 10), dsn, tmp_path, 10)
    _cached(root, _key(dsn, 20), dsn, tmp_path, 20)

    assert calls == [10, 20]


def test_corrupt_cache_entry_is_rebuilt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(route_module, "run_freerouting", _fake_router(calls))
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb board)\n", encoding="utf-8")
    root = _root(tmp_path)
    key = _key(dsn, 10)
    _cached(root, key, dsn, tmp_path, 10)

    stored = ses_cache.load_ses(root, key)
    assert stored is not None
    stored.write_text("not a session\n", encoding="utf-8")

    result = _cached(root, key, dsn, tmp_path, 10)

    assert calls == [10, 10]
    assert result[2] is False
    assert ses_cache.load_ses(root, key) is not None


def test_cache_disabled_always_runs_the_router(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    monkeypatch.setattr(route_module, "run_freerouting", _fake_router(calls))
    dsn = tmp_path / "board.dsn"
    dsn.write_text("(pcb board)\n", encoding="utf-8")
    root = _root(tmp_path)
    key = _key(dsn, 10)

    first = _cached(root, key, dsn, tmp_path, 10, cache=False)
    second = _cached(root, key, dsn, tmp_path, 10, cache=False)

    assert calls == [10, 10]
    assert first[2] is False and second[2] is False
