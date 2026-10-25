"""Полное и инкрементальное копирование БД и датасетов, проверка и восстановление (ADR-0013)."""

import asyncio
import os
import shutil
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import boto3
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.backup import crypto, dbdump
from app.backup.manifest import (
    DB_PREFIX,
    FILES_PREFIX,
    Entry,
    FileInfo,
    Kind,
    Manifest,
    chain_uids,
    plan_backup,
    resolve_state,
)
from app.backup.models import Backup, BackupFile, Restore
from app.backup.targets import BackupTarget, LocalTarget, S3Target
from app.catalog.models import Dataset, Source
from app.core.clock import Clock, SystemClock
from app.core.config import Settings, get_settings
from app.core.crypto import Crypto, get_crypto
from app.core.errors import AppError, BackupIntegrityError, Conflict, NotFound, ValidationFailed
from app.inventory.service import resolve_fs_path

MANIFEST_KEY = "{uid}/manifest.enc"
OBJECT_KEY = "{uid}/objects/{path}.enc"
S3_BUCKET = "backups"

Progress = Callable[[str], None]


def pending_uid() -> str:
    """Временный uid записи, пока имя копии ещё не выбрано."""
    return f"pending-{uuid.uuid4().hex[:12]}"


def build_target(settings: Settings | None = None) -> BackupTarget:
    settings = settings or get_settings()
    if settings.backup_target == "s3":
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint or None,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name="us-east-1",
        )
        return S3Target(client, S3_BUCKET)
    return LocalTarget(settings.backup_dir)


@dataclass(frozen=True, slots=True)
class VerifyResult:
    checked: int
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass(slots=True)
class RestoreResult:
    files_checked: int = 0
    tables_checked: int = 0
    target_dir: Path | None = None
    target_db: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- Файловая система ---------------------------------------------------------


def _hash_file(path: Path) -> str:
    return dbdump.sha256_path(path)


def scan_datasets(root: Path) -> dict[str, FileInfo]:
    """Файлы каталога датасетов: `datasets/<путь>` → размер, mtime, SHA-256 (без ссылок)."""
    result: dict[str, FileInfo] = {}
    if not root.is_dir():
        return result
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            path = Path(dirpath) / name
            if path.is_symlink():
                continue
            stat = path.stat()
            rel = path.relative_to(root).as_posix()
            result[FILES_PREFIX + rel] = FileInfo(stat.st_size, stat.st_mtime, _hash_file(path))
    return result


def _safe_join(base: Path, rel: str) -> Path:
    """Путь внутри `base`: манифест не должен выводить запись за пределы каталога."""
    path = (base / rel).resolve()
    if not path.is_relative_to(base.resolve()):
        raise BackupIntegrityError(f"В манифесте недопустимый путь «{rel}».")
    return path


def _stage_and_put(
    target: BackupTarget, key_bytes: bytes, uid: str, entry: Entry, source: Path, workdir: Path
) -> int:
    sealed = workdir / "sealed.tmp"
    try:
        crypto.encrypt_file(key_bytes, source, sealed)
        target.put(OBJECT_KEY.format(uid=uid, path=entry.path), sealed)
        return sealed.stat().st_size
    finally:
        sealed.unlink(missing_ok=True)


def _read_manifest(target: BackupTarget, key_bytes: bytes, uid: str, workdir: Path) -> Manifest:
    sealed, plain = workdir / f"{uid}.m.enc", workdir / f"{uid}.m"
    target.get(MANIFEST_KEY.format(uid=uid), sealed)
    try:
        crypto.decrypt_file(key_bytes, sealed, plain)
        return Manifest.from_bytes(plain.read_bytes())
    finally:
        sealed.unlink(missing_ok=True)
        plain.unlink(missing_ok=True)


def load_manifests(target: BackupTarget, key_bytes: bytes, workdir: Path) -> dict[str, Manifest]:
    """Все манифесты хранилища: восстановление не зависит от БД приложения."""
    uids = sorted(k.split("/", 1)[0] for k in target.list("") if k.endswith("/manifest.enc"))
    return {uid: _read_manifest(target, key_bytes, uid, workdir) for uid in uids}


