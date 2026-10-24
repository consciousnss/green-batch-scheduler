"""Шифрование секретов в БД (параметры подключения к источникам): Fernet, ключ из FERNET_KEY."""

import json
from typing import Any

from cryptography.fernet import Fernet, InvalidToken

from app.core.config import get_settings
from app.core.errors import AppError


class Crypto:
    def __init__(self, key: str) -> None:
        if not key:
            raise AppError("Не задан FERNET_KEY: шифрование параметров источников недоступно.")
        try:
            self._fernet = Fernet(key.encode())
        except ValueError:
            raise AppError("FERNET_KEY имеет неверный формат (нужен ключ Fernet).") from None

    def encrypt_json(self, data: dict[str, Any]) -> str:
        return self._fernet.encrypt(json.dumps(data, ensure_ascii=False).encode()).decode()

    def decrypt_json(self, token: str) -> dict[str, Any]:
        try:
            result = json.loads(self._fernet.decrypt(token.encode()))
        except InvalidToken:
            raise AppError(
                "Не удалось расшифровать параметры источника: сменился FERNET_KEY."
            ) from None
        assert isinstance(result, dict)
        return result


def get_crypto() -> Crypto:
    return Crypto(get_settings().fernet_key)
