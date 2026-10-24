"""Настройки приложения: читаются из переменных окружения и `.env`."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://app:app@localhost:5432/app"
    redis_url: str = "redis://localhost:6379/0"

    secret_key: str = "change-me"
    fernet_key: str = ""
    backup_key: str = ""

    backup_target: Literal["local", "s3"] = "local"
    backup_dir: Path = Path("data/backups")
    datasets_dir: Path = Path("data/datasets")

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
