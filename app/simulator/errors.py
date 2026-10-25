from app.core.errors import AppError


class SimulationError(AppError):
    """Некорректный сценарий или нарушение инвариантов симуляции."""

    status_code = 422
    default_message = "Ошибка симуляции."
