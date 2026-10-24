"""Доменные исключения. Сообщения предназначены пользователю и написаны по-русски."""


class AppError(Exception):
    status_code = 500
    default_message = "Внутренняя ошибка приложения."

    def __init__(self, message: str | None = None) -> None:
        self.message = message or self.default_message
        super().__init__(self.message)


class NotAuthenticated(AppError):
    status_code = 401
    default_message = "Требуется вход в систему."


class TooManyRequests(AppError):
    status_code = 429
    default_message = "Слишком много попыток. Повторите позже."


class ValidationFailed(AppError):
    status_code = 422
    default_message = "Некорректные данные."


class NotFound(AppError):
    status_code = 404
    default_message = "Объект не найден."


class Forbidden(AppError):
    status_code = 403
    default_message = "Недостаточно прав для этого действия."


class Conflict(AppError):
    status_code = 409
    default_message = "Действие конфликтует с текущим состоянием данных."


class SourceUnavailable(AppError):
    status_code = 502
    default_message = "Источник данных недоступен. Проверьте параметры подключения."


class BackupIntegrityError(AppError):
    status_code = 500
    default_message = "Нарушена целостность резервной копии: контрольные суммы не совпали."
