import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.inventory import demo_data
from app.inventory.fs import FsSource
from app.inventory.swf import parse_swf

NOW = datetime(2026, 10, 24, tzinfo=UTC)


def _generate(out: Path, seed: int = 42) -> dict:  # type: ignore[type-arg]
    return demo_data.generate_datasets(out, seed, NOW)


def test_planted_duplicates_are_exactly_the_hash_collisions(tmp_path: Path) -> None:
    manifest = _generate(tmp_path)
    by_hash = defaultdict(list)
    for meta in FsSource(tmp_path).scan():
        by_hash[meta.sha256].append(meta.path)
    found = sorted(sorted(paths) for sha, paths in by_hash.items() if len(paths) > 1 and sha)
    # пустой файл тоже «уникален» по хешу, поэтому коллизий кроме заложенных быть не должно
    assert found == sorted(manifest["duplicate_groups"])
    assert len(manifest["duplicate_groups"]) >= 2


def test_dark_files_are_old_and_anomalies_present(tmp_path: Path) -> None:
    manifest = _generate(tmp_path)
    metas = {m.path: m for m in FsSource(tmp_path).scan()}
    for rel in manifest["dark_files"]:
        atime = metas[rel].atime
        assert atime is not None and atime < NOW - timedelta(days=365)
    for path, meta in metas.items():
        if path not in manifest["dark_files"]:
            assert meta.mtime is not None and meta.mtime > NOW - timedelta(days=200)
    assert metas[manifest["anomalies"]["zero_size"][0]].size == 0
    future = metas[manifest["anomalies"]["future_mtime"][0]].mtime
    assert future is not None and future > NOW


def test_versions_have_similar_names_and_different_content(tmp_path: Path) -> None:
    manifest = _generate(tmp_path)
    metas = {m.path: m for m in FsSource(tmp_path).scan()}
    for group in manifest["version_groups"]:
        assert len(group) >= 2
        assert len({metas[p].sha256 for p in group}) == len(group)


def test_generation_is_deterministic(tmp_path: Path) -> None:
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    ma, mb, mc = _generate(a), _generate(b), _generate(c, seed=7)

    def hashes(d: Path) -> list[tuple[str, str | None]]:
        return sorted((m.path, m.sha256) for m in FsSource(d).scan())

    assert ma == mb and hashes(a) == hashes(b)
    assert hashes(a) != hashes(c) and mc["seed"] == 7


def test_synthetic_trace_matches_planted_bad_rows(tmp_path: Path) -> None:
    path = tmp_path / "demo.swf"
    planted = demo_data.generate_swf(path, seed=42, jobs=2000)
    parsed = parse_swf(path.read_text(encoding="utf-8").splitlines())
    dropped = parsed.report["dropped"]
    assert isinstance(dropped, dict)
    assert dropped["cancelled"] == planted["cancelled"]
    assert dropped["bad_format"] == planted["bad_format"]
    assert dropped["bad_runtime"] == planted["bad_runtime"]
    assert dropped["bad_procs"] == planted["bad_procs"]
    assert parsed.report["jobs"] == 2000 - sum(planted.values())
    assert path.read_text() == _regen(tmp_path / "again.swf")


def _regen(path: Path) -> str:
    demo_data.generate_swf(path, seed=42, jobs=2000)
    return path.read_text()


def test_cli_refuses_to_overwrite_without_force(tmp_path: Path) -> None:
    args = [
        "--out", str(tmp_path / "ds"),
        "--traces", str(tmp_path / "tr"),
        "--manifest", str(tmp_path / "m.json"),
    ]  # fmt: skip
    assert demo_data.main(args) == 0
    assert json.loads((tmp_path / "m.json").read_text())["trace"]["file"] == "demo.swf"
    assert demo_data.main(args) == 1
    assert demo_data.main([*args, "--force"]) == 0