def _new_uid(now: datetime, kind: Kind, existing: set[str]) -> str:
    base = f"{now:%Y%m%dT%H%M%S}-{kind}"
    uid, n = base, 1
    while uid in existing:
        n += 1
        uid = f"{base}-{n}"
    return uid


def _workdir(settings: Settings) -> Path:
    base = settings.backup_dir / ".staging"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=base))


# --- Создание копии -------------------------------------------------------------


async def run_backup(
    session: AsyncSession,
    kind: Kind | str,
    *,
    actor_id: int | None = None,
    clock: Clock | None = None,
    target: BackupTarget | None = None,
    settings: Settings | None = None,
    record: Backup | None = None,
) -> Backup:
    """Создаёт копию. `kind="auto"`: полное при отсутствии цепочки или возрасте от недели.

    Объекты загружаются первыми, манифест — последним: копия без манифеста считается
    незавершённой и при ошибке удаляется.
    """
    settings = settings or get_settings()
    clock = clock or SystemClock()
    target = target or build_target(settings)
    key_bytes = crypto.parse_key(settings.backup_key)
    workdir = await asyncio.to_thread(_workdir, settings)
    uid = ""
    backup = record
    try:
        manifests = await asyncio.to_thread(load_manifests, target, key_bytes, workdir)
        latest = max(manifests.values(), key=lambda m: m.created_at, default=None)
        resolved_kind = _resolve_kind(str(kind), latest, manifests, clock.now())
        previous = None
        if resolved_kind == "incremental":
            assert latest is not None
            previous = resolve_state([manifests[u] for u in chain_uids(manifests, latest.uid)])
        now = clock.now()
        uid = _new_uid(now, resolved_kind, set(manifests))
        if backup is None:
            backup = Backup(started_at=now, created_by=actor_id, status="running")
            session.add(backup)
        backup.uid, backup.kind, backup.status = uid, resolved_kind, "running"
        backup.parent_uid = latest.uid if previous is not None and latest else None
        await session.commit()

        dumps = await dbdump.dump_tables(workdir / "db")
        revision = await dbdump.current_revision()
        current: dict[str, FileInfo] = {
            DB_PREFIX + f"{d.key}.csv": FileInfo(d.size, 0.0, d.sha256) for d in dumps
        }
        sources = {DB_PREFIX + f"{d.key}.csv": d.path for d in dumps}
        root = settings.datasets_dir.resolve()
        current.update(await asyncio.to_thread(scan_datasets, root))

        entries = plan_backup(current, previous, uid)
        stored = 0
        for entry in entries:
            if entry.state == "deleted":
                continue
            source = sources.get(entry.path) or root / entry.path.removeprefix(FILES_PREFIX)
            stored += await asyncio.to_thread(
                _stage_and_put, target, key_bytes, uid, entry, source, workdir
            )
        manifest = Manifest(
            uid=uid,
            kind=resolved_kind,
            parent=backup.parent_uid,
            created_at=now.isoformat(),
            alembic_revision=revision,
            entries=tuple(entries),
            table_rows={d.key: d.rows for d in dumps},
        )
        await asyncio.to_thread(_put_manifest, target, key_bytes, manifest, workdir)

        backup.status, backup.finished_at = "done", clock.now()
        backup.size_bytes, backup.entries_count = stored, len(entries)
        backup.alembic_revision = revision
        await session.flush()
        session.add_all(
            BackupFile(
                backup_id=backup.id, path=e.path, size=e.size, sha256=e.sha256, state=e.state
            )
            for e in entries
        )
        await session.commit()
        await prune(session, target, key_bytes, settings.backup_keep_chains, workdir)
        return backup
    except Exception as exc:
        await session.rollback()
        if backup is not None:
            await asyncio.to_thread(_drop_objects, target, uid)
            backup.status = "failed"
            backup.message = (
                exc.message if isinstance(exc, AppError) else f"Сбой копирования: {exc}"
            )
            backup.finished_at = clock.now()
            await session.commit()
        raise
    finally:
        await asyncio.to_thread(shutil.rmtree, workdir, True)


