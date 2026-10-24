import pytest

from app.core import errors


@pytest.mark.parametrize(
    ("cls", "status"),
    [
        (errors.ValidationFailed, 422),
        (errors.NotFound, 404),
        (errors.Forbidden, 403),
        (errors.Conflict, 409),
        (errors.SourceUnavailable, 502),
        (errors.BackupIntegrityError, 500),
    ],
)
def test_status_and_default_message(cls: type[errors.AppError], status: int) -> None:
    exc = cls()
    assert exc.status_code == status
    assert exc.message


def test_custom_message() -> None:
    assert errors.NotFound("Датасет не найден").message == "Датасет не найден"
