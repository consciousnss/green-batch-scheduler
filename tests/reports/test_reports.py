from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.auth import seed
from app.auth.models import Role
from app.main import create_app
from app.reports.export import BOM, safe_cell, to_csv
from app.reports.tables import TABLES
from tests.conftest import run
from tests.redundancy.test_service import manifest  # noqa: F401  (фикстура)
from tests.web.helpers import login, make_user


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def as_role(client: TestClient, role: Role) -> None:
    make_user(role.value, role)
    assert login(client, role.value) == 303


@pytest.mark.parametrize("value", ["=1+1", "+cmd", "-2+3", "@SUM(A1)", "\tx"])
def test_formula_prefixes_are_escaped(value: str) -> None:
    assert safe_cell(value).startswith("'")


def test_plain_values_and_numbers_are_kept() -> None:
    assert safe_cell(None) == ""
    assert safe_cell(-5) == "-5"
    assert safe_cell(1.5) == "1,5"
    assert safe_cell("обычный текст") == "обычный текст"


def test_csv_has_bom_header_and_semicolons() -> None:
    data = to_csv(["a", "b"], [(1, "x;y"), (2, "=evil")])
    assert data.startswith(BOM.encode("utf-8"))
    lines = data.decode("utf-8-sig").splitlines()
    assert lines[0] == "a;b"
    assert lines[1] == '1;"x;y"'
    assert lines[2] == "2;'=evil"


@pytest.mark.parametrize(
    ("role", "status"),
    [(Role.ADMIN, 200), (Role.AUDITOR, 200), (Role.PLANNER, 403), (Role.OWNER, 403)],
)
@pytest.mark.parametrize("path", ["/reports", "/reports/datasets.csv", "/reports/datasets/print"])
def test_reports_rbac(client: TestClient, role: Role, status: int, path: str) -> None:
    as_role(client, role)
    assert client.get(path).status_code == status


@pytest.mark.parametrize("kind", sorted(TABLES))
def test_every_report_renders_on_empty_database(client: TestClient, kind: str) -> None:
    as_role(client, Role.AUDITOR)
    csv = client.get(f"/reports/{kind}.csv")
    assert csv.status_code == 200
    assert csv.content.startswith(BOM.encode("utf-8"))
    assert client.get(f"/reports/{kind}/print").status_code == 200


def test_unknown_report_is_404(client: TestClient) -> None:
    as_role(client, Role.AUDITOR)
    assert client.get("/reports/bogus.csv").status_code == 404
    assert client.get("/reports/bogus/print").status_code == 404


def test_dataset_csv_matches_catalog(client: TestClient, manifest: dict[str, Any]) -> None:  # noqa: F811
    run(seed.seed_catalog())
    as_role(client, Role.AUDITOR)
    lines = client.get("/reports/datasets.csv").content.decode("utf-8-sig").splitlines()
    assert (
        len(lines) - 1 == manifest["total_files"] if "total_files" in manifest else len(lines) > 1
    )
    assert "legacy/telemetry_2023.bin" in "\n".join(lines)
    redundancy = client.get("/reports/redundancy.csv").content.decode("utf-8-sig")
    assert "дубликат" in redundancy and "тёмные данные" in redundancy


def test_print_page_escapes_html(client: TestClient) -> None:
    from sqlalchemy import select

    from app.catalog.models import Source
    from tests.conftest import with_session

    @with_session
    async def add(s: Any) -> None:
        from app.catalog.models import Dataset

        src = Source(name="x", kind="fs", params_encrypted="e")
        s.add(src)
        await s.flush()
        s.add(Dataset(source_id=src.id, name="<script>alert(1)</script>", path="p", size_bytes=1))
        await s.commit()
        assert await s.scalar(select(Source.id)) is not None

    add()
    as_role(client, Role.ADMIN)
    page = client.get("/reports/datasets/print").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page