def _resolve_kind(
    requested: str, latest: Manifest | None, manifests: dict[str, Manifest], now: datetime
) -> Kind:
    if requested not in ("full", "incremental", "auto"):
        raise ValidationFailed("Вид копии: полная, инкрементальная или авто.")
    if requested == "full" or latest is None:
        if requested == "incremental":
            raise Conflict("Нет полной копии: сначала создайте полную.")
        return "full"
    if requested == "auto":
        root = manifests[chain_uids(manifests, latest.uid)[0]]
        age_days = (now - datetime.fromisoformat(root.created_at)).days
        return "full" if age_days >= 7 else "incremental"
    return "incremental"


def _put_manifest(
    target: BackupTarget, key_bytes: bytes, manifest: Manifest, workdir: Path
) -> None:
    sealed = workdir / "manifest.sealed"
    plain = workdir / "manifest.plain"
    plain.write_bytes(manifest.to_bytes())
    crypto.encrypt_file(key_bytes, plain, sealed)
    target.put(MANIFEST_KEY.format(uid=manifest.uid), sealed)


def _drop_objects(target: BackupTarget, uid: str) -> None:
    if uid:
        for key in target.list(f"{uid}/"):
            target.delete(key)


# --- Хранение копий -------------------------------------------------------------


async def prune(
    session: AsyncSession,
    target: BackupTarget,
    key_bytes: bytes,
    keep_chains: int,
    workdir: Path,
) -> list[str]:
    """Оставляет `keep_chains` последних цепочек; возвращает uid удалённых копий."""
    manifests = await asyncio.to_thread(load_manifests, target, key_bytes, workdir)
    fulls = sorted((m for m in manifests.values() if m.kind == "full"), key=lambda m: m.created_at)
    old = fulls[: max(len(fulls) - max(keep_chains, 1), 0)]
    removed: list[str] = []
    for full in old:
        members = [full.uid]
        members += [
            m.uid for m in manifests.values() if chain_uids(manifests, m.uid)[0] == full.uid
        ]
        for uid in dict.fromkeys(members):
            await asyncio.to_thread(_drop_objects, target, uid)
            removed.append(uid)
    if removed:
        await session.execute(delete(Backup).where(Backup.uid.in_(removed)))
        await session.commit()
    return removed


# --- Проверка ---------------------------------------------------------------------


def _check_object(
    target: BackupTarget, key_bytes: bytes, entry: Entry, workdir: Path
) -> str | None:
    import hashlib

    sealed = workdir / "verify.sealed"
    try:
        target.get(OBJECT_KEY.format(uid=entry.stored_in, path=entry.path), sealed)
        digest, size = hashlib.sha256(), 0
        for block in crypto.decrypt_stream(key_bytes, sealed):
            digest.update(block)
            size += len(block)
    except NotFound:
        return f"{entry.path}: объект отсутствует в хранилище"
    except BackupIntegrityError as exc:
        return f"{entry.path}: {exc.message}"
    finally:
        sealed.unlink(missing_ok=True)
    if digest.hexdigest() != entry.sha256 or size != entry.size:
        return f"{entry.path}: контрольная сумма не совпала с манифестом"
    return None


async def verify_backup(
    session: AsyncSession,
    uid: str,
    *,
    clock: Clock | None = None,
    target: BackupTarget | None = None,
    settings: Settings | None = None,
) -> VerifyResult:
    """Расшифровывает объекты, нужные для восстановления `uid`, и сверяет SHA-256 с манифестом."""
    settings = settings or get_settings()
    target = target or build_target(settings)
    key_bytes = crypto.parse_key(settings.backup_key)
    workdir = await asyncio.to_thread(_workdir, settings)
    try:
        manifests = await asyncio.to_thread(load_manifests, target, key_bytes, workdir)
        if uid not in manifests:
            raise NotFound("Копия не найдена в хранилище.")
        state = resolve_state([manifests[u] for u in chain_uids(manifests, uid)])
        problems: list[str] = []
        for entry in state.values():
            problem = await asyncio.to_thread(_check_object, target, key_bytes, entry, workdir)
            if problem:
                problems.append(problem)
        result = VerifyResult(len(state), tuple(problems))
    finally:
        await asyncio.to_thread(shutil.rmtree, workdir, True)
    row = await session.scalar(select(Backup).where(Backup.uid == uid))
    if row is not None:
        row.verified_at = (clock or SystemClock()).now()
        row.verify_status = "ok" if result.ok else "failed"
        row.verify_message = None if result.ok else "; ".join(result.problems[:5])
        await session.commit()
    return result


