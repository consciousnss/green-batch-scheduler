"""Форма эксперимента: проверка введённых значений (сообщения — по-русски, идут в UI)."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.scheduling.registry import STRATEGIES


class ExperimentIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    name: Annotated[str, Field(min_length=1, max_length=255)]
    trace_id: Annotated[int, Field(ge=1)]
    node_profile_id: Annotated[int, Field(ge=1)]
    tariff_id: Annotated[int, Field(ge=1)]
    node_count: Annotated[int, Field(ge=1, le=5000)]
    pue: Annotated[float, Field(ge=1.0, le=3.0)] = 1.4
    seed: Annotated[int, Field(ge=0, le=2**31 - 1)] = 42
    jobs_limit: Annotated[int | None, Field(ge=1)] = None
    strategies: Annotated[list[str], Field(min_length=1)]
    idle_timeout_s: Annotated[float, Field(ge=0)] = 600.0
    min_on: Annotated[int, Field(ge=0)] = 1

    @field_validator("strategies")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        unknown = [c for c in value if c not in STRATEGIES]
        if unknown:
            raise ValueError(f"Неизвестные стратегии: {', '.join(unknown)}.")
        return list(dict.fromkeys(value))
