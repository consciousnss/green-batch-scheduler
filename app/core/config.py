"""Настройки приложения: читаются из переменных окружения и `.env`."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://app:app@localhost:5432/app"
    redis_url: str = "redis://localhost:6379/0"

    # NullPool нужен тестам: соединения asyncpg привязаны к event loop
    db_null_pool: bool = False

    secret_key: str = "change-me"
    session_max_age_s: int = 8 * 3600
    # Cookie сессии только по HTTPS: включить за TLS-терминатором (SESSION_HTTPS_ONLY=true)
    session_https_only: bool = False
    # В разработке отключается (LOGIN_RATE_LIMIT_ENABLED=false); в проде должен быть включён
    login_rate_limit_enabled: bool = True
    login_max_failures: int = 5
    login_block_s: int = 900
    seed_password: str = ""
    fernet_key: str = ""
    backup_key: str = ""

    backup_target: Literal["local", "s3"] = "local"
    backup_dir: Path = Path("data/backups")
    backup_keep_chains: int = 3
    # Удалять файл датасета можно только если он уже есть в завершённой резервной копии
    delete_requires_backup: bool = True
    datasets_dir: Path = Path("data/datasets")
    # Порог «тёмных» данных, суток. TODO: обосновать политикой организации (ADR-0011)
    dark_data_days: int = 365

    s3_endpoint: str = ""
    s3_access_key: str = ""
    s3_secret_key: str = ""

    author_name: str = ""
    author_group: str = ""
    author_contacts: str = ""
    author_experience: str = ""
    author_dates: str = ""


@lru_cache
def get_settings() -> Settings:
    return Settings()
