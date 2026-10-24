import re

from fastapi.testclient import TestClient

from app.auth import service
from app.auth.models import Role
from tests.conftest import with_session

PASSWORD = "password-123"


@with_session
async def make_user(s, login: str, role: Role, active: bool = True) -> int:  # type: ignore[no-untyped-def]
    user = await service.create_user(s, login, PASSWORD, role)
    user.is_active = active
    return int(user.id)


def csrf_from(client: TestClient, path: str = "/login") -> str:
    html = client.get(path).text
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "csrf_token не найден на странице"
    return match.group(1)


def login(client: TestClient, login_: str, password: str = PASSWORD) -> int:
    token = csrf_from(client)
    response = client.post(
        "/login",
        data={"login": login_, "password": password, "csrf_token": token},
        follow_redirects=False,
    )
    return int(response.status_code)