# --- Восстановление ---------------------------------------------------------------


def _restore_object(
    target: BackupTarget, key_bytes: bytes, entry: Entry, destination: Path, workdir: Path
) -> str | None:
    sealed = workdir / "restore.sealed"
    try:
        target.get(OBJECT_KEY.format(uid=entry.stored_in, path=entry.path), sealed)
        destination.parent.mkdir(parents=True, exist_ok=True)
        crypto.decrypt_file(key_bytes, sealed, destination)
    except (NotFound, BackupIntegrityError) as exc:
        return f"{entry.path}: {exc.message}"
    finally:
        sealed.unlink(missing_ok=True)
    if _hash_file(destination) != entry.sha256:
        return f"{entry.path}: хеш после восстановления не совпал с манифестом"
    if entry.mtime:
        os.utime(destination, (entry.mtime, entry.mtime))
    return None


async def restore_backup(
    uid: str,
    *,
    target_dir: Path,
    target_db: str | None = None,
    target: BackupTarget | None = None,
    settings: Settings | None = None,
) -> RestoreResult:
    """Восстанавливает файлы в `target_dir/datasets` и, если задано, БД — в новую `target_db`.

    Проверяется SHA-256 каждого файла и дампа, число строк таблиц сверяется с манифестом.
    """
    settings = settings or get_settings()
    target = target or build_target(settings)
    key_bytes = crypto.parse_key(settings.backup_key)
    workdir = await asyncio.to_thread(_workdir, settings)
    result = RestoreResult(target_dir=target_dir, target_db=target_db)
    try:
        manifests = await asyncio.to_thread(load_manifests, target, key_bytes, workdir)
        if uid not in manifests:
            raise NotFound("Копия не найдена в хранилище.")
        manifest = manifests[uid]
        state = resolve_state([manifests[u] for u in chain_uids(manifests, uid)])
        datasets_dir = target_dir / "datasets"
        dumps: dict[str, Path] = {}
        for entry in state.values():
            if entry.path.startswith(FILES_PREFIX):
                destination = _safe_join(datasets_dir, entry.path.removeprefix(FILES_PREFIX))
            else:
                destination = workdir / "dumps" / Path(entry.path).name
                dumps[dbdump.key_from_path(entry.path)] = destination
            problem = await asyncio.to_thread(
                _restore_object, target, key_bytes, entry, destination, workdir
            )
            if problem:
                result.problems.append(problem)
            else:
                result.files_checked += 1
        if target_db is not None and result.ok:
            await _restore_database(manifest, dumps, target_db, result)
    finally:
        await asyncio.to_thread(shutil.rmtree, workdir, True)
    return result


async def _restore_database(
    manifest: Manifest, dumps: dict[str, Path], target_db: str, result: RestoreResult
) -> None:
    if not manifest.alembic_revision:
        raise BackupIntegrityError("В манифесте не указана ревизия схемы БД.")
    base_url = get_settings().database_url
    admin_dsn = dbdump.with_database(dbdump.asyncpg_dsn(base_url), "postgres")
    await dbdump.create_database(admin_dsn, target_db)
    try:
        await dbdump.migrate(dbdump.with_database(base_url, target_db), manifest.alembic_revision)
        counts = await dbdump.restore_tables(
            dbdump.with_database(dbdump.asyncpg_dsn(base_url), target_db), dumps
        )
    except Exception:
        await dbdump.drop_database(admin_dsn, target_db)
        raise
    for key, expected in manifest.table_rows.items():
        if counts.get(key) != expected:
            result.problems.append(
                f"{key}: в восстановленной БД {counts.get(key)} строк, в копии {expected}"
            )
        else:
            result.tables_checked += 1


