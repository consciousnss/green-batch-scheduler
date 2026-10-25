import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.backup.manifest import (
    FileInfo,
    Manifest,
    chain_uids,
    plan_backup,
    resolve_state,
)
from app.core.errors import BackupIntegrityError

NAMES = st.sampled_from(["a", "b", "c", "d", "e"])
FS = st.dictionaries(
    NAMES, st.integers(0, 3).map(lambda n: FileInfo(n, float(n), f"h{n}")), max_size=5
)


def build(states: list[dict[str, FileInfo]]) -> list[Manifest]:
    chain: list[Manifest] = []
    for i, fs in enumerate(states):
        uid = f"b{i}"
        previous = resolve_state(chain) if chain else None
        entries = plan_backup(fs, previous, uid)
        chain.append(
            Manifest(uid, "full" if i == 0 else "incremental", None if i == 0 else f"b{i - 1}",
                     "2026-01-01T00:00:00Z", None, tuple(entries))
        )  # fmt: skip
    return chain


@given(st.lists(FS, min_size=1, max_size=6))
def test_resolved_state_equals_last_filesystem_state(states: list[dict[str, FileInfo]]) -> None:
    resolved = resolve_state(build(states))
    assert {p: e.sha256 for p, e in resolved.items()} == {
        p: i.sha256 for p, i in states[-1].items()
    }


@given(st.lists(FS, min_size=2, max_size=6))
def test_incremental_contains_only_changes(states: list[dict[str, FileInfo]]) -> None:
    chain = build(states)
    for before, after, manifest in zip(states, states[1:], chain[1:], strict=False):
        changed = {p for p in after if p in before and before[p].sha256 != after[p].sha256}
        added = set(after) - set(before)
        deleted = set(before) - set(after)
        assert {e.path for e in manifest.entries} == changed | added | deleted
        assert {e.path for e in manifest.entries if e.state == "deleted"} == deleted


def test_stored_in_points_to_backup_with_the_object() -> None:
    fs0 = {"a": FileInfo(1, 1.0, "h1"), "b": FileInfo(1, 1.0, "h2")}
    fs1 = {"a": FileInfo(1, 1.0, "h1"), "b": FileInfo(2, 2.0, "h3")}
    state = resolve_state(build([fs0, fs1]))
    assert state["a"].stored_in == "b0"
    assert state["b"].stored_in == "b1"


def test_serialisation_round_trip() -> None:
    chain = build([{"a": FileInfo(1, 1.5, "h")}, {}])
    for manifest in chain:
        assert Manifest.from_bytes(manifest.to_bytes()) == manifest


def test_corrupted_manifest_is_rejected() -> None:
    with pytest.raises(BackupIntegrityError):
        Manifest.from_bytes(b'{"format": 1}')
    with pytest.raises(BackupIntegrityError):
        Manifest.from_bytes(b"not json")


def test_chain_must_start_with_full_and_be_continuous() -> None:
    chain = build([{"a": FileInfo(1, 1.0, "h")}, {}, {"a": FileInfo(1, 1.0, "h")}])
    with pytest.raises(BackupIntegrityError, match="полной"):
        resolve_state(chain[1:])
    with pytest.raises(BackupIntegrityError, match="Нарушена"):
        resolve_state([chain[0], chain[2]])
    with pytest.raises(BackupIntegrityError):
        resolve_state([])


def test_chain_uids_follow_parents_and_detect_gaps() -> None:
    chain = build([{}, {}, {}])
    by_uid = {m.uid: m for m in chain}
    assert chain_uids(by_uid, "b2") == ["b0", "b1", "b2"]
    del by_uid["b1"]
    with pytest.raises(BackupIntegrityError, match="не хватает"):
        chain_uids(by_uid, "b2")
