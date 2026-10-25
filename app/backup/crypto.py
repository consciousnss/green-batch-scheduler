"""Потоковое шифрование резервных копий: AES-256-GCM блоками по 1 МиБ (ADR-0013).

Формат: `GBB1` + случайный префикс nonce (8 байт) + блоки `длина (4 байта) | шифртекст+тег`.
Nonce блока = префикс + номер блока; в AAD — номер блока и признак последнего блока, поэтому
перестановка, подмена и усечение файла обнаруживаются при расшифровке.
"""

import base64
import binascii
import os
import struct
from collections.abc import Iterator
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import get_settings
from app.core.errors import AppError, BackupIntegrityError

MAGIC = b"GBB1"
BLOCK = 1024 * 1024
TAG = 16
KEY_BYTES = 32
_LEN = struct.Struct(">I")


def parse_key(value: str) -> bytes:
    """Ключ из `BACKUP_KEY`: base64 от 32 байт."""
    if not value:
        raise AppError("Не задан BACKUP_KEY: шифрование резервных копий недоступно.")
    try:
        key = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise AppError("BACKUP_KEY имеет неверный формат (нужен base64 от 32 байт).") from None
    if len(key) != KEY_BYTES:
        raise AppError("BACKUP_KEY должен содержать ровно 32 байта (base64).")
    return key


def settings_key() -> bytes:
    return parse_key(get_settings().backup_key)


def _nonce(prefix: bytes, index: int) -> bytes:
    return prefix + struct.pack(">I", index)


def _aad(index: int, final: bool) -> bytes:
    return struct.pack(">I?", index, final)


def _blocks(src: Path) -> Iterator[tuple[bytes, bool]]:
    """Блоки открытого текста с признаком последнего; пустой файл даёт один пустой блок."""
    with src.open("rb") as fh:
        current = fh.read(BLOCK)
        while True:
            following = fh.read(BLOCK) if len(current) == BLOCK else b""
            yield current, not following
            if not following:
                return
            current = following


def encrypt_file(key: bytes, src: Path, dst: Path) -> None:
    aes = AESGCM(key)
    prefix = os.urandom(8)
    with dst.open("wb") as out:
        out.write(MAGIC + prefix)
        for index, (block, final) in enumerate(_blocks(src)):
            sealed = aes.encrypt(_nonce(prefix, index), block, _aad(index, final))
            out.write(_LEN.pack(len(sealed)) + sealed)


def decrypt_stream(key: bytes, src: Path) -> Iterator[bytes]:
    """Расшифрованные блоки; любое нарушение формата или тега — `BackupIntegrityError`."""
    aes = AESGCM(key)
    with src.open("rb") as fh:
        header = fh.read(len(MAGIC) + 8)
        if len(header) != len(MAGIC) + 8 or header[:4] != MAGIC:
            raise BackupIntegrityError("Файл копии повреждён или не является зашифрованной копией.")
        prefix = header[4:]
        index = 0
        raw = fh.read(_LEN.size)
        while True:
            if len(raw) != _LEN.size:
                raise BackupIntegrityError("Файл копии усечён: нет завершающего блока.")
            (size,) = _LEN.unpack(raw)
            if size < TAG or size > BLOCK + TAG:
                raise BackupIntegrityError("Файл копии повреждён: неверный размер блока.")
            sealed = fh.read(size)
            following = fh.read(_LEN.size)
            final = not following
            try:
                yield aes.decrypt(_nonce(prefix, index), sealed, _aad(index, final))
            except InvalidTag:
                raise BackupIntegrityError(
                    "Не удалось расшифровать копию: неверный ключ BACKUP_KEY или данные изменены."
                ) from None
            if final:
                return
            index += 1
            raw = following


def decrypt_file(key: bytes, src: Path, dst: Path) -> None:
    try:
        with dst.open("wb") as out:
            for block in decrypt_stream(key, src):
                out.write(block)
    except BackupIntegrityError:
        dst.unlink(missing_ok=True)
        raise


def encrypt_bytes(key: bytes, data: bytes, workdir: Path) -> bytes:
    tmp_in, tmp_out = workdir / "enc.in", workdir / "enc.out"
    tmp_in.write_bytes(data)
    try:
        encrypt_file(key, tmp_in, tmp_out)
        return tmp_out.read_bytes()
    finally:
        tmp_in.unlink(missing_ok=True)
        tmp_out.unlink(missing_ok=True)
