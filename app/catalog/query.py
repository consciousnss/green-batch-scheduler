"""Параметры табличного запроса (поиск, фильтры, сортировка, страница) и результат страницы."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import urlencode

PAGE_SIZE = 20


@dataclass
class TableParams:
    q: str = ""
    sort: str | None = None
    direction: Literal["asc", "desc"] = "asc"
    page: int = 1
    filters: dict[str, str] = field(default_factory=dict)

    @classmethod
    def from_query(cls, query: Mapping[str, str], filter_names: list[str]) -> "TableParams":
        try:
            page = max(int(query.get("page", "1")), 1)
        except ValueError:
            page = 1
        return cls(
            q=query.get("q", "").strip(),
            sort=query.get("sort") or None,
            direction="desc" if query.get("dir") == "desc" else "asc",
            page=page,
            filters={n: query[n].strip() for n in filter_names if query.get(n, "").strip()},
        )

    def query_string(self, **override: Any) -> str:
        """Строка запроса для ссылок; `override` заменяет значения (None — убрать)."""
        values: dict[str, Any] = {
            "q": self.q,
            "sort": self.sort,
            "dir": self.direction if self.sort else None,
            "page": self.page if self.page > 1 else None,
            **self.filters,
        }
        values.update(override)
        return urlencode({k: v for k, v in values.items() if v not in (None, "")})


@dataclass
class Page:
    rows: list[Any]
    total: int
    params: TableParams

    @property
    def pages(self) -> int:
        return max((self.total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
