import base64
import os
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from app.backup import crypto
from app.core.errors import AppError, BackupIntegrityError

KEY = os.urandom(32)


def seal(tmp_path: Path, data: bytes, key: bytes = KEY) -> Path:
    src, dst = tmp_path / "plain", tmp_path / "sealed"
    src.write_bytes(data)
    crypto.encrypt_file(key, src, dst)
    return dst


def open_(sealed: Path, tmp_path: Path, key: bytes = KEY) -> bytes:
    out = tmp_path / "out"
    crypto.decrypt_file(key, sealed, out)
    return out.read_bytes()


@given(st.binary(max_size=5000))
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture], max_examples=40)
def test_round_trip(tmp_path: Path, data: bytes) -> None:
    assert open_(seal(tmp_path, data), tmp_path) == data


@pytest.mark.parametrize("size", [0, 1, crypto.BLOCK - 1, crypto.BLOCK, crypto.BLOCK + 1])
def test_block_boundaries(tmp_path: Path, size: int) -> None:
    data = os.urandom(size)
    assert open_(seal(tmp_path, data), tmp_path) == data


def test_ciphertext_differs_between_runs_and_hides_plaintext(tmp_path: Path) -> None:
    data = b"secret-secret-secret"
    a, b = seal(tmp_path, data), (tmp_path / "second")
    crypto.encrypt_file(KEY, tmp_path / "plain", b)
    assert a.read_bytes() != b.read_bytes()
    assert data not in a.read_bytes()


def test_wrong_key_is_rejected(tmp_path: Path) -> None:
    sealed = seal(tmp_path, b"data")
    with pytest.raises(BackupIntegrityError, match="BACKUP_KEY"):
        open_(sealed, tmp_path, key=os.urandom(32))
    assert not (tmp_path / "out").exists()


def test_tampering_is_detected(tmp_path: Path) -> None:
    sealed = seal(tmp_path, os.urandom(3 * crypto.BLOCK))
    raw = bytearray(sealed.read_bytes())
    raw[100] ^= 1
    sealed.write_bytes(raw)
    with pytest.raises(BackupIntegrityError):
        open_(sealed, tmp_path)


def test_truncation_at_block_boundary_is_detected(tmp_path: Path) -> None:
    sealed = seal(tmp_path, os.urandom(2 * crypto.BLOCK + 10))
    raw = sealed.read_bytes()
    first_block = 12 + 4 + crypto.BLOCK + crypto.TAG
    sealed.write_bytes(raw[:first_block])
    with pytest.raises(BackupIntegrityError):
        open_(sealed, tmp_path)


def test_blocks_cannot_be_reordered(tmp_path: Path) -> None:
    sealed = seal(tmp_path, os.urandom(2 * crypto.BLOCK))
    raw = sealed.read_bytes()
    header, step = raw[:12], 4 + crypto.BLOCK + crypto.TAG
    body = raw[12:]
    sealed.write_bytes(header + body[step : 2 * step] + body[:step] + body[2 * step :])
    with pytest.raises(BackupIntegrityError):
        open_(sealed, tmp_path)


def test_garbage_file_is_rejected(tmp_path: Path) -> None:
    bad = tmp_path / "bad"
    bad.write_bytes(b"not an archive")
    with pytest.raises(BackupIntegrityError):
        open_(bad, tmp_path)


def test_key_validation() -> None:
    assert crypto.parse_key(base64.b64encode(KEY).decode()) == KEY
    for value in ("", "###", base64.b64encode(b"short").decode()):
        with pytest.raises(AppError):
            crypto.parse_key(value)


def test_encrypt_bytes_round_trip(tmp_path: Path) -> None:
    sealed = crypto.encrypt_bytes(KEY, b"manifest", tmp_path)
    (tmp_path / "m").write_bytes(sealed)
    assert open_(tmp_path / "m", tmp_path) == b"manifest"