async def run_restore(
    session: AsyncSession,
    record: Restore,
    *,
    clock: Clock | None = None,
    target: BackupTarget | None = None,
    settings: Settings | None = None,
) -> Restore:
    """Восстановление с записью результата в `ops.restores`."""
    settings = settings or get_settings()
    clock = clock or SystemClock()
    record.status = "running"
    await session.commit()
    try:
        result = await restore_backup(
            record.backup_uid,
            target_dir=Path(record.target_dir or ""),
            target_db=record.target_db,
            target=target,
            settings=settings,
        )
        record.files_checked, record.tables_checked = result.files_checked, result.tables_checked
        record.status = "done" if result.ok else "failed"
        record.message = None if result.ok else "; ".join(result.problems[:5])
    except AppError as exc:
        await session.rollback()
        record.status, record.message = "failed", exc.message
    except Exception as exc:
        await session.rollback()
        record.status, record.message = "failed", f"Сбой восстановления: {exc}"
    record.finished_at = clock.now()
    await session.commit()
    return record


# --- Покрытие данных копиями (метрика d_unbacked_share) ---------------------------


async def latest_state(session: AsyncSession) -> dict[str, str] | None:
    """Путь в копии → SHA-256 по состоянию последней завершённой цепочки; None — копий нет."""
    backup = await session.scalar(
        select(Backup).where(Backup.status == "done").order_by(Backup.id.desc()).limit(1)
    )
    if backup is None:
        return None
    state: dict[str, str | None] = {}
    seen: set[str] = set()
    while backup is not None and backup.uid not in seen:
        seen.add(backup.uid)
        for row in await session.scalars(
            select(BackupFile).where(BackupFile.backup_id == backup.id)
        ):
            state.setdefault(row.path, None if row.state == "deleted" else row.sha256)
        backup = (
            await session.scalar(select(Backup).where(Backup.uid == backup.parent_uid))
            if backup.parent_uid
            else None
        )
    return {path: sha for path, sha in state.items() if sha is not None}


def _source_prefix(source: Source, crypto: Crypto, datasets_dir: Path) -> str | None:
    """Путь каталога источника относительно DATASETS_DIR; None — источник не копируется."""
    if source.kind != "fs":
        return None
    root = resolve_fs_path(crypto.decrypt_json(source.params_encrypted)["path"])
    relative = root.relative_to(datasets_dir.resolve()).as_posix()
    return "" if relative == "." else relative + "/"


async def unbacked_bytes(
    session: AsyncSession, settings: Settings | None = None, crypto: Crypto | None = None
) -> int:
    """Объём активных датасетов, которых нет в последней копии или чей хеш в ней отличается."""
    rows = (
        await session.execute(
            select(Dataset.source_id, Dataset.path, Dataset.size_bytes, Dataset.sha256).where(
                Dataset.status == "active"
            )
        )
    ).all()
    state = await latest_state(session)
    if state is None:
        return sum(r.size_bytes or 0 for r in rows)
    settings = settings or get_settings()
    prefixes: dict[int, str | None] = {}
    try:
        crypto = crypto or get_crypto()
    except AppError:
        crypto = None  # нет FERNET_KEY: параметры источников не прочитать, покрытие неизвестно
    for source in await session.scalars(select(Source)):
        try:
            prefixes[source.id] = (
                _source_prefix(source, crypto, settings.datasets_dir) if crypto else None
            )
        except AppError:
            prefixes[source.id] = None
    uncovered = 0
    for r in rows:
        prefix = prefixes.get(r.source_id) if r.source_id is not None else None
        covered = (
            prefix is not None
            and r.sha256 is not None
            and state.get(f"{FILES_PREFIX}{prefix}{r.path}") == r.sha256
        )
        if not covered:
            uncovered += r.size_bytes or 0
    return uncovered
